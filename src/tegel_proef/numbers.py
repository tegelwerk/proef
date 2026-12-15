"""The number guard: which numbers a change adds, removes or alters.

A change to the paper (a voice edit, a fix from a full-paper pass, a change from an
outside review) may reword freely, but a number that appears, disappears or changes
value has to be confirmed by the author before the change is taken. Numbers in TeX
comments, labels, references, citation keys and file names do not count: they are
bookkeeping, not results.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

# commands whose braced argument is a name, not text
_NAME_ARGS = re.compile(
    r"\\(?:label|ref|eqref|autoref|cref|Cref|pageref|cite[a-zA-Z]*|input|include|includegraphics|"
    r"bibliography|bibliographystyle|referencelist|usepackage|documentclass|chk|url|href|"
    r"begin|end|newcommand|renewcommand|def|setlength|hypersetup)\*?(?:\[[^\]]*\])*\{[^{}]*\}"
)
_COMMENT = re.compile(r"(?<!\\)%.*")
# 0.054, 1,000, 12, 3.5e-4, .5 ; a minus sign belongs to the number when it leads it
# (a dash after a digit or another dash is a range, 69--78, not a sign)
_NUM = re.compile(
    r"(?:(?<![\w.\-−])[-−]\s?|(?<![\w.]))(?=\.?\d)(?:\d{1,3}(?:,\d{3})+|\d+)?(?:\.\d+)?(?:[eE][-+]?\d+)?(?![\w])"
)
# inline math: a lone digit there is notation, (1-c)^n or x_2, not a result
_MATH = re.compile(r"(?<!\\)\$[^$]+(?<!\\)\$|\\\(.*?\\\)")
PAPER_SUFFIXES = (".tex", ".bib", ".sty", ".cls", ".bbl")


def _clean(text: str) -> str:
    out = []
    for ln in text.splitlines():
        out.append(_COMMENT.sub("", ln))
    s = "\n".join(out)
    prev = None
    while prev != s:  # nested name arguments
        prev, s = s, _NAME_ARGS.sub(" ", s)
    return s


def numbers(text: str) -> list[tuple[str, str]]:
    """The numbers in a piece of TeX, each with a few words around it."""
    s = _clean(text)
    spans = [(m.start(), m.end()) for m in _MATH.finditer(s)]
    out = []
    for m in _NUM.finditer(s):
        tok = m.group(0)
        if not re.search(r"\d", tok):
            continue
        if re.fullmatch(r"[-−]?\s?\d", tok) and any(a <= m.start() < b for a, b in spans):
            continue
        val = tok.replace("−", "-").replace(" ", "")
        a, b = max(0, m.start() - 40), min(len(s), m.end() + 40)
        ctx = " ".join(s[a:b].split())
        out.append((val, ctx))
    return out


def compare(old: str, new: str) -> dict[str, Any]:
    """Numbers removed and added between two texts. Moving a number around, or
    rewording the words beside it, is no change."""
    o, n = numbers(old), numbers(new)
    co, cn = Counter(v for v, _ in o), Counter(v for v, _ in n)
    gone, came = co - cn, cn - co

    def pick(pairs: list[tuple[str, str]], want: Counter[str]) -> list[dict[str, str]]:
        left = Counter(want)
        res = []
        for v, ctx in pairs:
            if left[v] > 0:
                left[v] -= 1
                res.append({"value": v, "context": ctx})
        return res

    removed, added = pick(o, gone), pick(n, came)
    return {"removed": removed, "added": added, "changed": bool(removed or added)}


def summary(n: dict[str, Any]) -> str:
    """One line: -0.054 +0.048"""
    words = [f"-{x['value']}" for x in n.get("removed", [])] + [f"+{x['value']}" for x in n.get("added", [])]
    return " ".join(words[:12]) + (f" and {len(words) - 12} more" if len(words) > 12 else "")


def merge(parts: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {"removed": [], "added": [], "changed": False}
    for p in parts:
        out["removed"] += p["removed"]
        out["added"] += p["added"]
    out["changed"] = bool(out["removed"] or out["added"])
    return out


def of_proposal(rec: dict[str, Any]) -> dict[str, Any]:
    """The numbers a proposed edit adds or removes, over all its parts."""
    parts = rec.get("parts") or [{"file": rec.get("file"), "edits": rec.get("edits") or []}]
    return merge([compare(e.get("old", ""), e.get("new", "")) for pt in parts for e in pt.get("edits") or []])


def of_diff(diff: str) -> dict[str, Any]:
    """The numbers a unified diff adds or removes in the paper's LaTeX sources, file by
    file (a number moved within a file is no change). Other files the diff touches are
    listed, for information only."""
    per_file: dict[str, tuple[list[str], list[str]]] = {}
    other: list[str] = []
    cur: str | None = None
    for ln in diff.splitlines():
        if ln.startswith("diff --git"):
            m = re.search(r" b/(.+)$", ln)
            name = m.group(1) if m else ""
            cur = name if name.endswith(PAPER_SUFFIXES) else None
            if cur is None:
                other.append(name)
            else:
                per_file.setdefault(cur, ([], []))
        elif cur and ln.startswith("-") and not ln.startswith("---"):
            per_file[cur][0].append(ln[1:])
        elif cur and ln.startswith("+") and not ln.startswith("+++"):
            per_file[cur][1].append(ln[1:])
    out = merge([compare("\n".join(o), "\n".join(n)) for o, n in per_file.values()])
    out["other_files"] = other
    return out


# ---- the ledger: every number in the LaTeX sources, with where it sits -------------------

_ENV = re.compile(r"\\(begin|end)\{(table\*?|tabular\*?|tabularx|longtable|figure\*?|equation\*?|align\*?)\}")
_LABEL = re.compile(r"\\label\{([^}]*)\}")


def ledger(files: dict[str, str]) -> list[dict[str, Any]]:
    """One entry per number in the given LaTeX sources (path -> text): its value, file,
    line, the words around it, and the table or figure it sits in."""
    out: list[dict[str, Any]] = []
    for path in sorted(files):
        if not path.endswith(".tex"):
            continue
        stack: list[str] = []
        label: str | None = None
        for k, raw in enumerate(files[path].splitlines(), 1):
            code = _COMMENT.sub("", raw)
            for m in _ENV.finditer(code):
                env = m.group(2).rstrip("*")
                if m.group(1) == "begin":
                    stack.append(env)
                    if env in ("table", "figure"):
                        label = None
                elif env in stack:
                    while stack and stack.pop() != env:
                        pass
            lab = _LABEL.search(code)
            if lab and any(e in ("table", "figure") for e in stack):
                label = lab.group(1)
            place = next((e for e in reversed(stack) if e in ("tabular", "tabularx", "longtable", "table")), None)
            place = place or next((e for e in reversed(stack) if e in ("figure", "equation", "align")), None)
            for v, ctx in numbers(raw):
                out.append(
                    {
                        "value": v,
                        "file": path,
                        "line": k,
                        "context": ctx,
                        "in": "table" if place in ("tabular", "tabularx", "longtable", "table") else place,
                        "label": label if place else None,
                    }
                )
    return out


def _words(ctx: str) -> str:
    return " ".join(_NUM.sub(" ", ctx).split())


def compare_ledgers(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> dict[str, Any]:
    """What happened to the paper's numbers between two versions: values that changed
    in place, numbers lost, and numbers that are new. A number that only moved, or
    whose surrounding words were reworded, is unchanged."""
    import difflib

    co, cn = Counter(e["value"] for e in old), Counter(e["value"] for e in new)
    gone, came = co - cn, cn - co

    def take(entries: list[dict[str, Any]], want: Counter[str]) -> list[dict[str, Any]]:
        left, res = Counter(want), []
        for e in entries:
            if left[e["value"]] > 0:
                left[e["value"]] -= 1
                res.append(e)
        return res

    lost, added = take(old, gone), take(new, came)
    changed = []
    for e in list(lost):
        best, score = None, 0.0
        for a in added:
            r = difflib.SequenceMatcher(None, _words(e["context"]), _words(a["context"])).ratio()
            r += 0.1 if a["file"] == e["file"] else 0.0
            if r > score:
                best, score = a, r
        if best is not None and score >= 0.6:
            changed.append({"old": e, "new": best})
            lost.remove(e)
            added.remove(best)
    in_tables = sum(1 for e in old if e["in"] == "table")
    return {
        "changed": changed,
        "lost": lost,
        "added": added,
        "counted": {"before": len(old), "after": len(new), "tables_before": in_tables},
        "clean": not (changed or lost or added),
    }
