"""Edits bigger than a selection: whole sections, the abstract, a paragraph of a
section, a point to insert at, written from the paper or from Inbox material.

A remark that marked no place names one instead ("summarize section 2",
"expand the discussion", "condense the abstract to 150 words", "add a paragraph
at the end of the introduction from inbox 1"). The scope is found in the
sources (numbered as LaTeX numbers them, following \\input), or, failing that,
by a short routing call that picks from the outline.

The model writes only the new text of the region (<text>…</text>); the server
already knows the old text, so the edit is built here and is exact. A literal
edit with just enough surrounding text to be unique keeps accept unchanged:
all-or-nothing, against the file version it was made for.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from tegel_proef import latex as lx

from .context import INCLUDE, LABEL, SECTION, _group, _numbers, _plain
from .projects import Project

LEVELS = ["part", "chapter", "section", "subsection", "subsubsection", "paragraph"]
STOP = re.compile(
    r"\\(?:end\{document\}|bibliography(?:style)?\s*\{|printbibliography|appendix\b|begin\{thebibliography\})"
)
OUTPUT_CAP = 16000  # tokens the model may write in one reply
CHARS_PER_TOKEN = 3.5

# ---- what is asked ------------------------------------------------------------

OPS = [
    (
        "summarize",
        r"\b(summari[sz]e|summary|condense|shorten|cut (?:it |this )?down|trim|tighten|compress|boil down"
        r"|make (?:it |this )?shorter)\b",
    ),
    ("expand", r"\b(expand|elaborate|extend|lengthen|flesh (?:it |this )?out|more detail|make (?:it |this )?longer)\b"),
    ("rewrite", r"\b(rewrite|rephrase|reword|redraft|restructure|reorgani[sz]e|polish|clean (?:it |this )?up)\b"),
    ("draft", r"\b(draft|write|add|insert|compose)\b"),
]


def detect_op(said: str) -> str | None:
    s = said.lower()
    for op, pat in OPS:
        if re.search(pat, s):
            return op
    return None


def detect_where(said: str, op: str | None) -> str:
    """replace the region, or insert at its start or end."""
    s = said.lower()
    if re.search(r"\b(at the (?:very )?(?:end|bottom) of|after|following|to the end of|end of)\b", s):
        return "end"
    if re.search(r"\b(at the (?:very )?(?:start|beginning|top) of|before|ahead of|open(?:ing)? (?:of )?)\b", s):
        return "start"
    return "end" if op == "draft" else "replace"


# ---- regions --------------------------------------------------------------------


@dataclass
class Region:
    file: str  # project-relative
    start: int
    end: int
    label: str  # "section 2 Anatomy", "the abstract", "the selection"
    warnings: list[str] = field(default_factory=list)


@dataclass
class Heading:
    seg: int
    file: str
    start: int
    after: int  # end of the heading (and its \label)
    depth: int
    title: str
    number: str
    label: str | None
    line: int


def _mask(src: str) -> str:
    """Comments blanked with spaces, so offsets stay those of the file."""
    return re.sub(r"(?<!\\)%[^\n]*", lambda m: " " * len(m.group(0)), src)


class Paper:
    """The sources in reading order, with raw file offsets."""

    def __init__(self, p: Project):
        self.p = p
        self.text: dict[str, str] = {}
        self.masked: dict[str, str] = {}
        self.segs: list[tuple[str, int, int]] = []  # (file, start, end) in reading order
        self._visit(p.main)
        self.headings: list[Heading] = []
        self.stops: list[tuple[int, int]] = []  # (seg, offset)
        self._scan()

    def _visit(self, rel: str) -> None:
        f = self.p.root / rel
        if rel in self.text or not f.is_file():
            return
        src = f.read_text(errors="replace")
        self.text[rel], self.masked[rel] = src, _mask(src)
        pos = 0
        for m in INCLUDE.finditer(self.masked[rel]):
            self.segs.append((rel, pos, m.start()))
            name = m.group(1).strip()
            self._visit(str(Path(name if name.endswith(".tex") else name + ".tex")))
            pos = m.end()
        self.segs.append((rel, pos, len(src)))

    def _scan(self) -> None:
        nums = _numbers(self.p)
        counters = [0] * len(LEVELS)
        appendix = False
        for i, (rel, a, b) in enumerate(self.segs):
            src, masked = self.text[rel], self.masked[rel]
            events: list[tuple[int, str, re.Match[str]]] = []
            events += [(m.start(), "h", m) for m in SECTION.finditer(masked, a, b)]
            events += [(m.start(), "s", m) for m in STOP.finditer(masked, a, b)]
            for pos, kind, m in sorted(events, key=lambda e: e[0]):
                if kind == "s":
                    self.stops.append((i, pos))
                    if m.group(0).startswith("\\appendix"):
                        appendix = True
                        counters[2:] = [0] * (len(LEVELS) - 2)
                    continue
                depth = LEVELS.index(m.group(1))
                title_tex, after = _group(src, m.end() - 1)
                lab = re.match(r"\s*\\label\s*\{([^}]+)\}", src[after:])
                if lab:
                    after += lab.end()
                starred = "*" in src[m.start() : m.end()]
                computed = ""
                if not starred and depth >= 2:
                    counters[depth] += 1
                    for k in range(depth + 1, len(LEVELS)):
                        counters[k] = 0
                    parts = [str(c) for c in counters[2 : depth + 1]]
                    if appendix:
                        parts[0] = chr(ord("A") + counters[2] - 1)
                    computed = ".".join(parts)
                number = (nums.get(lab.group(1), "") if lab else "") or computed
                self.headings.append(
                    Heading(
                        i,
                        rel,
                        m.start(),
                        after,
                        depth,
                        _plain(title_tex, 120),
                        number,
                        lab.group(1) if lab else None,
                        src.count("\n", 0, m.start()) + 1,
                    )  # fmt: skip
                )

    def line_of(self, rel: str, off: int) -> int:
        return self.text[rel].count("\n", 0, off) + 1

    def _trim(self, rel: str, a: int, b: int) -> tuple[int, int]:
        src = self.text[rel]
        while a < b and src[a].isspace():
            a += 1
        while b > a and src[b - 1].isspace():
            b -= 1
        return a, b

    def slices(self, h: Heading) -> list[tuple[str, int, int]]:
        """The body of a section as (file, start, end) pieces in reading order, up to the
        next heading of the same or a higher level (or the bibliography, the appendix,
        the end of the document)."""
        k = self.headings.index(h)
        ends = [(x.seg, x.start) for x in self.headings[k + 1 :] if x.depth <= h.depth]
        ends += [s for s in self.stops if s > (h.seg, h.start)]
        end = min(ends) if ends else (len(self.segs) - 1, self.segs[-1][2])
        slices = []
        for i in range(h.seg, end[0] + 1):
            rel, a, b = self.segs[i]
            s = h.after if i == h.seg else a
            e = end[1] if i == end[0] else b
            s, e = self._trim(rel, s, e)
            if e > s and self.masked[rel][s:e].strip():
                slices.append((rel, s, e))
        return slices

    def section(self, h: Heading) -> Region:
        """The body of a section, in one file."""
        slices = self.slices(h)
        name = f"section {h.number} {h.title}".replace("  ", " ") if h.number else f"section “{h.title}”"
        if not slices:
            return Region(h.file, h.after, h.after, name, ["the section is empty"])
        own = [x for x in slices if x[0] == h.file] or slices
        rel, s, e = max(own, key=lambda x: x[2] - x[1])
        warnings = []
        if len(slices) > 1:
            others = sorted({x[0] for x in slices if (x[0], x[1]) != (rel, s)})
            warnings.append(f"{name} continues in {', '.join(others)}; only the part in {rel} is edited")
        return Region(rel, s, e, name, warnings)

    def abstract(self) -> Region | None:
        for rel, a, b in self.segs:
            m = re.search(r"\\begin\{abstract\}(.*?)\\end\{abstract\}", self.masked[rel][a:b], re.S)
            if m:
                s, e = self._trim(rel, a + m.start(1), a + m.end(1))
                return Region(rel, s, e, "the abstract")
        return None

    def outline(self) -> list[tuple[str, Region]]:
        out: list[tuple[str, Region]] = []
        if ab := self.abstract():
            out.append(("abstract", ab))
        for h in self.headings:
            out.append((h.number or h.title, self.section(h)))
        return out


def paragraphs(src: str, a: int, b: int) -> list[tuple[int, int]]:
    """Paragraphs (blank-line separated) of src[a:b], as offsets."""
    out, pos = [], a
    for m in re.finditer(r"\n[ \t]*\n\s*", src[a:b]):
        if src[pos : a + m.start()].strip():
            out.append((pos, a + m.start()))
        pos = a + m.end()
    if src[pos:b].strip():
        out.append((pos, b))
    return out


NUMWORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
}  # fmt: skip
ORDINALS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6,
    "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
}  # fmt: skip


def _normalise_said(said: str) -> str:
    s = " " + said.lower() + " "
    for w, n in NUMWORDS.items():
        s = re.sub(rf"\b{w}\b", str(n), s)
    s = re.sub(r"(\d)\s+(?:point|dot)\s+(\d)", r"\1.\2", s)
    s = re.sub(r"§\s*", "section ", s)
    return s


def resolve(p: Project, said: str) -> Region | None:
    """The part of the paper a remark names, or None."""
    paper = Paper(p)
    s = _normalise_said(said)
    region: Region | None = None
    if re.search(r"\babstract\b", s):
        region = paper.abstract()
    if region is None:
        m = re.search(r"\b(?:sub)*(?:section|chapter|appendix)\s+([0-9a-z](?:\.\d+)*)\b", s)
        if m:
            want = m.group(1).upper() if m.group(1).isalpha() else m.group(1)
            hit = next((h for h in paper.headings if h.number == want), None)
            if hit:
                region = paper.section(hit)
    if region is None:
        best: tuple[int, Heading] | None = None
        for h in paper.headings:
            t = " ".join(re.findall(r"[a-z0-9]+", h.title.lower()))
            if not t:
                continue
            forms = {t, t[:-1] if t.endswith("s") else t + "s"}
            if any(re.search(rf"\b{re.escape(f)}\b", s) for f in forms) and (best is None or len(t) > best[0]):
                best = (len(t), h)
        if best:
            region = paper.section(best[1])
    if region is None:
        return None
    m = re.search(
        r"\b(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|last|\d+(?:st|nd|rd|th))\s+paragraph\b", s
    )  # noqa: E501
    if m:
        paras = paragraphs(paper.text[region.file], region.start, region.end)
        w = m.group(1)
        k = -1 if w == "last" else (ORDINALS.get(w) or int(re.match(r"\d+", w).group(0))) - 1  # type: ignore[union-attr]
        if paras and -len(paras) <= k < len(paras):
            a, b = paras[k]
            which = "the last paragraph" if k == -1 else f"paragraph {k + 1}"
            region = Region(region.file, a, b, f"{which} of {region.label}", region.warnings)
    return region


def region_for_span(span: lx.SourceSpan, p: Project, label: str = "the marked text") -> Region:
    return Region(p.rel(span.file), span.start, span.end, label)


def region_at_cursor(p: Project, rel: str, pos: int) -> Region:
    """An empty region at the end of the paragraph holding the cursor."""
    src = p.root.joinpath(rel).read_text(errors="replace")
    pos = max(0, min(pos, len(src)))
    m = re.compile(r"\n[ \t]*\n").search(src, pos)
    end = max(m.start() if m else len(src.rstrip()), pos)
    return Region(rel, end, end, f"after the paragraph at line {src.count(chr(10), 0, end) + 1} of {rel}")


# ---- routing when nothing was marked or named -----------------------------------

PLAN_SYSTEM = """You route a scientist's spoken instruction about their LaTeX paper to the part of
the paper it is about. You get a numbered list of the paper's parts. Answer with one line and
nothing else:

