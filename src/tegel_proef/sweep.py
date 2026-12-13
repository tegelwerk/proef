# ruff: noqa: E501  (prompt text and tag patterns read better unbroken)
"""Look over recent changes: follow-ups elsewhere in the paper, and house-style rules.

Everything that changed since the last look (accepted edits and the author's own
typing, as one diff against the commit the last look ended on), what the author
asked for when making those edits (and what they rejected), the house style and
the whole source go to the model in one request. It answers with

- follow-ups: other places the changes imply should change the same way (a term
  renamed in one place, a spelling, notation, a claim restated elsewhere); each
  becomes an ordinary proposal in Review, accepted or rejected on its own;
- rules: standing preferences the changes show; each becomes a proposal that
  adds one line under "## Learned from edits" in proef-style.md, so accepting
  it shapes every later edit.

It runs when asked (Review → Look over recent changes) and, if
proef-context.yaml says so, by itself every N accepted edits, in the background.
"""

from __future__ import annotations

import difflib
import json
import re
import threading
import time
import uuid
from typing import Any

from tegel_proef import latex as lx

from . import ctxconfig
from .context import DEFAULT_STYLE, STYLE_FILE
from .projects import META, Project, _git, version_of
from .regions import Paper

LEARNED = "## Learned from edits\n"
DIFF_CHARS = 60000
SKIP = (STYLE_FILE, ctxconfig.CONFIG_FILE)

SYSTEM = """You help a scientist keep a LaTeX paper consistent while they revise it.
You get the changes they made recently (a diff), what they asked for when making them, edits they
rejected, and the whole paper. Find two things.

1. Follow-ups: other places in the paper that should now change in the same way, so the paper
   stays consistent: a term, symbol or spelling changed in one place but not elsewhere, a number
   or claim updated in one place and stated differently elsewhere, a reference to something that
   was renamed or moved. Only what the changes imply; no general improvements, no places the
   changes already cover.
2. Rules: standing preferences the changes show (word choice, spelling, notation, how sentences
   are built), written as short instructions for future edits. Only what the evidence supports;
   skip anything the house style already says.

Answer with these tags and nothing else (no JSON, no code fences, LaTeX as is, no escaping):

<follow_up><file>path as given</file><old>text copied exactly from that file, just long enough to occur once</old><new>the replacement</new><why>which change this follows, in a few words</why></follow_up>
<rule><text>the instruction</text><why>the evidence, in a few words</why></rule>
<note>one sentence about what you found</note>

Give at most {follow_ups} follow-ups and {rules} rules; fewer is fine. If there is nothing, give
only the note."""

_FU = re.compile(
    r"<follow_up>\s*<file>(.*?)</file>\s*<old>(.*?)</old>\s*<new>(.*?)</new>\s*(?:<why>(.*?)</why>)?\s*</follow_up>",
    re.S,
)
_RULE = re.compile(r"<rule>\s*<text>(.*?)</text>\s*(?:<why>(.*?)</why>)?\s*</rule>", re.S)
_NOTE = re.compile(r"<note>(.*?)</note>", re.S)

_locks: dict[str, threading.Lock] = {}
_running: dict[str, bool] = {}


# ---- what changed --------------------------------------------------------------------


def _state_file(p: Project):
    return p.root / META / "sweep.json"


def load_state(p: Project) -> dict[str, Any]:
    f = _state_file(p)
    try:
        return json.loads(f.read_text()) if f.exists() else {}
    except ValueError:
        return {}


def _save_state(p: Project, s: dict[str, Any]) -> None:
    f = _state_file(p)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(s, indent=1))


def _head(p: Project) -> str | None:
    r = _git(p.root, "rev-parse", "HEAD")
    return r.stdout.strip() if r.returncode == 0 else None


def _base(p: Project) -> str | None:
    """The commit the last look ended on, else the project's first commit."""
    s = load_state(p)
    if s.get("since") and _git(p.root, "cat-file", "-e", s["since"]).returncode == 0:
        return str(s["since"])
    r = _git(p.root, "rev-list", "--max-parents=0", "HEAD")
    return r.stdout.split()[0] if r.returncode == 0 and r.stdout.strip() else None


