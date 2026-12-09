# ruff: noqa: E501  (record literals read better unbroken)
"""Repeated changes: after an accepted edit, the same change elsewhere in the paper.

The accepted edit is split into word-level substitutions ("fibers" -> "fibres",
"\\vv" -> "\\species", "data set" -> "dataset"). Each one is searched for in every
source file, outside comments and label, reference and citation keys, with
whole-word boundaries; a lowercase change also finds its capitalised form at
the start of a sentence. Places where the new text is already in place are
skipped. One fast model call then checks the candidates in context and keeps
those where the same change reads right; without a model, they are kept as
unchecked (medium confidence).

Every candidate becomes a suggestion: an ordinary proposal with kind
"repeat", a source, a confidence, the reason (the change it repeats), and a
group, so all repeats of one change can be accepted together in one commit.
"""

from __future__ import annotations

import difflib
import re
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any

from . import ctxconfig
from .projects import Project, version_of
from .regions import Paper, anchored_edit, call

SOURCE = "repeated change"
_TOKEN = re.compile(r"\\[A-Za-z@]+\*?|[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*|[^\sA-Za-z0-9]")
_KEYS = re.compile(
    r"\\(?:label|ref|eqref|cref|Cref|autoref|pageref|cite[a-zA-Z]*|input|include|includegraphics|bibliography)\*?(?:\[[^\]]*\])?\{[^}]*$"
)  # noqa: E501
_running: dict[str, bool] = {}

CHECK_SYSTEM = """An author changed some wording in their LaTeX paper. Below is the change, where
they made it, and other places in the paper where the old wording still occurs. For each place,
decide whether the same change belongs there too: yes when it is the same term, spelling or
usage; no when the old wording means something else there or must stay (a quotation, a name,
a different sense).

Answer with one line and nothing else: <keep>the numbers of the places to change, comma separated</keep>
(<keep></keep> if none)."""


@dataclass
class Pair:
    old: str
    new: str


def substitutions(old: str, new: str) -> list[Pair]:
    """Word-level substitutions in one edit: runs of changed tokens, old to new."""
    ta = [(m.group(0), m.start(), m.end()) for m in _TOKEN.finditer(old)]
    tb = [(m.group(0), m.start(), m.end()) for m in _TOKEN.finditer(new)]
    sm = difflib.SequenceMatcher(a=[t[0] for t in ta], b=[t[0] for t in tb], autojunk=False)
    out = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op != "replace" or not (1 <= i2 - i1 <= 6) or not (1 <= j2 - j1 <= 8):
            continue
        a = old[ta[i1][1] : ta[i2 - 1][2]]
        b = new[tb[j1][1] : tb[j2 - 1][2]]
        words = [t[0] for t in ta[i1:i2]]
        # something worth searching for: a word of three letters or more, or a macro
        if not any(len(w) >= 3 and w[0].isalnum() or w.startswith("\\") for w in words):
            continue
        if a.strip() == b.strip():
            continue
        out.append(Pair(a, b))
    seen: set[tuple[str, str]] = set()
    return [x for x in out if not ((x.old, x.new) in seen or seen.add((x.old, x.new)))]  # type: ignore[func-returns-value]


def _bounded(src: str, i: int, j: int, a: str) -> bool:
    if a[0].isalnum() and i > 0 and (src[i - 1].isalnum() or src[i - 1] == "\\"):
        return False
    if (a[-1].isalnum() or a.startswith("\\")) and j < len(src) and src[j].isalpha():
        return False
    return not (a[-1].isdigit() and j < len(src) and src[j].isdigit())


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def find(paper: Paper, pair: Pair) -> list[tuple[str, int, int, str]]:
    """Other places with the old wording: (file, start, end, replacement)."""
    forms = [(pair.old, pair.new)]
    if pair.old[:1].islower() and pair.new[:1].islower():
        forms.append((_cap(pair.old), _cap(pair.new)))
    out = []
    for rel in dict.fromkeys(f for f, _, _ in paper.segs):
        src, masked = paper.text[rel], paper.masked[rel]
        for a, b in forms:
            k = b.find(a)  # the new text may contain the old (cambium -> vascular cambium)
            pos = masked.find(a)
            while pos != -1:
                end = pos + len(a)
                line_start = masked.rfind("\n", 0, pos) + 1
                already = k >= 0 and src[pos - k : pos - k + len(b)] == b
                if not already and _bounded(src, pos, end, a) and not _KEYS.search(masked[line_start:pos]):
                    out.append((rel, pos, end, b))
                pos = masked.find(a, end)
    order = {rel: k for k, rel in enumerate(dict.fromkeys(f for f, _, _ in paper.segs))}
    return sorted(out, key=lambda x: (order[x[0]], x[1]))


