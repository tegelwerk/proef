# ruff: noqa: E501  (prompt text and patterns read better unbroken)
"""Consistency across the paper: flags to look at, mostly without an edit.

Plain checks, after every compile (cheap, no model):
- a figure or table that is never referenced in the text;
- a reference to a label that does not exist;
- an acronym used before its definition, defined twice, or (low confidence)
  used repeatedly and never defined.
A plain flag whose problem has gone (the figure is now referenced) is marked
resolved by the next run.

Model checks, on request (Review → Consistency), with the whole source:
- numbers stated in one place (the abstract, the conclusion) that disagree with
  the results;
- claims in the introduction or abstract that the results do not back.

Flags count kept/dismissed and mute like house-style rules.
"""

from __future__ import annotations

import re
import time
import uuid
from typing import Any

from . import ctxconfig
from . import rules as rl
from .context import _numbers
from .projects import Project
from .regions import Paper, call

SOURCE = "consistency"
CHECKS = {
    "consistency:unreferenced": "Every figure and table is referenced in the text",
    "consistency:missing-label": "Every reference points to an existing label",
    "consistency:acronym-order": "Acronyms are defined at their first use, once",
    "consistency:acronym-undefined": "Acronyms are defined",
    "consistency:numbers": "Numbers agree between abstract, text and conclusions",
    "consistency:claims": "Claims in the introduction and abstract are backed by the results",
}
PLAIN = [k for k in CHECKS if k not in ("consistency:numbers", "consistency:claims")]
COMMON = set(
    [
        "DNA",
        "RNA",
        "PDF",
        "USA",
        "UK",
        "US",
        "EU",
        "UN",
        "NASA",
        "CPU",
        "GPU",
        "RAM",
        "ID",
        "OK",
        "TV",
        "AI",
        "URL",
        "HTML",
        "HTTP",
        "XML",
        "JSON",
        "API",
        "PhD",
        "MSc",
        "BSc",
        "II",
        "III",
        "IV",
        "VI",
        "VII",
        "VIII",
        "IX",
        "XI",
        "XII",
        "LaTeX",
        "TeX",
        "CC",
        "BY",
    ]
)

_REF = re.compile(r"\\(?:ref|eqref|cref|Cref|autoref|pageref|nameref|vref)\*?\{([^}]*)\}")
_LABEL = re.compile(r"\\label\{([^}]*)\}")
_FLOAT = re.compile(r"\\begin\{(figure|table)\*?\}.*?\\end\{\1\*?\}", re.S)
_MATH = re.compile(
    r"\$\$.*?\$\$|\$[^$]*\$|\\\[.*?\\\]|\\begin\{(equation|align|gather|multline|eqnarray)\*?\}.*?\\end\{\1\*?\}", re.S
)
_KEYS = re.compile(
    r"\\(?:label|ref|eqref|cref|Cref|autoref|pageref|nameref|cite[a-zA-Z]*|input|include|includegraphics|url|href|bibliography|bibliographystyle|usepackage|documentclass|begin|end)\*?(?:\[[^\]]*\])?\{[^}]*\}"
)
_ACRO = re.compile(r"(?<![\\\w-])([A-Z][A-Za-z0-9]*[A-Z][A-Za-z0-9]*)s?(?![\w-])")

SYSTEM = """You check a scientific paper for consistency, the way a careful co-author would before submission.
Find only these two kinds of problem:

1. numbers: a number stated in one place (abstract, introduction, conclusions, a caption) that
   disagrees with the same quantity elsewhere (results, a table, the methods).
2. claims: a claim in the abstract or introduction that the results do not support, or support
   only in part.

Answer with these tags and nothing else (no JSON, no code fences, LaTeX as is):

<flag><kind>numbers</kind><quote>text copied exactly from the paper where the problem is</quote><other>text copied exactly from the place it disagrees with</other><why>a few words</why></flag>
<flag><kind>claims</kind><quote>the claim, copied exactly</quote><why>what the results show instead</why></flag>

Quotes must be short (one sentence or less) and occur once in the paper. Only clear problems: a
wrong flag costs the author more than a missed one. At most {n} flags. If there are none, answer <none/>."""

_FLAG = re.compile(
    r"<flag>\s*<kind>\s*(numbers|claims)\s*</kind>\s*<quote>(.*?)</quote>\s*(?:<other>(.*?)</other>)?\s*(?:<why>(.*?)</why>)?\s*</flag>",
    re.S,
)


def _blank(m: re.Match[str]) -> str:
    return " " * len(m.group(0))


