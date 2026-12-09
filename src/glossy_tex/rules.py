# ruff: noqa: E501  (prompt text and record literals read better unbroken)
"""House-style rules run over the paper, section by section.

The rules are the bullet lines of glossy-style.md (yours, and those learned from
edits), plus two plain checks that need no model: long sentences and word echoes.
A section is checked again only when its text or the rules changed, the same way
summaries are kept. The model answers with fixes (literal replacements, which
must occur once in the section) or flags (a place to look at, no edit), and
sees the suggestions of each rule that were dismissed before, as examples of
what not to suggest.

Each rule keeps a count of kept and dismissed suggestions. A rule mutes itself
once it has been dismissed often enough and kept rarely (glossy-context.yaml
rules.mute_after, rules.mute_below); the House style page shows the counts and
can mute or unmute any rule by hand. Noise kills this feature, so the model is
told to leave anything it is unsure of.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any

from . import ctxconfig
from .context import DEFAULT_STYLE, STYLE_FILE
from .projects import META, Project, version_of
from .regions import Paper, anchored_edit, call

SOURCE = "house style"
CHECKS = {
    "check:sentence-length": "Keep sentences short",
    "check:echo": "Avoid repeating a word within a sentence or in the next one",
}
STOP = set(
    [
        "about",
        "above",
        "after",
        "again",
        "against",
        "among",
        "because",
        "before",
        "being",
        "below",
        "between",
        "could",
        "during",
        "every",
        "first",
        "further",
        "having",
        "however",
        "their",
        "there",
        "these",
        "those",
        "through",
        "under",
        "until",
        "which",
        "while",
        "would",
        "should",
        "other",
        "another",
        "within",
        "without",
        "where",
        "whether",
    ]
)

SYSTEM = """You check one section of a scientific paper against the author's house style.
Rules, numbered:
{rules}

For each clear breach give either a fix, when a local rewrite settles it, or a flag, when it needs
the author (a paragraph that should open differently, an argument to restructure). Leave anything
you are unsure of: a wrong suggestion costs the author more than a missed one.

Answer with these tags and nothing else (no JSON, no code fences, LaTeX as is, no escaping):

<fix><rule>3</rule><old>text copied exactly from the section, short, occurring once in it</old><new>the replacement</new><why>a few words</why></fix>
<flag><rule>2</rule><quote>text copied exactly from the section where the problem is</quote><why>a few words</why></flag>