<where region="R3" at="replace" op="summarize"/>

region: a part's id, or "cursor" for the place the author's cursor is at (only if listed), or
"none" if the instruction does not say which part. at: replace (the change is to the part
itself), start or end (new text goes at the start or end of the part). op: summarize, expand,
rewrite, draft (new text), or edit (any other change)."""


def plan(
    p: Project, said: str, complete: Any, cursor: tuple[str, int] | None, material: list[str]
) -> tuple[Region | None, str | None, str | None]:
    paper = Paper(p)
    rows, regions = [], {}
    for k, (_key, reg) in enumerate(paper.outline(), 1):
        words = len(paper.text[reg.file][reg.start : reg.end].split())
        rows.append(f"R{k}: {reg.label} ({reg.file}, {words} words)")
        regions[f"R{k}"] = reg
    if cursor:
        rows.append(f"cursor: line {paper.text.get(cursor[0], '').count(chr(10), 0, cursor[1]) + 1} of {cursor[0]}")
    if material:
        rows.append("Material supplied: " + ", ".join(material))
    msgs = [
        {"role": "system", "content": PLAN_SYSTEM},
        {"role": "user", "content": f"What they said: {said!r}\n\nParts of the paper:\n" + "\n".join(rows)},
    ]
    try:
        reply = call(complete, msgs, 200)
    except Exception:  # noqa: BLE001 - routing is best effort
        return None, None, None
    m = re.search(r'region="([^"]+)"', reply)
    at = re.search(r'at="(\w+)"', reply)
    op = re.search(r'op="(\w+)"', reply)
    where = at.group(1) if at and at.group(1) in ("replace", "start", "end") else None
    opname = op.group(1) if op and op.group(1) in ("summarize", "expand", "rewrite", "draft", "edit") else None
    if not m or m.group(1) == "none":
        return None, where, opname
    if m.group(1) == "cursor" and cursor:
        return region_at_cursor(p, *cursor), "end", opname or "draft"
    return regions.get(m.group(1)), where, opname


# ---- writing ----------------------------------------------------------------------

REGION_SYSTEM = """You write LaTeX for a scientist's paper, following what they said.
You get one region of the source (a section, the abstract, a passage they marked) or a point
where new text goes, with a little of the text around it for flow.