def _prose(masked: str) -> str:
    """Masked text with math and command keys blanked: what a reader reads as words."""
    t = _MATH.sub(_blank, masked)
    return _KEYS.sub(_blank, t)


def _rule(rid: str) -> rl.Rule:
    return rl.Rule(rid, CHECKS[rid], "check")


def plain(p: Project) -> list[dict[str, Any]]:
    """The plain findings: (rule id, file, start, end, why, confidence)."""
    paper = Paper(p)
    files = list(dict.fromkeys(f for f, _, _ in paper.segs))
    nums = _numbers(p)
    found: list[dict[str, Any]] = []

    def add(rid: str, rel: str, i: int, j: int, why: str, conf: str = "high") -> None:
        found.append({"rule": rid, "file": rel, "start": i, "end": j, "why": why, "confidence": conf})

    # labels and references, across every file
    labels: dict[str, tuple[str, int, int]] = {}
    refs: set[str] = set()
    ref_sites: list[tuple[str, str, int, int]] = []
    floats: list[tuple[str, str, int, int, str]] = []
    for rel in files:
        masked = paper.masked[rel]
        for m in _LABEL.finditer(masked):
            labels.setdefault(m.group(1).strip(), (rel, m.start(), m.end()))
        for m in _REF.finditer(masked):
            for key in m.group(1).split(","):
                refs.add(key.strip())
                ref_sites.append((key.strip(), rel, m.start(), m.end()))
        for m in _FLOAT.finditer(masked):
            lab = _LABEL.search(masked, m.start(), m.end())
            if lab:
                floats.append((lab.group(1).strip(), rel, lab.start(), lab.end(), m.group(1)))
    for key, rel, i, j, kind in floats:
        if key not in refs:
            n = nums.get(key)
            what = f"{kind.capitalize()} {n}" if n else f"The {kind} labelled {key}"
            add("consistency:unreferenced", rel, i, j, f"{what} is never referenced in the text")
    seen_missing: set[str] = set()
    for key, rel, i, j in ref_sites:
        if key and key not in labels and key not in seen_missing:
            seen_missing.add(key)
            add("consistency:missing-label", rel, i, j, f"no \\label{{{key}}} anywhere in the paper")

    # acronyms, in reading order
    defs: dict[str, list[tuple[int, str, int, int]]] = {}
    uses: dict[str, list[tuple[int, str, int, int]]] = {}
    order = 0
    for rel, a, b in paper.segs:
        prose = _prose(paper.masked[rel])
        for m in re.finditer(r"\(([A-Z][A-Za-z0-9]*[A-Z][A-Za-z0-9]*)s?\)", prose[a:b]):
            acro = m.group(1)
            before = re.findall(r"[A-Za-z][\w-]*", prose[max(a, a + m.start() - 120) : a + m.start()])[
                -(len(acro) + 3) :
            ]
            if before and any(w[0].lower() == acro[0].lower() for w in before):
                defs.setdefault(acro, []).append((order + m.start(), rel, a + m.start(1), a + m.end(1)))
        for m in _ACRO.finditer(prose[a:b]):
            acro = m.group(1)
            if acro in COMMON or len(acro) > 10 or re.fullmatch(r"[IVXLC]+", acro):
                continue
            uses.setdefault(acro, []).append((order + m.start(), rel, a + m.start(1), a + m.end(1)))
        order += b - a + 1
    for acro, us in uses.items():
        ds = defs.get(acro, [])
        if ds:
            first_def = ds[0][0]
            early = [u for u in us if u[0] < first_def]
            if early:
                _, rel, i, j = early[0]
                drel, dpos = ds[0][1], ds[0][2]
                line = paper.text[drel].count("\n", 0, dpos) + 1
                add(
                    "consistency:acronym-order", rel, i, j, f"{acro} is used here before its definition ({drel}:{line})"
                )
            for _, rel, i, j in ds[1:]:
                add("consistency:acronym-order", rel, i, j, f"{acro} is defined again here", "medium")
        elif len(us) >= 2:
            _, rel, i, j = us[0]
            add("consistency:acronym-undefined", rel, i, j, f"{acro} is used {len(us)} times and never defined", "low")
    return found


def run_plain(p: Project) -> dict[str, Any]:
    """Plain checks: new flags in Review, and flags whose problem is gone resolved."""
    with p.lock():
        return _run_plain(p)