def changes(p: Project) -> str:
    """The diff from the last look to the files as they are now (saved, committed or not)."""
    base = _base(p)
    if base is None:
        return ""
    excl = [f":(exclude){x}" for x in SKIP]
    r = _git(p.root, "diff", "--unified=2", base, "--", ".", *excl)
    return r.stdout if r.returncode == 0 else ""


def decided_since(p: Project, t: float) -> list[dict[str, Any]]:
    out = []
    for r in p.proposals().values():
        when = r.get("accepted") or r.get("decided") or 0
        if when > t and r.get("status") in ("accepted", "rejected"):
            out.append(r)
    return sorted(out, key=lambda r: r.get("accepted") or r.get("decided") or 0)


def status(p: Project) -> dict[str, Any]:
    s = load_state(p)
    t = float(s.get("time") or 0)
    diff = changes(p)
    accepted = [r for r in decided_since(p, t) if spoken(r)]
    return {
        "since": t or None,
        "accepted_since": len(accepted),
        "changed_lines": sum(1 for ln in diff.splitlines() if ln[:1] in "+-" and ln[:3] not in ("+++", "---")),
        "changed_files": sorted(set(re.findall(r"^\+\+\+ b/(.+)$", diff, re.M))),
        "running": _running.get(str(p.root), False),
        "last": s.get("last"),
        "config": ctxconfig.load(p)["sweep"],
        "learning": learning(p),
        "open_suggestions": open_suggestions(p),
        "max_open": int(ctxconfig.load(p)["suggestions"]["max_open"]),
    }


def spoken(r: dict[str, Any]) -> bool:
    """An accepted edit the author asked for (not a suggestion they took)."""
    return r.get("status") == "accepted" and not r.get("source")


def open_suggestions(p: Project) -> int:
    return sum(
        1
        for r in p.proposals().values()
        if r.get("source") and r.get("status") == "pending" and r.get("kind") != "compile-fix"
    )


def room(p: Project) -> int:
    """How many more suggestions the queue takes before background checks pause."""
    return max(0, int(ctxconfig.load(p)["suggestions"]["max_open"]) - open_suggestions(p))


def learned_rules(p: Project) -> list[str]:
    f = p.root / STYLE_FILE
    text = f.read_text(errors="replace") if f.exists() else ""
    if LEARNED not in text:
        return []
    tail = text.split(LEARNED, 1)[1].split("\n## ", 1)[0]
    return [m.group(1).strip() for m in re.finditer(r"^\s*[-*]\s+(.+)$", tail, re.M)]


def dismissed_rules(p: Project) -> list[str]:
    return [
        r["instruction"].split(":", 1)[1].strip()
        for r in p.proposals().values()
        if r.get("kind") == "style-rule" and r.get("status") == "rejected" and ":" in (r.get("instruction") or "")
    ]


def learning(p: Project) -> dict[str, Any]:
    """Whether rules are still being learned. Learning ends by itself: at max_learned
    rules, or after settle_after looks in a row whose rules were all left unkept;
    "learn again" starts it once more. sweep.rules: false freezes it."""
    cfg = ctxconfig.load(p)["sweep"]
    st = load_state(p).get("learning", {})
    n = len(learned_rules(p))
    quiet = int(st.get("quiet", 0))
    if not cfg["rules"]:
        state = "frozen"
    elif n >= int(cfg["max_learned"]):
        state = "full"
    elif quiet >= int(cfg["settle_after"]):
        state = "settled"
    else:
        state = "learning"
    return {
        "state": state,
        "learned": n,
        "max_learned": int(cfg["max_learned"]),
        "quiet": quiet,
        "settle_after": int(cfg["settle_after"]),
    }


