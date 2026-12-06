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


# ---- annotations from the toys ---------------------------------------------------


@dataclass
class Request:
    instruction: str  # what the expert said
    quote: str
    prefix: str
    suffix: str
    page: int | None
    point: tuple[float, float] | None
    raw: dict[str, Any] = field(default_factory=dict)


def requests_from_annotations(anns: list[dict[str, Any]]) -> list[Request]:
    """Web Annotations exported by the pdf/text toys -> edit requests."""
    out = []
    for a in anns:
        body = a.get("body") or {}
        sels = (a.get("target") or {}).get("selector") or []
        sels = sels if isinstance(sels, list) else [sels]
        quote = page = point = None
        prefix = suffix = ""
        for s in sels:
            inner = s.get("refinedBy") if s.get("type") == "FragmentSelector" else s
            if s.get("type") == "FragmentSelector":
                m = re.search(r"page=(\d+)", s.get("value", ""))
                page = int(m.group(1)) if m else page
                v = re.search(r"viewrect=([\d.]+),([\d.]+),([\d.]+),([\d.]+)", s.get("value", ""))
                if v:
                    x0, y0, w, h = map(float, v.groups())
                    point = (x0 + min(w, 6.0) / 2, y0 + h / 2)  # inside the first word
            if inner and inner.get("type") == "TextQuoteSelector":
                quote = inner.get("exact")
                prefix, suffix = inner.get("prefix", ""), inner.get("suffix", "")
        if quote:
            out.append(Request(body.get("value", ""), quote, prefix, suffix, page, point, a))
    return out


# ---- LLM edit ------------------------------------------------------------------

SYSTEM = """You edit LaTeX sources on behalf of a scientist who annotated the compiled PDF by voice.
They selected or pointed at a span of text while speaking; "this", "these", "here" in what
they said refer to that span. Make the smallest change to the LaTeX that does what they asked.
Keep LaTeX commands, citations, labels and line breaks intact unless the request is about them.
Answer with JSON only: {"edits": [{"old": "...", "new": "..."}], "note": "..."}.
Each "old" must be copied exactly from the numbered source window (without line numbers) and
occur there exactly once. If the request is not an edit (a question, a comment), return no
edits and explain in "note"."""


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


def llm_messages(
    src: str, span: SourceSpan, instruction: str, context: int = 6
) -> list[dict[str, str]]:
    _, _, numbered = _window(src, span, context)
    user = (
        f"What they said: {instruction!r}\n"
        f"The span they marked (as it reads in the source, "
        f"lines {span.line_start}-{span.line_end}):\n"
        f"{span.text}\n\nSource window from {Path(span.file).name}:\n{numbered}"
    )
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def litellm_complete(model: str) -> Callable[[list[dict[str, str]]], str]:
    def call(messages: list[dict[str, str]]) -> str:
        import litellm  # optional dependency

        r = litellm.completion(model=model, messages=messages, temperature=0)
        return str(r.choices[0].message.content)

    return call


def _parse_json(text: str) -> dict[str, Any]:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON object in the reply")
    return dict(json.loads(m.group(0)))


def propose(
    src: str,
    span: SourceSpan,
    instruction: str,
    complete: Callable[[list[dict[str, str]]], str],
    context: int = 6,
) -> Proposal:
    s, e, _ = _window(src, span, context)
    try:
        reply = _parse_json(complete(llm_messages(src, span, instruction, context)))
    except Exception as exc:  # noqa: BLE001 - report, don't crash a batch
        return Proposal(span.file, span, instruction, [], "", "", src, f"LLM reply unusable: {exc}")
    edits = [
        x for x in reply.get("edits") or [] if isinstance(x, dict) and "old" in x and "new" in x
    ]
    window = src[s:e]
    for x in edits:
        c = window.count(x["old"])
        if c != 1:
            err = f"edit text found {c} times in the window, expected once: {x['old'][:60]!r}"
            return Proposal(
                span.file, span, instruction, edits, reply.get("note", ""), "", src, err
            )
        window = window.replace(x["old"], x["new"], 1)
    new = src[:s] + window + src[e:]
    name = Path(span.file).name
    diff = "".join(
        difflib.unified_diff(src.splitlines(True), new.splitlines(True), f"a/{name}", f"b/{name}")
    )
    return Proposal(span.file, span, instruction, edits, str(reply.get("note", "")), diff, new)


def as_dict(p: Proposal) -> dict[str, Any]:
    d = asdict(p)
    d.pop("new_source")
    return d
