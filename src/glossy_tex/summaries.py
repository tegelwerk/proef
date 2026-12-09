"""What the paper says, not only how it is built: a summary of the paper and one
per section, and, for each request, the section a passage sits in.

Summaries are written by a short model call per section (the router's
``summary_alias``, else ``fast``, else the default) and kept in
``.glossy-tex/summaries.json``, keyed by a hash of the section's text. Only
sections whose text changed are summarized again; the paper summary is
rebuilt from the section summaries. Refreshing runs in the background (after a
compile, an accepted edit, or a request that found something out of date), so
a request never waits for it: until a new summary is ready, the old one is
used and marked as written for an earlier version.

For every request the focus block names the section the passage is in and
gives that section's text with the passage marked (or the paragraphs around
it when the section is long), for understanding only: edits still come from
the numbered source window.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from typing import Any

from .projects import META, Project
from .regions import Heading, Paper, paragraphs

SECTION_CHARS = 60000  # most of a section sent to be summarized
SECTION_WORDS = 90
PAPER_WORDS = 220

SECTION_PROMPT = """You summarize one section of a scientific paper for a writing assistant that
will edit the paper. In at most {words} words of plain text, say what the section
establishes: its claims, the evidence or method behind them, key numbers, and what it hands on to
the rest of the paper. No preamble, no LaTeX, no bullet points."""

PAPER_PROMPT = """You summarize a scientific paper for a writing assistant that will edit it.
From the title, abstract and section summaries, write at most {words} words of plain text:
the question, the approach, the main results, and the line of argument from section to section.
No preamble, no LaTeX."""
SECTION_SYSTEM = SECTION_PROMPT.format(words=SECTION_WORDS)
PAPER_SYSTEM = PAPER_PROMPT.format(words=PAPER_WORDS)


def _words(p: Project) -> tuple[int, int]:
    from . import ctxconfig

    c = ctxconfig.load(p)["summaries"]
    return int(c["section_words"]), int(c["paper_words"])


@dataclass
class Unit:
    heading: Heading
    label: str
    text: str
    key: str


def _key(text: str, words: int = SECTION_WORDS) -> str:
    """Changes with the text and with the summary length asked for."""
    return hashlib.sha1(f"{words}|{' '.join(text.split())}".encode()).hexdigest()[:16]


def units(paper: Paper, words: int = SECTION_WORDS) -> list[Unit]:
    """The sections to summarize: those at the top level the paper uses."""
    if not paper.headings:
        return []
    top = min(h.depth for h in paper.headings)
    out = []
    for h in paper.headings:
        if h.depth != top:
            continue
        text = "\n\n".join(paper.text[f][a:b] for f, a, b in paper.slices(h))
        label = f"{h.number} {h.title}".strip() if h.number else h.title
        out.append(Unit(h, label, text, _key(text, words)))
    return out


# ---- the store ----------------------------------------------------------------------


def _file(p: Project):
    return p.root / META / "summaries.json"


def load(p: Project) -> dict[str, Any]:
    f = _file(p)
    try:
        return json.loads(f.read_text()) if f.exists() else {}
    except ValueError:
        return {}


def _save(p: Project, data: dict[str, Any]) -> None:
    f = _file(p)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(f)


def state(p: Project) -> dict[str, Any]:
    """Each section's summary as it stands, whether it is current, and the paper's."""
    data = load(p)
    by_key = data.get("by_key", {})
    by_label = data.get("by_label", {})
    rows = []
    for u in units(Paper(p), _words(p)[0]):
        if u.key in by_key:
            rows.append({"label": u.label, "summary": by_key[u.key], "status": "current"})
        elif u.label in by_label:
            rows.append({"label": u.label, "summary": by_label[u.label], "status": "stale"})
        else:
            rows.append({"label": u.label, "summary": "", "status": "missing"})
    paper = data.get("paper", {})
    current = (
        paper.get("from") == [r["summary"] for r in rows]
        and paper.get("words", PAPER_WORDS) == _words(p)[1]
        and all(r["status"] == "current" for r in rows)
    )
    return {
        "paper": paper.get("summary", ""),
        "paper_status": "current"
        if current and paper.get("summary")
        else ("stale" if paper.get("summary") else "missing"),
        "sections": rows,
        "running": _running.get(str(p.root), False),
        "error": _errors.get(str(p.root)),
        "updated": data.get("updated"),
    }


# ---- writing them -------------------------------------------------------------------

_locks: dict[str, threading.Lock] = {}
_running: dict[str, bool] = {}
_errors: dict[str, str | None] = {}


def _call(complete: Any, system: str, user: str) -> str:
    from .regions import call

    return call(complete, [{"role": "system", "content": system}, {"role": "user", "content": user}], 600).strip()


def refresh(p: Project, complete: Any) -> dict[str, Any]:
    """Summarize the sections whose text changed, then the paper. Returns the state."""
    lock = _locks.setdefault(str(p.root), threading.Lock())
    if not lock.acquire(blocking=False):
        return state(p)  # already running
    _running[str(p.root)] = True
    _errors[str(p.root)] = None
    try:
        paper = Paper(p)
        data = load(p)
        by_key: dict[str, str] = data.get("by_key", {})
        by_label: dict[str, str] = data.get("by_label", {})
        sw, pw = _words(p)
        us = units(paper, sw)
        changed = False
        for u in us:
            if u.key in by_key:
                continue
            body = u.text[:SECTION_CHARS]
            by_key[u.key] = _call(complete, SECTION_PROMPT.format(words=sw), f"Section {u.label}:\n\n{body}")
            by_label[u.label] = by_key[u.key]
            changed = True
            # keep what is done so far: a long paper is summarized section by section
            _save(p, {**data, "by_key": by_key, "by_label": by_label, "updated": time.time()})
        sections = [by_key[u.key] for u in us]
        old = data.get("paper", {})
        if changed or old.get("from") != sections or old.get("words") != pw or not old.get("summary"):
            ab = paper.abstract()
            abstract = paper.text[ab.file][ab.start : ab.end] if ab else ""
            from .context import _plain

            title = _plain(_title(paper), 200)
            rows = "\n".join(f"- {u.label}: {s}" for u, s in zip(us, sections, strict=True))
            ask = f"Title: {title}\n\nAbstract: {_plain(abstract, 3000)}\n\nSections:\n{rows}"
            summary = _call(complete, PAPER_PROMPT.format(words=pw), ask) if us else ""
            data["paper"] = {"summary": summary, "from": sections, "words": pw}
        # forget summaries of text that no longer exists
        live = {u.key for u in us}
        data["by_key"] = {k: v for k, v in by_key.items() if k in live}
        data["by_label"] = {u.label: by_key[u.key] for u in us}
        data["updated"] = time.time()
        _save(p, data)
    except Exception as exc:  # noqa: BLE001 - summaries are help, not a requirement
        _errors[str(p.root)] = f"summaries: {exc}"
    finally:
        _running[str(p.root)] = False
        lock.release()
    return state(p)


def _title(paper: Paper) -> str:
    import re

    for rel, a, b in paper.segs:
        m = re.search(r"\\title\s*(?:\[[^\]]*\])?\s*\{", paper.masked[rel][a:b])
        if m:
            from .context import _group

            return _group(paper.text[rel], a + m.end() - 1)[0]
    return ""


def refresh_later(p: Project, complete: Any) -> bool:
    """Start a background refresh unless one is running; True if started."""
    if _running.get(str(p.root)) or complete is None:
        return False
    _running[str(p.root)] = True  # claimed now, so two triggers start one thread
    threading.Thread(target=_bg, args=(p, complete), daemon=True).start()
    return True


def _bg(p: Project, complete: Any) -> None:
    _running[str(p.root)] = False  # refresh() takes the lock and sets it again
    refresh(p, complete)


def enabled(p: Project) -> bool:
    from . import ctxconfig

    return bool(ctxconfig.load(p)["summaries"]["enabled"])


def needs_refresh(p: Project) -> bool:
    if not enabled(p):
        return False
    s = state(p)
    return s["paper_status"] != "current" or any(r["status"] != "current" for r in s["sections"])


# ---- into the prompt ----------------------------------------------------------------


def render(p: Project) -> str:
    """The summaries as they stand, for the cached part of the prompt."""
    s = state(p)
    if not s["paper"] and not any(r["summary"] for r in s["sections"]):
        return ""
    out = ["# Summaries (written by a model from the sources)"]
    if s["paper"]:
        out.append("The paper: " + s["paper"])
    for r in s["sections"]:
        if r["summary"]:
            old = " (written for an earlier version of this section)" if r["status"] == "stale" else ""
            out.append(f"Section {r['label']}{old}: {r['summary']}")
    return "\n\n".join(out)


def focus(p: Project, rel: str, start: int, end: int) -> str:
    """Where a passage sits: its section, and the text around it with the passage marked."""
    from . import ctxconfig

    cfg = ctxconfig.load(p)["focus"]
    if not cfg["enabled"]:
        return ""
    limit = int(cfg["around_chars"])
    paper = Paper(p)
    if rel not in paper.text:
        return ""
    src = paper.text[rel]
    home: Heading | None = None
    lo, hi = 0, len(src)
    for h in paper.headings:  # the innermost section holding the passage
        for f, a, b in paper.slices(h):
            if f == rel and a <= start and end <= b and (home is None or h.depth >= home.depth):
                home, lo, hi = h, a, b
    if home is None:
        label = f"{rel} (outside any section)"
    else:
        label = f"section {home.number} {home.title}".replace("  ", " ") if home.number else f"section “{home.title}”"
    if hi - lo > limit:
        paras = paragraphs(src, lo, hi)
        k = next((i for i, (a, b) in enumerate(paras) if a <= start < b or start < a), len(paras) - 1)
        a_i, b_i = k, k
        while True:
            grew = False
            if a_i > 0 and paras[b_i][1] - paras[a_i - 1][0] <= limit:
                a_i -= 1
                grew = True
            if b_i < len(paras) - 1 and paras[b_i + 1][1] - paras[a_i][0] <= limit:
                b_i += 1
                grew = True
            if not grew:
                break
        if paras:
            lo, hi = min(paras[a_i][0], start), max(paras[b_i][1], end)
        else:
            lo, hi = max(lo, start - limit // 2), min(hi, end + limit // 2)
        scope = "the paragraphs around the passage"
    else:
        scope = "the whole section"
    around = src[lo:start] + "⟦PASSAGE⟧" + src[start:end] + "⟦/PASSAGE⟧" + src[end:hi]
    return (
        f"# Where this is\nThe passage is in {label} ({rel}). Below is {scope}, the passage between "
        "⟦PASSAGE⟧ marks. It is here so the change fits what comes before and after; make edits only "
        "from the numbered source window.\n\n" + around
    )