def _close_round(p: Project, state: dict[str, Any]) -> None:
    """Before a look: were the rules the last look proposed kept? None kept is a quiet round."""
    lr = state.setdefault("learning", {})
    ids = lr.get("last_ids")
    if ids is None:
        return
    props = p.proposals()
    decided = [props[i] for i in ids if i in props and props[i]["status"] != "pending"]
    if not ids or (decided and not any(r["status"] == "accepted" for r in decided)):
        lr["quiet"] = int(lr.get("quiet", 0)) + 1
    elif any(r["status"] == "accepted" for r in decided):
        lr["quiet"] = 0
    lr["last_ids"] = None


def learn_again(p: Project) -> dict[str, Any]:
    state = load_state(p)
    state["learning"] = {"quiet": 0, "last_ids": None}
    _save_state(p, state)
    return learning(p)


def _similar(a: str, others: list[str]) -> bool:
    a = " ".join(a.lower().split()).rstrip(".")
    return any(difflib.SequenceMatcher(None, a, " ".join(o.lower().split()).rstrip(".")).ratio() >= 0.7 for o in others)


# ---- the request ---------------------------------------------------------------------


def _sources(p: Project, first: list[str], limit: int) -> tuple[str, list[str]]:
    """The paper's files in reading order (changed ones first if it must be cut)."""
    paper = Paper(p)
    files = list(dict.fromkeys(rel for rel, _, _ in paper.segs))
    bibs = [
        str(f.relative_to(p.root))
        for f in p.root.rglob("*.bib")
        if not any(x.startswith(".") for x in f.relative_to(p.root).parts)
    ]  # noqa: E501
    order = [f for f in first if f in files] + [f for f in files if f not in first] + sorted(bibs)
    out, used, left = [], 0, []
    for rel in order:
        text = paper.text.get(rel) or (p.root / rel).read_text(errors="replace")
        block = f"=== file: {rel} ===\n{text}\n"
        if used + len(block) > limit:
            left.append(rel)
            continue
        out.append(block)
        used += len(block)
    return "".join(out), left


def messages(
    p: Project, diff: str, decided: list[dict[str, Any]], paper: lx.PaperContext | None
) -> tuple[list[dict[str, Any]], list[str]]:  # noqa: E501
    cfg = ctxconfig.load(p)["sweep"]
    changed = sorted(set(re.findall(r"^\+\+\+ b/(.+)$", diff, re.M)))
    src, left = _sources(p, changed, int(cfg["max_chars"]))
    asked = []
    for r in decided:
        what = "accepted" if r["status"] == "accepted" else "REJECTED"
        asked.append(f"- {what}: “{(r.get('instruction') or '')[:200]}”")
    user = (
        "Recent changes (diff against the last look):\n"
        + (diff[:DIFF_CHARS] + ("\n[diff cut]" if len(diff) > DIFF_CHARS else ""))
        + "\n\nWhat the author asked for since then:\n"
        + ("\n".join(asked) or "(only their own typing)")
        + "\n\nThe whole paper:\n"
        + src
        + (f"\n[left out for length: {', '.join(left)}]" if left else "")
    )
    base = SYSTEM.format(follow_ups=int(cfg["max_follow_ups"]), rules=int(cfg["max_rules"]))
    # the map and summaries add little next to the whole source: send the house style alone
    ctx = lx.PaperContext(style=paper.style if paper else "", cache=paper.cache if paper else False)
    return [lx.system_message(ctx, base=base), {"role": "user", "content": user}], left


def _record(kind: str, instruction: str, model: str, sweep_id: str) -> dict[str, Any]:
    return {
        "id": uuid.uuid4().hex[:12],
        "created": time.time(),
        "annotations": [],
        "instruction": instruction,
        "utterance": "",
        "clauses": [],
        "model": model,
        "kind": kind,
        "source": "look-over",
        "confidence": "medium",
        "group": f"sweep-{sweep_id}-{kind}",
        "group_label": "follow-ups of recent changes" if kind == "follow-up" else "house-style rules",
        "sweep": sweep_id,
        "warnings": [],
        "error": None,
        "status": "pending",
    }