Answer in this format and nothing else (no JSON, no code fences, no escaping: write LaTeX as is):

<text>
the LaTeX you write
</text>
<note>one short sentence for the author</note>

- Replace: your <text> replaces the whole region. Write all of it, not only the parts that change.
- Insert: your <text> goes at the marked point. Do not repeat the text around it.
- Keep every \\label, \\cite, \\ref and every equation of the region unless asked to remove them.
  Cite only keys listed in the bibliography of the paper map.
- Add no sectioning commands unless asked to.
- Keep the author's voice and follow the house style.
- Writing from supplied material: state only what the material or the paper supports. Do not
  invent numbers, results or references.
- If what they said is a question or a comment, not a change, give no <text> and answer in <note>."""

TASKS = {
    "summarize": "Replace the region with a shorter version that keeps its substance.",
    "expand": "Replace the region with a longer, more detailed version.",
    "rewrite": "Replace the region with a rewritten version.",
    "draft": "Replace the region with new text.",
    "edit": "Replace the region with a version that makes the change asked for.",
}


def call(complete: Any, messages: list[dict[str, Any]], max_tokens: int) -> str:
    try:
        return str(complete(messages, max_tokens=max_tokens))
    except TypeError:  # a completer without options (tests, older stand-ins)
        return str(complete(messages))


def output_budget(op: str, where: str, region_chars: int, material_chars: int) -> int:
    tokens = region_chars / CHARS_PER_TOKEN
    if where != "replace":
        want = 2500 + min(material_chars / CHARS_PER_TOKEN / 4, 4000)
    elif op == "expand":
        want = tokens * 2.5 + 1500
    elif op == "summarize":
        want = tokens * 0.8 + 800
    else:
        want = tokens * 1.4 + 1000
    return int(max(1024, want))


_TEXT = re.compile(r"<text>(.*?)</text>", re.S)
_NOTE = re.compile(r"<note>(.*?)</note>", re.S)


def _bib_keys(p: Project) -> set[str]:
    keys: set[str] = set()
    for f in p.root.rglob("*.bib"):
        if not any(x.startswith(".") for x in f.relative_to(p.root).parts):
            keys |= set(re.findall(r"@\w+\s*\{\s*([^,\s]+)\s*,", f.read_text(errors="replace")))
    return keys


def _cites(t: str) -> set[str]:
    out: set[str] = set()
    for m in re.finditer(r"\\(?:no)?cite[a-zA-Z]*\*?(?:\[[^\]]*\]){0,2}\{([^}]*)\}", t):
        out |= {k.strip() for k in m.group(1).split(",") if k.strip()}
    return out


def _refs(t: str) -> set[str]:
    return set(re.findall(r"\\(?:eq|c|C|auto|page|name)?ref\*?\{([^}]+)\}", t))


def _math(t: str) -> int:
    t = _mask(t)
    envs = len(re.findall(r"\\begin\{(?:equation|align|gather|multline|eqnarray)\*?\}", t))
    display = len(re.findall(r"\\\[|\$\$", t))
    inline = len(re.findall(r"(?<!\\)\$", t)) // 2
    return envs + display + inline


def check(p: Project, old: str, new: str, said: str, replacing: bool) -> list[str]:
    """What a region rewrite lost or invented."""
    warn = []
    removing = re.search(r"\b(remove|drop|delete|without|cut)\b", said.lower())
    if replacing and not removing:
        if lost := sorted(set(LABEL.findall(old)) - set(LABEL.findall(new))):
            warn.append("dropped label(s): " + ", ".join(lost))
        if lost := sorted(_cites(old) - _cites(new)):
            warn.append("dropped citation(s): " + ", ".join(lost))
        if lost := sorted(_refs(old) - _refs(new)):
            warn.append("dropped reference(s) to: " + ", ".join(lost))
        a, b = _math(old), _math(new)
        if b < a:
            warn.append(f"math: {a} formula(s) before, {b} after")
    known = _bib_keys(p)
    if known and (unknown := sorted(_cites(new) - known - _cites(old))):
        warn.append("cites keys not in the bibliography: " + ", ".join(unknown))
    return warn


def anchored_edit(src: str, start: int, end: int, new: str) -> dict[str, str]:
    """A literal edit replacing src[start:end] with new, carrying just enough of
    the surrounding text to occur once in src."""
    a, b, step = start, end, 40
    while True:
        old = src[a:b]
        if old and src.count(old) == 1:
            break
        if a == 0 and b == len(src):
            break
        a, b = max(0, a - step), min(len(src), b + step)
        step *= 2
    return {"old": src[a:b], "new": src[a:start] + new + src[end:b]}


def messages(
    src: str,
    region: Region,
    where: str,
    op: str,
    said: str,
    material_names: list[str],
    paper: lx.PaperContext | None,
    around: int = 800,
) -> list[dict[str, Any]]:
    a, b = region.start, region.end
    body = src[a:b]
    before = src[max(0, a - around) : a]
    after = src[b : b + around]
    words = len(body.split())
    lines = [f"What they said: {said!r}"]
    if where == "replace":
        lines.append(f"Task: {TASKS.get(op, TASKS['edit'])}")
        lines.append(
            f"Region: {region.label}, {region.file} lines {src.count(chr(10), 0, a) + 1}-"
            f"{src.count(chr(10), 0, b) + 1}, {words} words."
        )
    else:
        point = "the start" if where == "start" else "the end"
        lines.append(f"Task: write new text to insert at {point} of the region (the region itself stays as it is).")
        lines.append(f"Region: {region.label}, {region.file}, {words} words.")
    if material_names:
        lines.append(f"Use the supplied material: {', '.join(material_names)} (given above).")
    lines.append("")
    lines.append("Text before the region (for flow only, not to be repeated):\n" + before)
    lines.append("<region>\n" + body + "\n</region>")
    lines.append("Text after the region (for flow only, not to be repeated):\n" + after)
    return [lx.system_message(paper, base=REGION_SYSTEM), {"role": "user", "content": "\n".join(lines)}]


def propose_region(
    p: Project,
    region: Region,
    where: str,
    op: str,
    said: str,
    complete: Any,
    paper: lx.PaperContext | None,
    material_names: list[str],
    material_chars: int = 0,
) -> dict[str, Any]:
    """One part of a proposal: the region rewritten, or text inserted at it."""
    f = p.root / region.file
    src = f.read_text(errors="replace")
    a, b = region.start, region.end
    if where == "start":
        a = b = region.start
    elif where == "end":
        a = b = region.end
    part: dict[str, Any] = {
        "file": region.file,
        # where the change is: the region, or the point new text goes in
        "line_start": src.count("\n", 0, a) + 1,
        "line_end": src.count("\n", 0, b) + 1,
        "span": src[region.start : region.end][:2000],
        "method": "region",
        "region": region.label,
        "op": op,
        "where": where,
        "edits": [],
        "note": "",
        "diff": "",
        "error": None,
        "warnings": list(region.warnings),
        "usage": None,
    }
    from .projects import version_of

    part["base_version"] = version_of(src)
    budget = output_budget(op, where, region.end - region.start, material_chars)
    if budget > OUTPUT_CAP:
        words = len(src[region.start : region.end].split())
        part["error"] = (
            f"{region.label} is too long to {op} in one reply ({words} words); name a subsection or a paragraph instead"
        )
        return part
    from .ctxconfig import load as load_config

    around = int(load_config(p)["regions"]["context_chars"])
    msgs = messages(src, region, where, op, said, material_names, paper, around)
    calls_before = len(getattr(complete, "calls", []))
    try:
        reply = call(complete, msgs, budget)
    except Exception as exc:  # noqa: BLE001 - report, don't crash a batch
        part["error"] = f"model call failed: {exc}"
        return part
    calls = getattr(complete, "calls", [])
    part["usage"] = calls[-1] if len(calls) > calls_before else None
    note = _NOTE.search(reply)
    part["note"] = note.group(1).strip() if note else ""
    m = _TEXT.search(reply)
    if not m:
        if "<text>" in reply:
            part["error"] = "the reply was cut off before it ended; ask for less, or for one subsection at a time"
        elif not part["note"]:
            part["note"] = reply.strip()[:600]
        return part
    text = m.group(1).strip("\n")
    if where == "replace":
        new_body = text.strip()
    elif where == "end":
        new_body = "\n\n" + text.strip()
    else:
        new_body = text.strip() + "\n\n"
    edit = anchored_edit(src, a, b, new_body)
    new_src = src[:a] + new_body + src[b:]
    part["edits"] = [edit]
    part["warnings"] += check(p, src[region.start : region.end], text, said, where == "replace")
    part["diff"] = "".join(
        difflib.unified_diff(src.splitlines(True), new_src.splitlines(True), f"a/{region.file}", f"b/{region.file}")
    )
    return part


def with_material(paper: lx.PaperContext | None, material: str) -> lx.PaperContext | None:
    if not material:
        return paper
    return replace(paper or lx.PaperContext(), material=material)
