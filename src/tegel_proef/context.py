"""What the model knows about a paper beyond the window it edits.

Three layers, most stable first (the first two form the cached prefix):

1. house style: ``proef-style.md`` in the project, written by the author;
2. paper map: title, abstract, section outline with labels, figures and
   tables with their printed numbers and captions, equation labels, macros
   and the bibliography (key, first author, year, title), in document order
   (following \\input and \\include from the main file); rebuilt only when a
   source file changes;
3. recent decisions: the last edits accepted or rejected on this paper.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any

from tegel_proef import latex as lx

from .projects import Project

STYLE_FILE = "proef-style.md"
DEFAULT_STYLE = """# House style for this paper

The model follows these rules in every edit it proposes. Edit them freely;
they are versioned with the paper.

- Change only what was asked; keep the author's wording elsewhere.
- Keep the document's spelling convention (British or American) as it is.
- Keep LaTeX commands, citations, labels and cross-references intact.
- Prefer short sentences and plain words.
"""

MAP_LIMIT = 16000  # characters; the bibliography is cut first
SECTION = re.compile(r"\\(part|chapter|section|subsection|subsubsection|paragraph)\*?\s*(?:\[[^\]]*\])?\s*\{")
INCLUDE = re.compile(r"\\(?:input|include|subfile)\s*\{([^}]+)\}")
BIBFILES = re.compile(r"\\(?:bibliography|addbibresource)\s*\{([^}]+)\}")
LABEL = re.compile(r"\\label\s*\{([^}]+)\}")
NEWCMD = re.compile(r"\\(?:re)?newcommand\*?\s*\{?\\([A-Za-z@]+)\}?\s*(?:\[(\d)\])?(?:\[[^\]]*\])?\s*\{")
DEF = re.compile(r"\\def\\([A-Za-z@]+)\s*\{")
MATHOP = re.compile(r"\\DeclareMathOperator\*?\s*\{\\([A-Za-z@]+)\}\s*\{([^}]*)\}")
ENV = re.compile(r"\\begin\{(figure\*?|table\*?|wrapfigure|SCfigure)\}")
EQENV = re.compile(r"\\begin\{(equation\*?|align\*?|gather\*?|multline\*?|eqnarray\*?)\}")
BIBENTRY = re.compile(r"@(\w+)\s*\{\s*([^,\s]+)\s*,", re.S)


def _strip_comments(src: str) -> str:
    return re.sub(r"(?<!\\)%.*", "", src)


def _group(src: str, i: int) -> tuple[str, int]:
    """The brace group starting at src[i] == '{' (nested braces allowed)."""
    depth, j = 0, i
    while j < len(src):
        c = src[j]
        if c == "\\":
            j += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return src[i + 1 : j], j + 1
        j += 1
    return src[i + 1 :], len(src)


def _plain(tex: str, limit: int = 0) -> str:
    text = " ".join(lx.tex_to_plain(tex)[0].split())
    return text if not limit or len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


def _after(src: str, m: re.Match[str]) -> str:
    """The brace argument of a matched command whose pattern ends at '{'."""
    return _group(src, m.end() - 1)[0]


def document_order(p: Project) -> list[str]:
    """Project .tex files in reading order: the main file, then \\input files
    where they are included; files never included come last."""
    seen: list[str] = []

    def visit(rel: str) -> None:
        if rel in seen:
            return
        f = p.root / rel
        if not f.is_file():
            return
        seen.append(rel)
        for m in INCLUDE.finditer(_strip_comments(f.read_text(errors="replace"))):
            name = m.group(1).strip()
            cand = name if name.endswith(".tex") else name + ".tex"
            visit(str(Path(cand)))

    visit(p.main)
    rest = sorted(
        str(f.relative_to(p.root))
        for f in p.root.rglob("*.tex")
        if not any(x.startswith(".") for x in f.relative_to(p.root).parts)
    )
    return seen + [r for r in rest if r not in seen]


def segments(p: Project) -> list[tuple[str, str, int]]:
    """The sources as LaTeX reads them: (file, text, lines before it in that file),
    in order, each \\input replaced by the included file at that point."""
    out: list[tuple[str, str, int]] = []
    seen: set[str] = set()

    def visit(rel: str) -> None:
        f = p.root / rel
        if rel in seen or not f.is_file():
            return
        seen.add(rel)
        src = _strip_comments(f.read_text(errors="replace"))
        pos = 0
        for m in INCLUDE.finditer(src):
            out.append((rel, src[pos : m.start()], src.count("\n", 0, pos)))
            name = m.group(1).strip()
            visit(str(Path(name if name.endswith(".tex") else name + ".tex")))
            pos = m.end()
        out.append((rel, src[pos:], src.count("\n", 0, pos)))

    for rel in document_order(p):
        visit(rel)
    return out


def _numbers(p: Project) -> dict[str, str]:
    """label -> printed number, from the last compile's .aux files."""
    out: dict[str, str] = {}
    for aux in list(p.build.glob("*.aux")) + list(p.root.glob("*.aux")):
        for num, labels in lx.aux_labels(aux.read_text(errors="replace")).items():
            for lab in labels:
                out.setdefault(lab, num)
    return out