At most {n} items. Keep LaTeX commands, citations, labels and math intact. If nothing breaks a
rule, answer <none/>."""

_FIX = re.compile(
    r"<fix>\s*<rule>\s*(\d+)\s*</rule>\s*<old>(.*?)</old>\s*<new>(.*?)</new>\s*(?:<why>(.*?)</why>)?\s*</fix>", re.S
)
_FLAG = re.compile(r"<flag>\s*<rule>\s*(\d+)\s*</rule>\s*<quote>(.*?)</quote>\s*(?:<why>(.*?)</why>)?\s*</flag>", re.S)

_running: dict[str, bool] = {}
_locks: dict[str, threading.Lock] = {}


@dataclass
class Rule:
    id: str
    text: str
    kind: str  # "style" (from glossy-style.md), "check" (plain, no model) or "consistency"


@dataclass
class Part:
    label: str
    file: str
    start: int
    end: int


# ---- rules and their counts ------------------------------------------------------------


def _rid(text: str) -> str:
    return "r:" + hashlib.sha1(" ".join(text.lower().split()).encode()).hexdigest()[:10]


def style_rules(p: Project) -> list[Rule]:
    f = p.root / STYLE_FILE
    text = f.read_text(errors="replace") if f.exists() else DEFAULT_STYLE
    out = []
    for ln in text.splitlines():
        m = re.match(r"\s*[-*]\s+(.+)", ln)
        if m and len(m.group(1).split()) >= 2:
            out.append(Rule(_rid(m.group(1)), m.group(1).strip(), "style"))
    return out


def _stats_file(p: Project):
    return p.root / META / "rule_stats.json"


def load_stats(p: Project) -> dict[str, Any]:
    f = _stats_file(p)
    try:
        return json.loads(f.read_text()) if f.exists() else {}
    except ValueError:
        return {}


def _save_stats(p: Project, s: dict[str, Any]) -> None:
    f = _stats_file(p)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(s, indent=1))


def muted(p: Project, rid: str, stats: dict[str, Any] | None = None) -> bool:
    """A hand setting wins; otherwise muted once dismissed often and kept rarely."""
    row = (stats if stats is not None else load_stats(p)).get(rid, {})
    if row.get("muted") is not None:
        return bool(row["muted"])
    cfg = ctxconfig.load(p)["rules"]
    kept, dropped = row.get("accepted", 0), row.get("dismissed", 0)
    total = kept + dropped
    return dropped >= int(cfg["mute_after"]) and kept / total < float(cfg["mute_below_percent"]) / 100


def record(p: Project, recs: list[dict[str, Any]], outcome: str) -> None:
    """Count a decision against its rule, and keep dismissed ones as examples."""
    recs = [r for r in recs if r.get("rule_id")]
    if not recs:
        return
    s = load_stats(p)
    for r in recs:
        row = s.setdefault(
            r["rule_id"], {"text": r.get("rule_text", ""), "accepted": 0, "dismissed": 0, "muted": None, "examples": []}
        )
        row[outcome] = row.get(outcome, 0) + 1
        if outcome == "dismissed":
            old = (r.get("span") or "")[:160]
            new = ((r.get("edits") or [{}])[0].get("new") or "")[:160]
            row["examples"] = (row.get("examples", []) + [{"old": old, "new": new}])[-6:]
    _save_stats(p, s)


def set_muted(p: Project, rid: str, value: bool | None) -> None:
    s = load_stats(p)
    row = s.setdefault(rid, {"text": "", "accepted": 0, "dismissed": 0, "muted": None, "examples": []})
    row["muted"] = value
    _save_stats(p, s)


def overview(p: Project) -> list[dict[str, Any]]:
    """Every rule with its counts and whether it is muted (by hand or by its record)."""
    from . import consistency

    s = load_stats(p)
    rows = []
    checks = [Rule(k, v, "check") for k, v in CHECKS.items()]
    checks += [Rule(k, v, "consistency") for k, v in consistency.CHECKS.items()]
    for r in checks + style_rules(p):
        st = s.get(r.id, {})
        rows.append(
            {
                "id": r.id,
                "text": r.text,
                "kind": r.kind,
                "accepted": st.get("accepted", 0),
                "dismissed": st.get("dismissed", 0),
                "muted": muted(p, r.id, s),
                "muted_by_hand": st.get("muted"),
            }
        )
    return rows


# ---- what to check ----------------------------------------------------------------------


def parts(paper: Paper) -> list[Part]:
    """The abstract and each top-level section, one piece per file."""
    out = []
    if ab := paper.abstract():
        out.append(Part("the abstract", ab.file, ab.start, ab.end))
    if paper.headings:
        top = min(h.depth for h in paper.headings)
        for h in paper.headings:
            if h.depth == top:
                label = f"section {h.number} {h.title}".replace("  ", " ") if h.number else f"section “{h.title}”"
                out += [Part(label, f, a, b) for f, a, b in paper.slices(h)]
    return out


def _done_file(p: Project):
    return p.root / META / "rulecheck.json"


def _key(text: str, rules: list[Rule], cfg: dict[str, Any]) -> str:
    sig = "|".join(r.id for r in rules) + f"|{cfg['sentence_words']}|{cfg['echoes']}"
    return hashlib.sha1((sig + "|" + " ".join(text.split())).encode()).hexdigest()[:16]


def pending_parts(p: Project) -> list[Part]:
    """Pieces whose text (or the rules) changed since they were last checked."""
    paper = Paper(p)
    rules = active(p)
    cfg = ctxconfig.load(p)["rules"]
    done = json.loads(_done_file(p).read_text()) if _done_file(p).exists() else {}
    return [
        x
        for x in parts(paper)
        if done.get(f"{x.file}:{x.label}") != _key(paper.text[x.file][x.start : x.end], rules, cfg)
    ]


def mark_checked(p: Project, files: list[str]) -> None:
    """The sections of these files count as checked as they are now. Called when the
    author accepts a suggestion: the change came from the checks themselves, and
    checking it again would only feed the loop. The author's own edits still
    trigger a new check."""
    paper = Paper(p)
    rules = active(p)
    cfg = ctxconfig.load(p)["rules"]
    f = _done_file(p)
    done = json.loads(f.read_text()) if f.exists() else {}
    for x in parts(paper):
        if x.file in files:
            done[f"{x.file}:{x.label}"] = _key(paper.text[x.file][x.start : x.end], rules, cfg)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(done, indent=1))


def active(p: Project) -> list[Rule]:
    s = load_stats(p)
    cfg = ctxconfig.load(p)["rules"]
    rules = [r for r in style_rules(p) if not muted(p, r.id, s)]
    if cfg["sentence_words"] and not muted(p, "check:sentence-length", s):
        rules.append(Rule("check:sentence-length", CHECKS["check:sentence-length"], "check"))
    if cfg["echoes"] and not muted(p, "check:echo", s):
        rules.append(Rule("check:echo", CHECKS["check:echo"], "check"))
    return rules


# ---- plain checks ------------------------------------------------------------------------

_ENV = re.compile(
    r"\\begin\{(figure|table|equation|align|gather|multline|eqnarray|verbatim|lstlisting|tabular)\*?\}.*?\\end\{\1\*?\}",
    re.S,
)


def sentences(src: str, a: int, b: int) -> list[tuple[int, int]]:
    """Sentences of plain running text in src[a:b] (comments, floats and math left out)."""
    from .regions import _mask

    t = _mask(src[a:b])
    t = _ENV.sub(lambda m: " " * len(m.group(0)), t)
    t = re.sub(r"\$[^$]*\$", lambda m: "x" * len(m.group(0)), t)
    out = []
    for m in re.finditer(r"\S[^.!?]*?(?:[.!?](?=\s|$)|\n\s*\n|$)", t, re.S):
        s, e = m.start(), m.end()
        while e > s and t[e - 1].isspace():
            e -= 1
        if e > s:
            out.append((a + s, a + e))
    return out


_KEYARG = re.compile(
    r"\\(?:label|ref|eqref|cref|Cref|autoref|pageref|cite[a-zA-Z]*|input|include|includegraphics|url|href)\*?(?:\[[^\]]*\])?\{[^}]*\}"
)


def _words(text: str) -> list[str]:
    text = _KEYARG.sub(" ", text)  # keys and paths are not prose
    text = re.sub(r"\\[A-Za-z@]+\*?", " ", text)
    text = re.sub(r"[{}\[\]~]", " ", text)
    return re.findall(r"[A-Za-z][A-Za-z'-]*", text)


TERM_COUNT = 4  # a word the paper uses this often is its vocabulary, not an echo


def vocabulary(paper: Paper) -> set[str]:
    """Words the paper uses often: its technical terms, which may and should repeat."""
    from collections import Counter

    n: Counter[str] = Counter()
    for rel in dict.fromkeys(f for f, _, _ in paper.segs):
        n.update(w.lower().rstrip("s") for w in _words(paper.masked[rel]) if len(w) >= 6)
    return {w for w, k in n.items() if k >= TERM_COUNT}


def plain_checks(
    src: str, part: Part, cfg: dict[str, Any], rules: list[Rule], terms: set[str] | None = None
) -> list[dict[str, Any]]:
    ids = {r.id for r in rules}
    terms = terms or set()
    flags: list[dict[str, Any]] = []
    sents = sentences(src, part.start, part.end)
    limit = int(cfg["sentence_words"])
    stems = []
    for s, e in sents:
        words = _words(src[s:e])
        stems.append({w.lower().rstrip("s") for w in words if len(w) >= 6 and w.lower() not in STOP} - terms)
        if "check:sentence-length" in ids and limit and len(words) > limit:
            flags.append(
                {
                    "rule": "check:sentence-length",
                    "start": s,
                    "end": e,
                    "why": f"{len(words)} words (more than {limit})",
                }
            )
    if "check:echo" in ids:
        for k, (s, e) in enumerate(sents):
            words = [w.lower().rstrip("s") for w in _words(src[s:e]) if len(w) >= 6 and w.lower() not in STOP]
            words = [w for w in words if w not in terms]
            twice = sorted({w for w in words if words.count(w) > 1})
            again = sorted(stems[k] & stems[k - 1]) if k else []
            if twice or again:
                said = ", ".join(f"“{w}”" for w in (twice or again)[:3])
                where = "twice in this sentence" if twice else "again from the sentence before"
                flags.append({"rule": "check:echo", "start": s, "end": e, "why": f"{said} {where}"})
    return flags


# ---- the sweep -------------------------------------------------------------------------


def _messages(rules: list[Rule], part: Part, text: str, stats: dict[str, Any], n: int) -> list[dict[str, Any]]:
    numbered = "\n".join(f"{k}. {r.text}" for k, r in enumerate(rules, 1))
    examples = []
    for k, r in enumerate(rules, 1):
        for ex in stats.get(r.id, {}).get("examples", [])[-3:]:
            examples.append(f"- rule {k}: «{ex['old'][:100]}» → «{ex['new'][:100]}»")
    user = f"Section: {part.label} ({part.file})\n\n{text}"
    if examples:
        user += "\n\nThe author dismissed these earlier suggestions; do not suggest anything like them:\n" + "\n".join(
            examples
        )
    return [{"role": "system", "content": SYSTEM.format(rules=numbered, n=n)}, {"role": "user", "content": user}]


def _suggestion(
    p: Project,
    kind: str,
    rule: Rule,
    rel: str,
    src: str,
    i: int,
    j: int,
    new: str | None,
    why: str,
    model: str,
    run_id: str,
) -> dict[str, Any]:
    edits = [anchored_edit(src, i, j, new)] if new is not None else []
    new_src = src[:i] + new + src[j:] if new is not None else src
    part = {
        "file": rel,
        "line_start": src.count("\n", 0, i) + 1,
        "line_end": src.count("\n", 0, j) + 1,
        "span": src[i:j][:2000],
        "method": "rule",
        "edits": edits,
        "at": [i, j, new] if new is not None else None,
        "note": why,
        "diff": "".join(difflib.unified_diff(src.splitlines(True), new_src.splitlines(True), f"a/{rel}", f"b/{rel}"))
        if edits
        else "",
        "base_version": version_of(src),
        "error": None,
        "usage": None,
    }
    title = rule.text if len(rule.text) < 90 else rule.text[:87] + "…"
    return {
        "id": uuid.uuid4().hex[:12],
        "created": time.time(),
        "annotations": [],
        "instruction": f"{'House style' if rule.kind == 'style' else 'Check'}: {title}",
        "utterance": "",
        "clauses": [],
        "model": model if rule.kind == "style" else "",
        "kind": kind,  # "rule" (with a fix) or "flag" (look at it)
        "source": SOURCE,
        "confidence": "high" if rule.kind == "check" else "medium",
        "rule_id": rule.id,
        "rule_text": rule.text,
        # fixes of one rule from one run can be taken together; flags are looked at one by one
        "group": f"rule-{run_id}-{rule.id}" if new is not None else None,
        "group_label": title,
        "status": "pending",
        "warnings": [],
        "error": None,
        **{x: part[x] for x in ("file", "line_start", "line_end", "span", "method", "edits", "note", "diff")},
        "parts": [part],
    }


def _locate(src: str, a: int, b: int, quote: str) -> tuple[int, int] | None:
    """Where a quote from the model sits in src[a:b]: exact, else with whitespace relaxed."""
    quote = quote.strip()
    if not quote:
        return None
    i = src.find(quote, a, b)
    if i != -1 and src.find(quote, i + 1, b) == -1:
        return i, i + len(quote)
    pat = r"\s+".join(re.escape(w) for w in quote.split())
    hits = list(re.finditer(pat, src[a:b]))
    if len(hits) == 1:
        return a + hits[0].start(), a + hits[0].end()
    return None


def check(p: Project, complete: Any = None, model: str = "", only_changed: bool = True) -> dict[str, Any]:
    """Run the rules over the pieces that changed. Adds suggestions; returns a summary."""
    lock = _locks.setdefault(str(p.root), threading.Lock())
    if not lock.acquire(blocking=False):
        return {"error": "a house-style check is already running"}
    _running[str(p.root)] = True
    try:
        return _check(p, complete, model, only_changed)
    finally:
        _running[str(p.root)] = False
        lock.release()


def _check(p: Project, complete: Any, model: str, only_changed: bool) -> dict[str, Any]:
    cfg = ctxconfig.load(p)["rules"]
    rules = active(p)
    style = [r for r in rules if r.kind == "style"]
    paper = Paper(p)
    todo = pending_parts(p) if only_changed else parts(paper)
    stats = load_stats(p)
    from .sweep import room

    space = room(p)
    props = p.proposals()
    # never suggest again what is pending, or what was dismissed, for the same rule and text
    seen = {
        (r.get("rule_id"), (r.get("span") or "").strip())
        for r in props.values()
        if r.get("rule_id") and r["status"] in ("pending", "rejected")
    }
    summary: dict[str, Any] = {
        "time": time.time(),
        "checked": [x.label for x in todo],
        "fixes": 0,
        "flags": 0,
        "dropped": [],
        "error": None,
    }
    run_id = uuid.uuid4().hex[:6]
    made: list[dict[str, Any]] = []
    done = json.loads(_done_file(p).read_text()) if _done_file(p).exists() else {}

    if space == 0:
        summary["paused"] = "the suggestion queue is full; sections stay due until it is worked down"
        summary["checked"] = []
        return summary

    def add(rec: dict[str, Any]) -> None:
        key = (rec["rule_id"], (rec["span"] or "").strip())
        if key in seen or len(made) >= space:
            return
        seen.add(key)
        made.append(rec)
        summary["fixes" if rec["kind"] == "rule" else "flags"] += 1

    terms = vocabulary(paper)
    checked = []
    for part in todo:
        if len(made) >= space:
            summary["paused"] = "the suggestion queue filled up; the rest stays due"
            break
        checked.append(part.label)
        src = paper.text[part.file]
        by_id = {r.id: r for r in rules}
        for f in plain_checks(src, part, cfg, rules, terms):
            add(
                _suggestion(
                    p, "flag", by_id[f["rule"]], part.file, src, f["start"], f["end"], None, f["why"], "", run_id
                )
            )
        if style and complete is not None:
            text = src[part.start : part.end]
            try:
                reply = call(complete, _messages(style, part, text, stats, int(cfg["max_per_section"])), 4000)
            except Exception as exc:  # noqa: BLE001 - reported on the Review page
                summary["error"] = f"{part.label}: model call failed: {exc}"
                continue
            n = 0
            for num, old, new, why in _FIX.findall(reply):
                k = int(num) - 1
                if not 0 <= k < len(style) or n >= int(cfg["max_per_section"]):
                    continue
                spot = _locate(src, part.start, part.end, old.strip("\n"))
                if spot is None or old.strip() == new.strip():
                    summary["dropped"].append(f"{part.label}: fix not found once: {old[:50]!r}")
                    continue
                add(
                    _suggestion(
                        p,
                        "rule",
                        style[k],
                        part.file,
                        src,
                        spot[0],
                        spot[1],
                        new.strip("\n"),
                        why.strip(),
                        model,
                        run_id,
                    )
                )
                n += 1
            for num, quote, why in _FLAG.findall(reply):
                k = int(num) - 1
                if not 0 <= k < len(style) or n >= int(cfg["max_per_section"]):
                    continue
                spot = _locate(src, part.start, part.end, quote)
                if spot is None:
                    summary["dropped"].append(f"{part.label}: flag not found once: {quote[:50]!r}")
                    continue
                add(
                    _suggestion(p, "flag", style[k], part.file, src, spot[0], spot[1], None, why.strip(), model, run_id)
                )
                n += 1
        done[f"{part.file}:{part.label}"] = _key(src[part.start : part.end], rules, cfg)
    summary["checked"] = checked
    p.merge_proposals(made)
    _done_file(p).write_text(json.dumps(done, indent=1))
    state = {"last": summary}
    (p.root / META / "rulecheck-last.json").write_text(json.dumps(state, indent=1))
    return summary


def last(p: Project) -> dict[str, Any] | None:
    f = p.root / META / "rulecheck-last.json"
    try:
        return json.loads(f.read_text()).get("last") if f.exists() else None
    except ValueError:
        return None


def check_later(p: Project, complete: Any, model: str, only_changed: bool = True) -> bool:
    key = str(p.root)
    if _running.get(key):
        return False
    _running[key] = True

    def go() -> None:
        _running[key] = False  # check() takes the lock and sets it again
        check(p, complete, model, only_changed)

    threading.Thread(target=go, daemon=True).start()
    return True


def running(p: Project) -> bool:
    return _running.get(str(p.root), False)
