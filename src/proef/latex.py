"""From a span selected in a compiled PDF back to the LaTeX source, and an LLM edit of it.

1. SyncTeX turns a point on a PDF page into a source file and an approximate
   line (``synctex edit``; the PDF must be built with ``-synctex=1``).
2. The quoted text of the span is found in that file near that line. LaTeX
   source is turned into plain text with a map back to source offsets
   (comments, commands, braces and math dropped), and both sides are
   normalised (ligatures, dashes, hyphenation, whitespace), so the quote from
   the PDF matches the source it came from. Without SyncTeX, every .tex file
   in the folder is searched.
3. An LLM is shown the instruction (what the expert said), the span and the
   numbered source around it, and must answer with literal replacements. Each
   replacement must occur exactly once in that window; the result is a diff to
   review, written only on request.
"""

from __future__ import annotations

import difflib
import json
import re
import shutil
import subprocess
import unicodedata
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

# ---- SyncTeX ---------------------------------------------------------------


@dataclass
class SyncHit:
    file: str
    line: int
    column: int


def synctex_edit(pdf: str | Path, page: int, x: float, y: float) -> list[SyncHit]:
    """Source positions for a point on a page; x, y in PDF points from the top left."""
    exe = shutil.which("synctex")
    if not exe:
        raise RuntimeError("synctex not found (it comes with TeX Live)")
    pdf = Path(pdf)
    out = subprocess.run(
        [exe, "edit", "-o", f"{page}:{x:.2f}:{y:.2f}:{pdf.name}"],
        cwd=pdf.parent,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout
    hits: list[SyncHit] = []
    file: str | None = None
    line = 0
    for ln in out.splitlines():
        k, _, v = ln.partition(":")
        if k == "Input":
            file = str(Path(v).resolve())
        elif k == "Line" and file:
            line = int(v)
        elif k == "Column" and file:
            hits.append(SyncHit(file, line, int(v)))
            file = None
    return hits


# ---- LaTeX to plain text, with offsets ----------------------------------------

# Commands whose arguments are not running text.
DROP_ARGS = {
    "cite", "citep", "citet", "ref", "eqref", "autoref", "cref", "Cref", "label", "includegraphics",
    "input", "include", "bibliography", "bibliographystyle", "usepackage", "documentclass",
    "newcommand", "renewcommand", "begin", "end", "vspace", "hspace", "url", "href",
}  # fmt: skip
ESCAPES = {
    "%": "%",
    "&": "&",
    "_": "_",
    "#": "#",
    "$": "$",
    "{": "{",
    "}": "}",
    " ": " ",
    ",": " ",
    ";": " ",
}


def _skip_group(s: str, i: int, open_: str, close: str) -> int:
    depth = 0
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == open_:
            depth += 1
        elif c == close:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return i


def tex_to_plain(src: str) -> tuple[str, list[int]]:
    """Running text of a LaTeX source and, for each character, its source offset."""
    out: list[str] = []
    omap: list[int] = []

    def emit(ch: str, at: int) -> None:
        out.append(ch)
        omap.append(at)

    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c == "%":  # comment to end of line
            while i < n and src[i] != "\n":
                i += 1
            continue
        if c == "\\":
            if i + 1 < n and src[i + 1] in ESCAPES:
                emit(ESCAPES[src[i + 1]], i)
                i += 2
                continue
            if i + 1 < n and src[i + 1] == "\\":  # line break
                emit(" ", i)
                i += 2
                continue
            j = i + 1
            while j < n and src[j].isalpha():
                j += 1
            name = src[i + 1 : j]
            if name in DROP_ARGS:
                k = j
                while k < n and src[k] in " *":
                    k += 1
                while k < n and src[k] in "[{":
                    k = _skip_group(src, k, src[k], "]" if src[k] == "[" else "}")
                i = k
                continue
            i = j  # other commands: drop the name, keep their arguments as text
            continue
        if c == "$":  # inline or display math: drop, leave a gap
            end = src.find("$$", i + 2) + 2 if src.startswith("$$", i) else src.find("$", i + 1) + 1
            emit(" ", i)
            i = end if end > i else n
            continue
        if c in "{}":
            i += 1
            continue
        if c == "~":
            emit(" ", i)
            i += 1
            continue
        emit(c, i)
        i += 1
    return "".join(out), omap


def normalise(text: str) -> tuple[str, list[int]]:
    """Compare form: NFKC (ligatures), dashes and quotes unified, words broken
    by end-of-line hyphens rejoined, whitespace collapsed, lower case; with a
    map back to the input's indices."""
    out: list[str] = []
    omap: list[int] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "-" and i + 1 < n and text[i + 1] == "\n" and out and out[-1].isalpha():
            i += 2  # "paren-\nchyma" -> "parenchyma"
            while i < n and text[i] in " \t":
                i += 1
            continue
        for ch in unicodedata.normalize("NFKC", c):
            ch = {
                "–": "-",
                "—": "-",
                "‐": "-",
                "’": "'",
                "‘": "'",
                "“": '"',
                "”": '"',
                "`": "'",
            }.get(ch, ch)
            if ch.isspace():
                if out and out[-1] != " ":
                    out.append(" ")
                    omap.append(i)
                continue
            if ch == "-" and out and out[-1] == "-":
                continue  # TeX "--" and "---" are one dash in the PDF
            out.append(ch.lower())
            omap.append(i)
        i += 1
    return "".join(out), omap


# ---- locating a quote in source ----------------------------------------------


@dataclass
class SourceSpan:
    file: str
    start: int  # character offsets in the file
    end: int
    line_start: int  # 1-based
    line_end: int
    text: str
    method: str  # exact | fuzzy
    score: float
    synctex_line: int | None = None


def _line_of(src: str, off: int) -> int:
    return src.count("\n", 0, off) + 1


def locate_in(
    src: str,
    quote: str,
    prefix: str = "",
    suffix: str = "",
    near_line: int | None = None,
    file: str = "",
    min_score: float = 0.8,
) -> SourceSpan | None:
    """Find the source characters a PDF quote came from."""
    plain, pmap = tex_to_plain(src)
    norm, nmap = normalise(plain)
    q, _ = normalise(quote)
    q = q.strip()
    if not q:
        return None
    pre, _ = normalise(prefix)
    suf, _ = normalise(suffix)
    pre, suf = pre.strip()[-24:], suf.strip()[:24]

    def to_src(a: int, b: int) -> tuple[int, int]:
        s = pmap[nmap[a]]
        e = pmap[nmap[b - 1]] + 1
        return s, e

    def context_score(a: int, b: int) -> float:
        sc = 0.0
        if pre:
            sc += difflib.SequenceMatcher(
                None, norm[max(0, a - len(pre) - 2) : a].strip(), pre
            ).ratio()
        if suf:
            sc += difflib.SequenceMatcher(None, norm[b : b + len(suf) + 2].strip(), suf).ratio()
        if near_line is not None:
            d = abs(_line_of(src, to_src(a, b)[0]) - near_line)
            sc += 1.0 / (1 + d)
        return sc

    hits = [m.start() for m in re.finditer(re.escape(q), norm)]
    if hits:
        a = max(hits, key=lambda h: context_score(h, h + len(q)))
        s, e = to_src(a, a + len(q))
        return SourceSpan(
            file, s, e, _line_of(src, s), _line_of(src, e), src[s:e], "exact", 1.0, near_line
        )

    # Fuzzy: windows of the quote's length (plus or minus 15%), near the SyncTeX line if known.
    lo, hi = 0, len(norm)
    if near_line is not None:
        lines = src.split("\n")
        a_src = sum(len(x) + 1 for x in lines[: max(0, near_line - 15)])
        b_src = sum(len(x) + 1 for x in lines[: near_line + 15])
        idx = [k for k, o in enumerate(nmap) if a_src <= pmap[o] <= b_src]
        if idx:
            lo, hi = idx[0], idx[-1] + 1
    best: tuple[float, int, int] | None = None
    L = len(q)
    starts = [lo] + [m.end() for m in re.finditer(" ", norm[lo:hi])]
    for st in starts:
        st = st if st == lo else lo + st
        for ln in {int(L * f) for f in (0.85, 0.92, 1.0, 1.08, 1.15)}:
            cand = norm[st : st + ln].strip()
            if not cand:
                continue
            r = difflib.SequenceMatcher(None, cand, q, autojunk=False).ratio()
            if best is None or r > best[0] + 1e-9:
                best = (r, st, st + len(cand))
    if not best or best[0] < min_score:
        return None
    r, a, b = best
    s, e = to_src(a, b)
    return SourceSpan(
        file, s, e, _line_of(src, s), _line_of(src, e), src[s:e], "fuzzy", round(r, 3), near_line
    )


def locate(
    tex_dir: str | Path,
    quote: str,
    prefix: str = "",
    suffix: str = "",
    pdf: str | Path | None = None,
    page: int | None = None,
    point: tuple[float, float] | None = None,
    read: Callable[[str], str] | None = None,
) -> SourceSpan | None:
    """Locate a quote: in the SyncTeX file near its line when a point is given,
    else in every .tex file under tex_dir (best score wins). `read` returns a
    file's current text (edits not yet written); defaults to the file on disk."""
    tex_dir = Path(tex_dir)
    read = read or (lambda f: Path(f).read_text())
    if pdf and page and point:
        for h in synctex_edit(pdf, page, *point):
            f = Path(h.file)
            if f.exists():
                sp = locate_in(read(str(f)), quote, prefix, suffix, h.line, str(f))
                if sp:
                    return sp
    found = [
        sp
        for f in sorted(tex_dir.rglob("*.tex"))
        if (sp := locate_in(read(str(f.resolve())), quote, prefix, suffix, None, str(f.resolve())))
    ]
    return max(found, key=lambda s: s.score) if found else None


# ---- figures -----------------------------------------------------------------------

FIGURE_ENVS = ("figure", "figure*", "wrapfigure", "SCfigure")
_BEGIN = re.compile(r"\\begin\{(" + "|".join(re.escape(e) for e in FIGURE_ENVS) + r")\}")


def figure_envs(src: str) -> list[tuple[int, int, str]]:
    """(start, end, env name) of every figure environment in a source."""
    out = []
    for m in _BEGIN.finditer(src):
        end_tag = "\\end{" + m.group(1) + "}"
        e = src.find(end_tag, m.end())
        if e >= 0:
            out.append((m.start(), e + len(end_tag), m.group(1)))
    return out


def aux_labels(aux: str) -> dict[str, list[str]]:
    """Printed number -> labels, from the newlabel lines of a LaTeX .aux file."""
    out: dict[str, list[str]] = {}
    for m in re.finditer(r"\\newlabel\{([^}]*)\}\{\{([^}]*)\}", aux):
        out.setdefault(m.group(2), []).append(m.group(1))
    return out


def _span_for(
    src: str, file: str, a: int, b: int, method: str, synctex_line: int | None = None
) -> SourceSpan:
    return SourceSpan(
        file, a, b, _line_of(src, a), _line_of(src, b), src[a:b], method, 1.0, synctex_line
    )


def locate_figure(
    tex_dir: str | Path,
    number: str | None = None,
    pdf: str | Path | None = None,
    page: int | None = None,
    point: tuple[float, float] | None = None,
    read: Callable[[str], str] | None = None,
) -> SourceSpan | None:
    """The figure environment for a figure seen in the PDF.

    By number first: the caption's printed number, through the .aux labels, to
    the figure environment that holds that label. SyncTeX is only a fallback:
    a float's place in the PDF maps poorly to its source.
    """
    tex_dir = Path(tex_dir)
    reader = read or (lambda f: Path(f).read_text())
    files = [str(f.resolve()) for f in sorted(tex_dir.rglob("*.tex"))]
    if number:
        labels: list[str] = []
        for aux in sorted(tex_dir.rglob("*.aux")):
            labels += aux_labels(aux.read_text(errors="replace")).get(str(number), [])
        for f in files:
            src = reader(f)
            for a, b, _ in figure_envs(src):
                if any(("\\label{" + lab + "}") in src[a:b] for lab in labels):
                    return _span_for(src, f, a, b, "aux-label")
    if pdf and page and point:
        for h in synctex_edit(pdf, page, *point):
            if Path(h.file).exists():
                src = reader(h.file)
                lines = src.split("\n")
                off = sum(len(x) + 1 for x in lines[: max(0, h.line - 1)])
                for a, b, _ in figure_envs(src):
                    if a <= off <= b:
                        return _span_for(src, h.file, a, b, "synctex-figure", h.line)
    return None


def locate_region(
    pdf: str | Path, page: int, point: tuple[float, float], read: Callable[[str], str] | None = None
) -> SourceSpan | None:
    """A boxed region outside any figure: the source line SyncTeX gives for its centre."""
    reader = read or (lambda f: Path(f).read_text())
    for h in synctex_edit(pdf, page, *point):
        if Path(h.file).exists() and h.line > 0:
            src = reader(h.file)
            lines = src.split("\n")
            if h.line > len(lines):
                continue
            a = sum(len(x) + 1 for x in lines[: h.line - 1])
            b = a + len(lines[h.line - 1])
            return SourceSpan(h.file, a, b, h.line, h.line, src[a:b], "synctex-line", 0.5, h.line)
    return None


# ---- annotations from the toys ---------------------------------------------------


@dataclass
class Request:
    instruction: str  # what the expert said: the clause this target belongs to
    quote: str | None
    prefix: str
    suffix: str
    page: int | None
    point: tuple[float, float] | None
    raw: dict[str, Any] = field(default_factory=dict)
    kind: str = "text"  # text | figure | region
    figure: str | None = None  # printed figure number
    utterance: str = ""  # the whole utterance, for context


def _rect_point(value: str, centre: bool) -> tuple[float, float] | None:
    v = re.search(r"viewrect=([\d.]+),([\d.]+),([\d.]+),([\d.]+)", value)
    if not v:
        return None
    x0, y0, w, h = map(float, v.groups())
    if centre:
        return (x0 + w / 2, y0 + h / 2)
    return (x0 + min(w, 6.0) / 2, y0 + h / 2)  # inside the first word


def requests_from_annotations(anns: list[dict[str, Any]]) -> list[Request]:
    """Web Annotations exported by the toys -> edit requests, one per target.
    An annotation is one clause of an utterance; it may have several targets."""
    out = []
    for a in anns:
        body = a.get("body") or {}
        utter = (a.get("glossy:utterance") or {}).get("text", "")
        targets = a.get("target") or {}
        for t in targets if isinstance(targets, list) else [targets]:
            sels = t.get("selector") or []
            sels = sels if isinstance(sels, list) else [sels]
            kind = t.get("glossy:kind") or "text"
            quote: str | None = None
            page: int | None = None
            point: tuple[float, float] | None = None
            prefix = suffix = ""
            for sel in sels:
                inner = sel.get("refinedBy") if sel.get("type") == "FragmentSelector" else sel
                if sel.get("type") == "FragmentSelector":
                    m = re.search(r"page=(\d+)", sel.get("value", ""))
                    page = int(m.group(1)) if m else page
                    point = _rect_point(sel.get("value", ""), centre=kind != "text") or point
                if inner and inner.get("type") == "TextQuoteSelector":
                    quote = inner.get("exact")
                    prefix, suffix = inner.get("prefix", ""), inner.get("suffix", "")
            fig = (t.get("glossy:figure") or {}).get("number")
            if kind == "region" and fig:
                kind = "figure"  # a box inside a figure is about that figure
            if quote or kind in ("figure", "region"):
                out.append(
                    Request(
                        body.get("value", ""),
                        quote,
                        prefix,
                        suffix,
                        page,
                        point,
                        a,
                        kind,
                        fig,
                        utter,
                    )
                )
    return out


def locate_request(
    tex_dir: str | Path,
    r: Request,
    pdf: str | Path | None = None,
    read: Callable[[str], str] | None = None,
) -> SourceSpan | None:
    if r.kind == "figure":
        return locate_figure(tex_dir, r.figure, pdf, r.page, r.point, read)
    if r.kind == "region":
        return locate_region(pdf, r.page, r.point, read) if pdf and r.page and r.point else None
    return locate(
        tex_dir, r.quote or "", r.prefix, r.suffix, pdf=pdf, page=r.page, point=r.point, read=read
    )


# ---- LLM edit ------------------------------------------------------------------

SYSTEM = """You edit LaTeX sources on behalf of a scientist who annotated the compiled PDF by voice.
They selected or pointed at a span of text while speaking; "this", "these", "here" in what
they said refer to that span. Make the smallest change to the LaTeX that does what they asked.
Keep LaTeX commands, citations, labels and line breaks intact unless the request is about them.

Answer in this format and nothing else (no JSON, no code fences, no escaping: write LaTeX as is):

<edit>
<old>exact text copied from the source window</old>
<new>the replacement text</new>
</edit>
<note>one short sentence for the author</note>

Use one <edit> block per change. Edits must not overlap: when several requests or marked
places touch the same text, combine them into a single edit. Each <old> must be copied
exactly from the numbered source window (without the line numbers and the "| " after them),
including line breaks, and must occur there exactly once; include a few surrounding words
if needed to make it unique. If the request is not an edit (a question, a comment), give no
<edit> block and answer in <note>."""


@dataclass
class Proposal:
    file: str
    span: SourceSpan
    instruction: str
    edits: list[dict[str, str]]
    note: str
    diff: str
    new_source: str
    error: str | None = None


def _window(src: str, span: SourceSpan, context: int) -> tuple[int, int, str]:
    lines = src.split("\n")
    a, b = max(1, span.line_start - context), min(len(lines), span.line_end + context)
    numbered = "\n".join(f"{k:4d}| {lines[k - 1]}" for k in range(a, b + 1))
    s = sum(len(x) + 1 for x in lines[: a - 1])
    e = sum(len(x) + 1 for x in lines[:b])
    return s, e, numbered


@dataclass
class PaperContext:
    """What the model knows beyond the source window, most stable first.

    style: the paper's house style (rules the author wrote);
    paper: a map of the whole paper (outline, labels, figures, macros, bibliography);
    decisions: recent edits the author accepted or rejected.
    The prompt is laid out so that rules, style and map form a cacheable
    prefix (cache_control on the map block); decisions come after it.
    """

    style: str = ""
    paper: str = ""
    decisions: str = ""
    cache: bool = True
    material: str = ""  # outside text the author supplied for this request (cached on its own)
    focus: str = ""  # where this request's passage sits, with the text around it (not cached)


def system_message(ctx: PaperContext | None, base: str = SYSTEM) -> dict[str, Any]:
    if ctx is None:
        return {"role": "system", "content": base}
    stable = base
    if ctx.style.strip():
        stable += "\n\n# House style for this paper (follow it in every edit)\n" + ctx.style.strip()
    blocks: list[dict[str, Any]] = [{"type": "text", "text": stable}]
    if ctx.paper.strip():
        blocks.append(
            {
                "type": "text",
                "text": "# Map of the whole paper (for reference; edit only the window)\n"
                + ctx.paper.strip(),
            }
        )
    if ctx.cache:
        blocks[-1]["cache_control"] = {"type": "ephemeral"}
    if ctx.material.strip():
        # its own cache breakpoint: follow-up remarks about the same material reuse it
        head = "# Material supplied by the author\n"
        blocks.append({"type": "text", "text": head + ctx.material.strip()})
        if ctx.cache:
            blocks[-1]["cache_control"] = {"type": "ephemeral"}
    if ctx.focus.strip():
        blocks.append({"type": "text", "text": ctx.focus.strip()})
    if ctx.decisions.strip():
        blocks.append(
            {
                "type": "text",
                "text": "# Recent decisions by the author on this paper (follow their lead)\n"
                + ctx.decisions.strip(),
            }
        )
    return {"role": "system", "content": blocks}


def llm_messages(
    src: str,
    span: SourceSpan,
    instruction: str,
    context: int = 6,
    kind: str = "text",
    utterance: str = "",
    paper: PaperContext | None = None,
) -> list[dict[str, Any]]:
    _, _, numbered = _window(src, span, context)
    what = {
        "figure": "They pointed at a figure; its LaTeX environment",
        "region": "They boxed a region of the page; the source line it comes from",
    }.get(kind, "The span they marked")
    said = f"What they said: {instruction!r}\n"
    if utterance and utterance.strip() != instruction.strip():
        said += f"(One part of a longer remark: {utterance!r}. Act only on the part above.)\n"
    user = (
        f"{said}{what} (as it reads in the source, "
        f"lines {span.line_start}-{span.line_end}):\n"
        f"{span.text}\n\nSource window from {Path(span.file).name}:\n{numbered}"
    )
    return [system_message(paper), {"role": "user", "content": user}]


@dataclass
class Item:
    """One marked place of a remark: where it is, and the part of the remark about it."""

    span: SourceSpan
    instruction: str
    kind: str = "text"


def combined_span(src: str, spans: list[SourceSpan]) -> SourceSpan:
    a = min(sp.start for sp in spans)
    b = max(sp.end for sp in spans)
    return SourceSpan(
        spans[0].file, a, b, _line_of(src, a), _line_of(src, b), src[a:b], "combined", 1.0
    )


def llm_messages_multi(
    src: str,
    items: list[Item],
    context: int = 6,
    utterance: str = "",
    paper: PaperContext | None = None,
) -> list[dict[str, Any]]:
    """One request for all the places a remark marked in one file."""
    whole = combined_span(src, [it.span for it in items])
    _, _, numbered = _window(src, whole, context)
    what = {"figure": "a figure (its LaTeX environment)", "region": "a boxed region of the page"}
    lines = [f"What they said: {utterance!r}" if utterance else "What they said:"]
    lines.append(f"They marked {len(items)} places; make one coherent change that does all of it:")
    for k, it in enumerate(items, 1):
        lines.append(
            f"  {k}. {what.get(it.kind, 'text')}, lines {it.span.line_start}-{it.span.line_end}: "
            f"{it.span.text[:300]!r}  <- {it.instruction!r}"
        )
    user = "\n".join(lines) + f"\n\nSource window from {Path(whole.file).name}:\n{numbered}"
    return [system_message(paper), {"role": "user", "content": user}]


def litellm_complete(model: str) -> Callable[[list[dict[str, str]]], str]:
    def call(messages: list[dict[str, str]]) -> str:
        import litellm  # optional dependency

        r = litellm.completion(model=model, messages=messages, temperature=0)
        return str(r.choices[0].message.content)

    return call


_TAG_EDIT = re.compile(r"<edit>\s*<old>(.*?)</old>\s*<new>(.*?)</new>\s*</edit>", re.S)
_TAG_NOTE = re.compile(r"<note>(.*?)</note>", re.S)


def _strip_one_newline(t: str) -> str:
    """<old>\nfoo\n</old> -> foo: drop one line break the model put right inside a tag."""
    if t.startswith("\n"):
        t = t[1:]
    if t.endswith("\n"):
        t = t[:-1]
    return t


def _repair_json_backslashes(text: str) -> str:
    r"""Double the backslashes of LaTeX commands written unescaped inside JSON strings.

    A backslash followed by two or more letters (\textbf, \newline, \emph) is
    LaTeX, except a JSON escape (\n \t \r \b \f) followed by an upper-case
    letter or a non-letter ("\nThe", "\n\\emph"). Backslashes before anything
    JSON cannot escape (\%, \{, \,) are doubled too. Already doubled ones are
    left alone.
    """
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c != "\\" or i + 1 >= n:
            out.append(c)
            i += 1
            continue
        nxt = text[i + 1]
        if nxt in '\\"/':
            out.append(text[i : i + 2])
            i += 2
            continue
        if nxt == "u" and re.match(r"[0-9a-fA-F]{4}", text[i + 2 : i + 6]):
            out.append(text[i : i + 6])
            i += 6
            continue
        after = text[i + 2] if i + 2 < n else ""
        if nxt in "ntrbf" and not (after.isalpha() and after.islower()):
            out.append(text[i : i + 2])  # a real JSON escape
            i += 2
            continue
        out.append("\\\\")  # LaTeX: keep the backslash literally
        i += 1
    return "".join(out)


# Tails of common LaTeX commands starting with n, as left behind when "\\n" in
# an unescaped "\\newline" is read as a line break.
_N_TAILS = re.compile(
    r"\n(?:ewline|ewpage|oindent|abla|eq\b|u\b|ewcommand|ewenvironment|ewtheorem|onumber|ocite|ormalsize"
    r"|ot\b|obreak|olinebreak|earrow|atural|i\b|leq|geq|mid|parallel|exists|subseteq|vdash)"
)


def _looks_eaten(d: dict[str, Any]) -> bool:
    """True if decoded strings hold characters LaTeX edits never contain (tab,
    backspace, form feed, carriage return) or a line break followed by the tail
    of an n-command: signs that single backslashes were read as JSON escapes."""
    for e in d.get("edits") or []:
        if not isinstance(e, dict):
            continue
        for v in (e.get("old"), e.get("new")):
            if isinstance(v, str) and (re.search(r"[\t\b\f\r]", v) or _N_TAILS.search(v)):
                return True
    return False


def parse_reply(text: str) -> list[dict[str, Any]]:
    """Possible readings of an LLM reply, most likely first: each {"edits", "note"}.

    The tagged format needs no escaping and is preferred. JSON is accepted too,
    read strictly and with LaTeX backslashes repaired; the caller keeps the
    first reading whose edits match the source.
    """
    readings: list[dict[str, Any]] = []
    edits = [
        {"old": _strip_one_newline(o), "new": _strip_one_newline(nw)}
        for o, nw in _TAG_EDIT.findall(text)
    ]
    note_m = _TAG_NOTE.search(text)
    if edits or note_m:
        readings.append({"edits": edits, "note": note_m.group(1).strip() if note_m else ""})
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        raw = m.group(0)
        strict: dict[str, Any] | None = None
        try:
            d = json.loads(raw)
            strict = d if isinstance(d, dict) else None
        except json.JSONDecodeError:
            pass
        repaired: dict[str, Any] | None = None
        try:
            d = json.loads(_repair_json_backslashes(raw))
            repaired = d if isinstance(d, dict) else None
        except json.JSONDecodeError:
            pass
        # Strict first, unless what it decoded shows LaTeX eaten by JSON escapes.
        order = (
            [strict, repaired]
            if strict is not None and not _looks_eaten(strict)
            else [repaired, strict]
        )
        for d in order:
            if d is not None and d not in readings:
                readings.append(d)
    if not readings:
        raise ValueError("the reply had neither <edit>/<note> tags nor a JSON object")
    return readings


def apply_edits(text: str, edits: list[dict[str, str]]) -> tuple[str, str | None]:
    """Apply literal edits together: each "old" must occur exactly once in text,
    and no two may overlap. Returns (new text, None), or (text, why not)."""
    places = []
    for x in edits:
        c = text.count(x["old"])
        if c != 1:
            return text, f"edit text found {c} times, expected once: {x['old'][:60]!r}"
        places.append((text.index(x["old"]), x))
    places.sort(key=lambda p: p[0])
    for (p0, x0), (p1, _) in zip(places, places[1:], strict=False):
        if p0 + len(x0["old"]) > p1:
            return text, f"two edits overlap at {x0['old'][:40]!r}; they should be one edit"
    for pos, x in reversed(places):
        text = text[:pos] + x["new"] + text[pos + len(x["old"]) :]
    return text, None


_apply_window = apply_edits


def propose(
    src: str,
    span: SourceSpan,
    instruction: str,
    complete: Callable[[list[dict[str, Any]]], str],
    context: int = 6,
    kind: str = "text",
    utterance: str = "",
    paper: PaperContext | None = None,
) -> Proposal:
    s, e, _ = _window(src, span, context)
    try:
        readings = parse_reply(
            complete(llm_messages(src, span, instruction, context, kind, utterance, paper))
        )
    except Exception as exc:  # noqa: BLE001 - report, don't crash a batch
        return Proposal(span.file, span, instruction, [], "", "", src, f"LLM reply unusable: {exc}")
    first_error: tuple[list[dict[str, str]], str, str] | None = None
    window = src[s:e]
    edits: list[dict[str, str]] = []
    reply: dict[str, Any] = {}
    for reply in readings:
        edits = [
            x for x in reply.get("edits") or [] if isinstance(x, dict) and "old" in x and "new" in x
        ]
        new_window, err = _apply_window(src[s:e], edits)
        if err is None:
            window = new_window
            break
        first_error = first_error or (edits, str(reply.get("note", "")), err)
    else:
        assert first_error is not None
        bad_edits, note, err = first_error
        return Proposal(span.file, span, instruction, bad_edits, note, "", src, err)
    new = src[:s] + window + src[e:]
    name = Path(span.file).name
    diff = "".join(
        difflib.unified_diff(src.splitlines(True), new.splitlines(True), f"a/{name}", f"b/{name}")
    )
    return Proposal(span.file, span, instruction, edits, str(reply.get("note", "")), diff, new)


def propose_multi(
    src: str,
    items: list[Item],
    complete: Callable[[list[dict[str, Any]]], str],
    context: int = 6,
    utterance: str = "",
    paper: PaperContext | None = None,
) -> Proposal:
    """Like propose, for a remark that marked several places in one file: one
    request, one set of non-overlapping edits, one diff."""
    if len(items) == 1:
        it = items[0]
        return propose(src, it.span, it.instruction, complete, context, it.kind, utterance, paper)
    whole = combined_span(src, [it.span for it in items])
    s, e, _ = _window(src, whole, context)
    instruction = utterance or " / ".join(it.instruction for it in items)
    try:
        readings = parse_reply(complete(llm_messages_multi(src, items, context, utterance, paper)))
    except Exception as exc:  # noqa: BLE001 - report, don't crash a batch
        return Proposal(
            whole.file, whole, instruction, [], "", "", src, f"LLM reply unusable: {exc}"
        )
    first_error: tuple[list[dict[str, str]], str, str] | None = None
    for reply in readings:
        edits = [
            x for x in reply.get("edits") or [] if isinstance(x, dict) and "old" in x and "new" in x
        ]
        window, err = apply_edits(src[s:e], edits)
        if err is None:
            new = src[:s] + window + src[e:]
            name = Path(whole.file).name
            diff = "".join(
                difflib.unified_diff(
                    src.splitlines(True), new.splitlines(True), f"a/{name}", f"b/{name}"
                )
            )
            return Proposal(
                whole.file, whole, instruction, edits, str(reply.get("note", "")), diff, new
            )
        first_error = first_error or (edits, str(reply.get("note", "")), err)
    assert first_error is not None
    bad, note, err = first_error
    return Proposal(whole.file, whole, instruction, bad, note, "", src, err)


def as_dict(p: Proposal) -> dict[str, Any]:
    d = asdict(p)
    d.pop("new_source")
    return d