def _bib_entries(text: str) -> list[str]:
    rows = []
    for m in BIBENTRY.finditer(text):
        kind, key = m.group(1).lower(), m.group(2)
        if kind in ("comment", "string", "preamble"):
            continue
        body_start = m.end()
        nxt = BIBENTRY.search(text, body_start)
        body = text[body_start : nxt.start() if nxt else len(text)]

        def field(name: str, body: str = body) -> str:
            f = re.search(rf"\b{name}\s*=\s*", body, re.I)
            if not f:
                return ""
            k = f.end()
            if k < len(body) and body[k] == "{":
                return _group(body, k)[0]
            if k < len(body) and body[k] == '"':
                e = body.find('"', k + 1)
                return body[k + 1 : e]
            return re.match(r"[^,\n}]*", body[k:]).group(0)  # type: ignore[union-attr]

        authors = _plain(field("author"))
        first = authors.split(" and ")[0].strip()
        surname = first.split(",")[0].strip() if "," in first else (first.split()[-1] if first else "")
        etal = " et al." if " and " in authors else ""
        year = _plain(field("year") or field("date"))[:4]
        title = _plain(field("title"), 90)
        rows.append(f"{key}: {surname}{etal} {year}. {title}".strip())
    return rows


_cache: dict[str, tuple[tuple[Any, ...], str]] = {}
_lock = threading.Lock()


def paper_map(p: Project, limit: int = MAP_LIMIT) -> str:
    files = document_order(p)
    bibs = sorted(
        str(f.relative_to(p.root))
        for f in p.root.rglob("*.bib")
        if not any(x.startswith(".") for x in f.relative_to(p.root).parts)
    )
    aux = sorted(p.build.glob("*.aux"))
    key = (
        (limit,)
        + tuple((r, (p.root / r).stat().st_mtime) for r in files + bibs)
        + tuple((str(a), a.stat().st_mtime) for a in aux)
    )
    with _lock:
        hit = _cache.get(str(p.root))
        if hit and hit[0] == key:
            return hit[1]
    text = _build_map(p, files, bibs, limit)
    with _lock:
        _cache[str(p.root)] = (key, text)
    return text