def _context(src: str, i: int, j: int, n: int = 160) -> str:
    a = src.rfind("\n\n", 0, max(0, i - n))
    s = max(a + 2 if a >= 0 else 0, i - n)
    e = min(len(src), j + n)
    return " ".join((src[s:i] + "⟦" + src[i:j] + "⟧" + src[j:e]).split())


def check(complete: Any, pair: Pair, instruction: str, example: str, places: list[str]) -> set[int] | None:
    """Which places (1-based) the model keeps, or None if it gave no usable answer."""
    rows = "\n".join(f"{k}. {c}" for k, c in enumerate(places, 1))
    user = (
        f"The change: «{pair.old}» → «{pair.new}»\n"
        f"What the author said: {instruction!r}\n"
        f"Where they made it: {example}\n\n"
        f"Other places (the old wording between ⟦ ⟧):\n{rows}"
    )
    try:
        reply = call(complete, [{"role": "system", "content": CHECK_SYSTEM}, {"role": "user", "content": user}], 300)
    except Exception:  # noqa: BLE001 - unchecked is still useful
        return None
    m = re.search(r"<keep>(.*?)</keep>", reply, re.S)
    if not m:
        return None
    return {int(x) for x in re.findall(r"\d+", m.group(1))}


def suggest(p: Project, accepted: dict[str, Any], complete: Any = None, model: str = "") -> list[dict[str, Any]]:
    """Suggestions repeating the changes of one accepted proposal."""
    cfg = ctxconfig.load(p)["repeats"]
    if not cfg["enabled"]:
        return []
    edits = [e for pt in accepted.get("parts") or [] for e in pt.get("edits") or []] or accepted.get("edits") or []
    pairs: list[Pair] = []
    for e in edits:
        pairs += [x for x in substitutions(e.get("old", ""), e.get("new", "")) if x not in pairs]
    if not pairs:
        return []
    paper = Paper(p)
    made: list[dict[str, Any]] = []
    instruction = str(accepted.get("instruction") or "")
    for k, pair in enumerate(pairs):
        places = find(paper, pair)[: int(cfg["max"]) - len(made)]
        if not places:
            continue
        keep: set[int] | None = None
        if complete is not None and cfg["check_with_model"]:
            first = next((e for e in edits if pair.new in e.get("new", "")), edits[0])
            example = " ".join(first.get("new", "").split())[:300]
            keep = check(complete, pair, instruction, example, [_context(paper.text[f], i, j) for f, i, j, _ in places])
        group = f"rep-{accepted.get('id', 'x')}-{k}"
        for n, (rel, i, j, b) in enumerate(places, 1):
            if keep is not None and n not in keep:
                continue
            src = paper.text[rel]
            edit = anchored_edit(src, i, j, b)
            new_src = src[:i] + b + src[j:]
            line = src.count("\n", 0, i) + 1
            why = f"same change as «{pair.old}» → «{pair.new}» (“{instruction[:80]}”)"
            part = {
                "file": rel,
                "line_start": line,
                "line_end": src.count("\n", 0, j) + 1,
                "span": src[i:j],
                "method": "repeat",
                "edits": [edit],
                "at": [i, j, b],  # exact place in the file as it was (batch accept uses it)
                "note": why,
                "diff": "".join(
                    difflib.unified_diff(src.splitlines(True), new_src.splitlines(True), f"a/{rel}", f"b/{rel}")
                ),
                "base_version": version_of(src),
                "error": None,
                "usage": None,
            }
            made.append(
                {
                    "id": uuid.uuid4().hex[:12],
                    "created": time.time(),
                    "annotations": [],
                    "instruction": f"Repeat: «{pair.old}» → «{pair.new}»",
                    "utterance": "",
                    "clauses": [],
                    "model": model if keep is not None else "",
                    "kind": "repeat",
                    "source": SOURCE,
                    "confidence": "high" if keep is not None else "medium",
                    "group": group,
                    "group_label": f"«{pair.old}» → «{pair.new}»",
                    "from": accepted.get("id"),
                    "status": "pending",
                    "warnings": [],
                    "error": None,
                    **{
                        x: part[x]
                        for x in ("file", "line_start", "line_end", "span", "method", "edits", "note", "diff")
                    },
                    "parts": [part],
                }
            )
        if len(made) >= int(cfg["max"]):
            break
    if made:
        props = p.proposals()
        for r in made:
            props[r["id"]] = r
        p.save_proposals(props)
    return made


def suggest_later(p: Project, accepted: dict[str, Any], complete: Any, model: str) -> bool:
    key = str(p.root)
    if _running.get(key):
        return False
    _running[key] = True

    def go() -> None:
        try:
            suggest(p, accepted, complete, model)
        finally:
            _running[key] = False

    threading.Thread(target=go, daemon=True).start()
    return True


def running(p: Project) -> bool:
    return _running.get(str(p.root), False)