def _place(p: Project, rec: dict[str, Any], rel: str, src: str, edit: dict[str, str], why: str) -> dict[str, Any]:
    new, err = lx.apply_edits(src, [edit])
    i = src.find(edit["old"])
    part = {
        "file": rel,
        "line_start": src.count("\n", 0, i) + 1,
        "line_end": src.count("\n", 0, i + len(edit["old"])) + 1,
        "span": edit["old"][:2000],
        "method": "sweep",
        "edits": [edit],
        "note": why,
        "diff": "".join(
            difflib.unified_diff(src.splitlines(True), (new or src).splitlines(True), f"a/{rel}", f"b/{rel}")
        ),
        "base_version": version_of(src),
        "error": err,
        "usage": None,
    }
    rec.update({k: part[k] for k in ("file", "line_start", "line_end", "span", "method", "edits", "note", "diff")})
    rec["parts"] = [part]
    return rec


def _ensure_learned(p: Project) -> str:
    """proef-style.md with its "Learned from edits" heading, added (and committed) if missing."""
    f = p.root / STYLE_FILE
    text = f.read_text(errors="replace") if f.exists() else DEFAULT_STYLE
    if LEARNED not in text:
        text = text.rstrip("\n") + "\n\n" + LEARNED
        f.write_text(text)
        p.commit("House style: a section for rules learned from edits")
    return text


def run(
    p: Project,
    complete: Any,
    model: str,
    paper: lx.PaperContext | None = None,
    follow_ups: bool = True,
    rules: bool = True,
) -> dict[str, Any]:
    """One look over recent changes. Adds proposals to Review and returns a summary."""
    lock = _locks.setdefault(str(p.root), threading.Lock())
    if not lock.acquire(blocking=False):
        return {"error": "a look over recent changes is already running"}
    _running[str(p.root)] = True
    try:
        return _run(p, complete, model, paper, follow_ups, rules)
    finally:
        _running[str(p.root)] = False
        lock.release()