def _build_map(p: Project, files: list[str], bibs: list[str], limit: int = MAP_LIMIT) -> str:
    nums = _numbers(p)
    title = abstract = ""
    outline: list[str] = []
    floats: list[str] = []
    equations: list[str] = []
    macros: list[str] = []
    used_bibs: list[str] = []
    levels = ["part", "chapter", "section", "subsection", "subsubsection", "paragraph"]
    counters = [0] * len(levels)
    for rel, src, base in segments(p):
        line_of = lambda i, src=src, base=base: base + src.count("\n", 0, i) + 1  # noqa: E731
        if not title and (m := re.search(r"\\title\s*(?:\[[^\]]*\])?\s*\{", src)):
            title = _plain(_after(src, m), 200)
        if not abstract and (m := re.search(r"\\begin\{abstract\}(.*?)\\end\{abstract\}", src, re.S)):
            abstract = _plain(m.group(1), 1200)
        for m in SECTION.finditer(src):
            depth = levels.index(m.group(1))
            name = _plain(_after(src, m), 120)
            lab = LABEL.search(src[m.end() : m.end() + 300])
            starred = src[m.start() : m.end()].find("*") >= 0
            computed = ""
            if not starred and depth >= 2:  # number sections as LaTeX does (article-style)
                counters[depth] += 1
                for k in range(depth + 1, len(levels)):
                    counters[k] = 0
                computed = ".".join(str(c) for c in counters[2 : depth + 1])
            num = (nums.get(lab.group(1), "") if lab else "") or computed
            tag = f" \\label{{{lab.group(1)}}}" if lab else ""
            outline.append(
                f"{'  ' * max(0, depth - 2)}- {num + ' ' if num else ''}{name}{tag}  [{rel}:{line_of(m.start())}]"
            )
        for m in ENV.finditer(src):
            end = src.find("\\end{" + m.group(1) + "}", m.end())
            body = src[m.end() : end if end > 0 else len(src)]
            cap_m = re.search(r"\\caption\s*(?:\[[^\]]*\])?\s*\{", body)
            cap = _plain(_after(body, cap_m), 160) if cap_m else ""
            labs = LABEL.findall(body)
            flab: str = labs[0] if labs else ""
            kind = "Table" if m.group(1).startswith("table") else "Figure"
            num = nums.get(flab, "?") if flab else "?"
            labtag = (" \\label{" + flab + "}") if flab else ""
            floats.append(f"- {kind} {num}{labtag}: {cap}  [{rel}:{line_of(m.start())}]")
        for m in EQENV.finditer(src):
            end = src.find("\\end{" + m.group(1) + "}", m.end())
            for lab in LABEL.findall(src[m.end() : end if end > 0 else len(src)]):
                equations.append(f"({nums.get(lab, '?')}) \\label{{{lab}}} [{rel}:{line_of(m.start())}]")
        for m in NEWCMD.finditer(src):
            body = _after(src, m)
            args = f"[{m.group(2)}]" if m.group(2) else ""
            macros.append(f"\\{m.group(1)}{args} -> {' '.join(body.split())[:80]}")
        for m in DEF.finditer(src):
            macros.append(f"\\{m.group(1)} -> {' '.join(_after(src, m).split())[:80]}")
        for m in MATHOP.finditer(src):
            macros.append(f"\\{m.group(1)} -> operator {m.group(2)}")
        for m in BIBFILES.finditer(src):
            for name in m.group(1).split(","):
                name = name.strip()
                used_bibs.append(name if name.endswith(".bib") else name + ".bib")

    parts = [f"Files in reading order: {', '.join(files)}"]
    if title:
        parts.append(f"Title: {title}")
    if abstract:
        parts.append(f"Abstract: {abstract}")
    if outline:
        parts.append("Outline:\n" + "\n".join(outline))
    if floats:
        parts.append("Figures and tables (numbers from the last compile):\n" + "\n".join(floats))
    if equations:
        parts.append("Numbered equations: " + "; ".join(equations))
    if macros:
        parts.append("Macros defined in the paper:\n" + "\n".join(f"- {m}" for m in macros[:60]))
    bib_rows: list[str] = []
    for b in [b for b in bibs if not used_bibs or Path(b).name in {Path(u).name for u in used_bibs}]:
        bib_rows += _bib_entries((p.root / b).read_text(errors="replace"))
    head = "\n\n".join(parts)
    if bib_rows:
        room = limit - len(head) - 200
        shown, size = [], 0
        for r in bib_rows:
            if size + len(r) + 3 > room:
                break
            shown.append(r)
            size += len(r) + 3
        more = f"\n(... {len(bib_rows) - len(shown)} more entries not shown)" if len(shown) < len(bib_rows) else ""
        head += (
            f"\n\nBibliography ({len(bib_rows)} entries; cite with these keys):\n"
            + "\n".join(f"- {r}" for r in shown)
            + more
        )
    return head[:limit]


def style(p: Project) -> str:
    f = p.root / STYLE_FILE
    return f.read_text(errors="replace") if f.is_file() else DEFAULT_STYLE


def decisions(p: Project, n: int = 8) -> str:
    """The last n decided proposals, newest last, each as instruction and change."""
    done = [r for r in p.proposals().values() if r.get("status") in ("accepted", "rejected")]
    done.sort(key=lambda r: r.get("accepted") or r.get("decided") or r.get("created") or 0)
    rows = []
    for r in done[-n:]:
        e = (r.get("edits") or [{}])[0]
        old = " ".join(str(e.get("old", "")).split())[:140]
        new = " ".join(str(e.get("new", "")).split())[:140]
        change = f": '{old}' -> '{new}'" if old or new else ""
        rows.append(f"- {r['status']}: \u201c{r.get('instruction', '')[:120]}\u201d{change}")
    return "\n".join(rows)


def paper_context(p: Project, cache: bool = True) -> lx.PaperContext:
    """The layers proef-context.yaml asks for."""
    from . import ctxconfig, summaries

    cfg = ctxconfig.load(p)
    parts = []
    if cfg["map"]["enabled"] and cfg["map"]["max_chars"]:
        parts.append(paper_map(p, cfg["map"]["max_chars"]))
    if cfg["summaries"]["enabled"]:
        # the summaries change only when a section does, so they share the map's cache block
        parts.append(summaries.render(p))
    return lx.PaperContext(
        style=style(p) if cfg["house_style"]["enabled"] else "",
        paper="\n\n".join(x for x in parts if x),
        decisions=decisions(p, cfg["decisions"]["count"]) if cfg["decisions"]["count"] else "",
        cache=cache,
    )