def _run_plain(p: Project) -> dict[str, Any]:
    stats = rl.load_stats(p)
    active = [r for r in PLAIN if not rl.muted(p, r, stats)]
    paper = Paper(p)
    props = p.proposals()
    findings = [f for f in plain(p) if f["rule"] in active]
    current = {(f["rule"], paper.text[f["file"]][f["start"] : f["end"]].strip(), f["file"]) for f in findings}
    resolved = 0
    for r in props.values():
        if (
            r.get("rule_id") in PLAIN
            and r["status"] == "pending"
            and (r["rule_id"], (r.get("span") or "").strip(), r.get("file")) not in current
        ):
            r.update({"status": "resolved", "decided": time.time()})
            resolved += 1
    seen = {
        (r.get("rule_id"), (r.get("span") or "").strip(), r.get("file"))
        for r in props.values()
        if r.get("rule_id") in PLAIN and r["status"] in ("pending", "rejected", "accepted")
    }
    made = 0
    run_id = uuid.uuid4().hex[:6]
    for f in findings:
        src = paper.text[f["file"]]
        key = (f["rule"], src[f["start"] : f["end"]].strip(), f["file"])
        if key in seen:
            continue
        seen.add(key)
        rec = rl._suggestion(
            p, "flag", _rule(f["rule"]), f["file"], src, f["start"], f["end"], None, f["why"], "", run_id
        )
        rec.update({"source": SOURCE, "confidence": f["confidence"], "instruction": f"Consistency: {f['why']}"})
        props[rec["id"]] = rec
        made += 1
    if made or resolved:
        p.save_proposals(props)
    return {"flags": made, "resolved": resolved}


def _locate_anywhere(paper: Paper, quote: str) -> tuple[str, int, int] | None:
    hits = []
    for rel in dict.fromkeys(f for f, _, _ in paper.segs):
        spot = rl._locate(paper.text[rel], 0, len(paper.text[rel]), quote)
        if spot:
            hits.append((rel, *spot))
    return hits[0] if len(hits) == 1 else None


def run_model(p: Project, complete: Any, model: str) -> dict[str, Any]:
    """Numbers and claims, with the whole source. Flags into Review."""
    from .sweep import _sources

    cfg = ctxconfig.load(p)["consistency"]
    stats = rl.load_stats(p)
    want = [k for k in ("consistency:numbers", "consistency:claims") if not rl.muted(p, k, stats)]
    summary: dict[str, Any] = {"time": time.time(), "flags": 0, "dropped": [], "error": None}
    if not want or complete is None:
        summary["error"] = "no model" if complete is None else "both checks are muted"
        return summary
    src, left = _sources(p, [], int(cfg["max_chars"]))
    msgs = [
        {"role": "system", "content": SYSTEM.format(n=int(cfg["max_flags"]))},
        {"role": "user", "content": "The paper:\n" + src},
    ]
    if left:
        summary["dropped"].append("left out for length: " + ", ".join(left))
    try:
        reply = call(complete, msgs, 6000)
    except Exception as exc:  # noqa: BLE001 - reported on the Review page
        summary["error"] = f"model call failed: {exc}"
        return summary
    paper = Paper(p)
    props = p.proposals()
    seen = {
        (r.get("rule_id"), (r.get("span") or "").strip())
        for r in props.values()
        if r.get("rule_id") and r["status"] in ("pending", "rejected")
    }
    run_id = uuid.uuid4().hex[:6]
    made: list[dict[str, Any]] = []
    from .sweep import room

    space = room(p)
    for kind, quote, other, why in _FLAG.findall(reply)[: int(cfg["max_flags"])]:
        rid = f"consistency:{kind}"
        if rid not in want or len(made) >= space:
            continue
        spot = _locate_anywhere(paper, quote)
        if spot is None:
            summary["dropped"].append(f"not found once: {quote[:60]!r}")
            continue
        rel, i, j = spot
        text = paper.text[rel]
        if (rid, text[i:j].strip()) in seen:
            continue
        why = why.strip() or ("disagrees with another place" if kind == "numbers" else "not backed by the results")
        if other and other.strip():
            o = _locate_anywhere(paper, other)
            where = f" ({o[0]}:{paper.text[o[0]].count(chr(10), 0, o[1]) + 1})" if o else ""
            why += f"; compare «{' '.join(other.split())[:120]}»{where}"
        rec = rl._suggestion(p, "flag", _rule(rid), rel, text, i, j, None, why, model, run_id)
        rec.update({"source": SOURCE, "confidence": "medium", "instruction": f"Consistency: {CHECKS[rid]}"})
        made.append(rec)
        summary["flags"] += 1
    p.merge_proposals(made)
    return summary