def _run(
    p: Project, complete: Any, model: str, paper: lx.PaperContext | None, follow_ups: bool, rules: bool
) -> dict[str, Any]:
    state = load_state(p)
    t0 = float(state.get("time") or 0)
    diff = changes(p)
    decided = decided_since(p, t0)
    summary: dict[str, Any] = {
        "time": time.time(),
        "made": 0,
        "follow_ups": 0,
        "rules": 0,
        "dropped": [],
        "note": "",
        "error": None,
    }  # noqa: E501
    if not diff.strip():
        summary["note"] = "nothing has changed since the last look"
        state["last"] = summary
        _save_state(p, state)
        return summary
    _close_round(p, state)
    learn = learning(p)
    if rules and learn["state"] != "learning":
        rules = False  # learning has ended (settled, full or frozen): follow-ups only
        summary["note_learning"] = learn["state"]
    space = room(p)
    if space == 0:
        summary["note"] = "paused: the suggestion queue is full; work through it first"
        state["last"] = summary
        _save_state(p, state)
        return summary
    if not follow_ups and not rules:
        summary["note"] = f"nothing to do: rule learning is {learn['state']}"
        state["last"] = summary
        _save_state(p, state)
        return summary
    msgs, left = messages(p, diff, decided, paper)
    have, gone = learned_rules(p), dismissed_rules(p)
    if rules and (have or gone):
        msgs[-1]["content"] += (
            "\n\nRules already learned (do not propose these or anything like them):\n"
            + "\n".join(f"- {x}" for x in have)
            + (
                "\n\nRules the author rejected (never propose these or anything like them):\n"
                + "\n".join(f"- {x}" for x in gone)
                if gone
                else ""
            )
            + "\n\nPropose a rule only if several of the changes show it."
        )
    # the author's own typing since the last commit gets a save point of its own, so the
    # next look starts after it and no other commit carries it under another name
    p.commit("Save point: changes looked over")
    if not follow_ups:
        msgs[-1]["content"] += "\n\nGive no follow-ups this time, only rules."
    if not rules:
        msgs[-1]["content"] += "\n\nGive no rules this time, only follow-ups."
    from .regions import call

    calls_before = len(getattr(complete, "calls", []))
    try:
        reply = call(complete, msgs, 12000)
    except Exception as exc:  # noqa: BLE001 - reported on the Review page
        summary["error"] = f"model call failed: {exc}"
        state["last"] = summary
        _save_state(p, state)
        return summary
    calls = getattr(complete, "calls", [])
    usage = calls[-1] if len(calls) > calls_before else None
    note = _NOTE.search(reply)
    summary["note"] = note.group(1).strip() if note else ""
    if left:
        summary["dropped"].append("left out for length: " + ", ".join(left))
    sweep_id = uuid.uuid4().hex[:8]
    made: list[dict[str, Any]] = []
    cfg = ctxconfig.load(p)["sweep"]

    if follow_ups:
        for rel, old, new, why in _FU.findall(reply)[: min(int(cfg["max_follow_ups"]), space)]:
            rel = rel.strip()
            old, new = lx._strip_one_newline(old), lx._strip_one_newline(new)
            f = p.root / rel
            if rel in SKIP or not f.is_file() or ".." in rel:
                summary["dropped"].append(f"{rel}: not a file of the paper")
                continue
            src = f.read_text(errors="replace")
            if old == new or src.count(old) != 1:
                n = src.count(old)
                summary["dropped"].append(
                    f"{rel}: {'no change' if old == new else ('not found' if n == 0 else f'found {n} times')}: {old[:60]!r}"
                )  # noqa: E501
                continue
            why = why.strip() or "follows a recent change"
            rec = _place(
                p, _record("follow-up", f"Follow-up: {why}", model, sweep_id), rel, src, {"old": old, "new": new}, why
            )  # noqa: E501
            made.append(rec)
            summary["follow_ups"] += 1

    if rules:
        cap = min(int(cfg["max_rules"]), int(cfg["max_learned"]) - len(learned_rules(p)))
        found = _RULE.findall(reply)[: max(0, cap)]
        known = learned_rules(p) + dismissed_rules(p) + [r.text for r in _style_bullets(p)]
        if found:
            style = _ensure_learned(p)
            for text, why in found:
                text = " ".join(text.split()).strip().rstrip(".") + "."
                if _similar(text, known):
                    summary["dropped"].append(f"rule like one already learned or rejected: {text[:60]!r}")
                    continue
                known.append(text)
                edit = {"old": LEARNED, "new": LEARNED + f"- {text}\n"}
                rec = _place(
                    p,
                    _record("style-rule", f"House style: {text}", model, sweep_id),
                    STYLE_FILE,
                    style,
                    edit,
                    why.strip() or "learned from recent edits",
                )  # noqa: E501
                made.append(rec)
                summary["rules"] += 1

    if made:
        made[0]["usage"] = usage
        made[0]["parts"][0]["usage"] = usage
    p.merge_proposals(made)
    if rules:  # this look's rules: kept or not decides whether learning goes on
        state.setdefault("learning", {})["last_ids"] = [r["id"] for r in made if r["kind"] == "style-rule"]
    summary["made"] = len(made)
    summary["usage"] = usage
    state.update({"since": _head(p), "time": time.time(), "last": summary})
    _save_state(p, state)
    return summary


def _style_bullets(p: Project) -> list[Any]:
    from .rules import style_rules

    return style_rules(p)


def run_later(p: Project, complete: Any, model: str, paper: lx.PaperContext | None, **kw: Any) -> bool:
    if _running.get(str(p.root)):
        return False
    _running[str(p.root)] = True
    threading.Thread(target=_bg, args=(p, complete, model, paper), kwargs=kw, daemon=True).start()
    return True


def _bg(p: Project, complete: Any, model: str, paper: lx.PaperContext | None, **kw: Any) -> None:
    _running[str(p.root)] = False  # run() takes the lock and sets it again
    run(p, complete, model, paper, **kw)


def due(p: Project) -> bool:
    """Whether the automatic look is due: on, and enough edits accepted since the last."""
    cfg = ctxconfig.load(p)["sweep"]
    if not cfg["auto"] or _running.get(str(p.root)):
        return False
    t = float(load_state(p).get("time") or 0)
    n = sum(1 for r in decided_since(p, t) if spoken(r))
    return n >= int(cfg["every"]) and room(p) > 0
