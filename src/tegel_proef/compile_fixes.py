# ruff: noqa: E501  (prompt text reads better unbroken)
"""Fixes for compile problems the author picked from the last compile.

One model call per problem, with the message, the log around it and the source
around its line, in the same exact-once edit format as spoken edits. Undefined
citations and references are placed where the key is used, with the closest
keys that do exist, so a typo becomes a one-word fix. A problem whose fix lies
outside the sources (a package to install, a bibliography entry to add) comes
back as a note.

Fixes are proposals of kind "compile-fix", in their own lane on Write and
Review; the next compile drops problems that are gone.
"""

from __future__ import annotations

import difflib
import re
import time
import uuid
from pathlib import Path
from typing import Any

from tegel_proef import latex as lx

from .projects import Project, version_of
from .regions import Paper

SOURCE = "compile"

GUIDE = """Fix this LaTeX compile problem. Change only what the fix needs, keep the author's wording,
and keep every other command, citation, label and formula as it is. If the fix does not belong in
the text shown (a package to install, an entry to add to the bibliography, a problem in a class
file), propose no edit and say what to do in the note."""


def _bib_keys(p: Project) -> list[str]:
    keys: list[str] = []
    for f in p.root.rglob("*.bib"):
        if not any(x.startswith(".") for x in f.relative_to(p.root).parts):
            keys += re.findall(r"@\w+\s*\{\s*([^,\s]+)\s*,", f.read_text(errors="replace"))
    return keys


def _labels(paper: Paper) -> list[str]:
    out: list[str] = []
    for rel in dict.fromkeys(f for f, _, _ in paper.segs):
        out += re.findall(r"\\label\{([^}]*)\}", paper.masked[rel])
    return out


def _key_site(paper: Paper, key: str, kind: str) -> tuple[str, int, int] | None:
    """Where an undefined citation or reference key is used: (file, start, end)."""
    cmd = (
        r"\\(?:no)?cite[a-zA-Z]*\*?(?:\[[^\]]*\]){0,2}\{"
        if kind == "citation"
        else r"\\(?:ref|eqref|cref|Cref|autoref|pageref|nameref|vref)\*?\{"
    )
    pat = re.compile(cmd + r"[^}]*\}")
    for rel in dict.fromkeys(f for f, _, _ in paper.segs):
        for m in pat.finditer(paper.masked[rel]):
            if key in [k.strip() for k in m.group(0).split("{", 1)[1].rstrip("}").split(",")]:
                return rel, m.start(), m.end()
    return None


def _span(src: str, rel: str, line_a: int, line_b: int) -> lx.SourceSpan:
    lines = src.splitlines(True)
    a = max(1, min(line_a, len(lines)))
    b = max(a, min(line_b, len(lines)))
    start = sum(len(x) for x in lines[: a - 1])
    end = start + sum(len(x) for x in lines[a - 1 : b])
    return lx.SourceSpan(rel, start, end, a, b, src[start:end], "compile", 1.0)


def _record(problem: dict[str, Any], model: str) -> dict[str, Any]:
    where = f"{problem.get('file')}:{problem.get('line')}" if problem.get("file") else "the log"
    return {
        "id": uuid.uuid4().hex[:12],
        "created": time.time(),
        "annotations": [],
        "instruction": f"Fix: {problem.get('message', '')[:140]}",
        "utterance": "",
        "clauses": [],
        "model": model,
        "kind": "compile-fix",
        "source": SOURCE,
        "confidence": "medium",
        "problem_id": problem.get("id"),
        "problem": {k: problem.get(k) for k in ("kind", "file", "line", "message", "key")},
        "warnings": [],
        "error": None,
        "status": "pending",
        "note": "",
        "where": where,
    }


def propose(
    p: Project, problems: list[dict[str, Any]], complete: Any, model: str, paper: lx.PaperContext | None = None
) -> list[dict[str, Any]]:
    """One proposal (or note) per problem, added to the proposals."""
    tex = Paper(p)
    keys = _bib_keys(p)
    labels = _labels(tex)
    made = []
    for pr in problems:
        rec = _record(pr, model)
        rel, line = pr.get("file"), pr.get("line")
        extra = ""
        if pr.get("key"):
            site = _key_site(tex, pr["key"], pr.get("key_kind", "citation"))
            pool = keys if pr.get("key_kind") == "citation" else labels
            close = difflib.get_close_matches(pr["key"], pool, n=5, cutoff=0.5)
            extra = f"\nThe key «{pr['key']}» does not exist. " + (
                f"Existing keys that look close: {', '.join(close)}."
                if close
                else "No existing key looks close; if it is missing from the bibliography, say so in the note."
            )
            if site:
                rel, line = site[0], tex.text[site[0]].count("\n", 0, site[1]) + 1
        if not rel or not (p.root / rel).is_file() or Path(rel).suffix != ".tex":
            rec.update(
                {
                    "status": "note",
                    "note": "no place in your sources to change: "
                    + (pr.get("message") or "")[:200]
                    + (extra and " " + extra.strip()),
                }
            )
            made.append(rec)
            continue
        src = (p.root / rel).read_text(errors="replace")
        line = int(line or 1)
        line_end = int(pr.get("line_end") or line)
        span = _span(src, rel, line, line_end)
        instruction = (
            f"{GUIDE}\n\nThe problem ({pr.get('kind', 'error')}): {pr.get('message', '')}"
            + (f"\nTeX shows: {pr['context']}" if pr.get("context") else "")
            + (f"\nThe log around it:\n{pr['log']}" if pr.get("log") else "")
            + extra
        )
        calls_before = len(getattr(complete, "calls", []))
        prop = lx.propose(src, span, instruction, complete, context=12, kind="text", utterance="", paper=paper)
        calls = getattr(complete, "calls", [])
        usage = calls[-1] if len(calls) > calls_before else None
        part = {
            "file": rel,
            "line_start": span.line_start,
            "line_end": span.line_end,
            "span": span.text[:2000],
            "method": "compile",
            "edits": prop.edits if not prop.error else [],
            "note": prop.note,
            "diff": prop.diff if not prop.error else "",
            "base_version": version_of(src),
            "error": None,
            "usage": usage,
        }
        rec.update({k: part[k] for k in ("file", "line_start", "line_end", "span", "method", "edits", "note", "diff")})
        rec["parts"] = [part]
        rec["usage"] = usage
        if prop.error:
            rec.update(
                {"status": "note", "note": f"no usable fix ({prop.error})" + (f": {prop.note}" if prop.note else "")}
            )
        elif not prop.edits:
            rec["status"] = "note"
            rec["note"] = prop.note or "the model proposed no change"
        made.append(rec)
    p.merge_proposals(made)
    return made


def stale(p: Project, problems: list[dict[str, Any]]) -> int:
    """After a compile: fixes for problems that are gone are marked resolved."""
    ids = {x.get("id") for x in problems}
    n = 0
    with p.lock():
        props = p.proposals()
        for r in props.values():
            if r.get("kind") == "compile-fix" and r["status"] in ("pending", "note") and r.get("problem_id") not in ids:
                r.update({"status": "resolved", "decided": time.time()})
                n += 1
        if n:
            p.save_proposals(props)
    return n
