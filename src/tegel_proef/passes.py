# ruff: noqa: E501  (prompt text reads better unbroken)
"""Whole-paper passes: the full source (and, if asked, the compiled PDF) goes to the
model with one focus, such as a consistency pass or a mock external review. The
answer is a Markdown report: a summary, action items, and feedback.

Reports live in .proef/passes/ on this machine (<id>.md, with <id>.json for the
prompt, model, commit and the state of each action item) and in the Tiled edit
trail when one is configured. The paper's lines are numbered in what is sent, so
each action item can name file:line and the dashboard can jump there.
"""

from __future__ import annotations

import base64
import contextlib
import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import ctxconfig, trail
from .projects import META, Project

PRESETS: dict[str, dict[str, str]] = {
    "consistency": {
        "label": "Consistency pass",
        "prompt": (
            "Do a consistency pass over the whole paper. Check that numbers, symbols, notation, "
            "terms, units, abbreviations, figure and table references, and claims agree everywhere "
            "they appear: abstract, introduction, results, figure captions, tables, appendices and "
            "conclusion. Flag every place where one part says something another part contradicts, "
            "or uses a different name or symbol for the same thing. Quote both places."
        ),
    },
    "mock_review": {
        "label": "Mock external review",
        "prompt": (
            "Act as an experienced, critical but fair external referee for the journal this paper "
            "targets. Write the report a referee would send: a short summary of what the paper "
            "claims, an assessment of whether the evidence supports each main claim, major issues "
            "(that would block acceptance), minor issues, and a recommendation (accept, minor "
            "revision, major revision, reject) with its reason. Be specific and point to places."
        ),
    },
    "clarity": {
        "label": "Clarity and structure",
        "prompt": (
            "Read the paper as a newcomer to the field would. Where does the argument become hard "
            "to follow, where is a term used before it is explained, where does a section hold "
            "material that belongs elsewhere (results outside Results, method in the introduction), "
            "and where could a figure or table carry what the text struggles to say?"
        ),
    },
    "custom": {"label": "Your own prompt", "prompt": ""},
}

SYSTEM = """You read a whole scientific paper and write a report for its author, in Markdown.

The paper's LaTeX sources follow, file by file, each line numbered as `N| text`. When you point to a place, name it as `file:line` (for example `jsr-paper/main.tex:142`), using those numbers, so the author can jump there.

Write exactly these sections, in this order:

## Summary
Three to six sentences: what you looked at and what you found overall.

## Action items
A checklist, most important first. One item per line, in this form:
- [ ] `file:line` **What to do**, in one sentence. Why, in one more.
Use `file:line` for the first place an item concerns; name other places inside the text. An item that concerns the whole paper uses `general` in place of `file:line`. Give every item a place where you can.

## Feedback
The fuller discussion, under ### subheadings as fits the focus. Quote the paper where it helps.

Write nothing before the first heading. Do not rewrite the paper; report on it."""

_ITEM = re.compile(r"^\s*[-*]\s*\[( |x|X)\]\s*(?:`(?P<where>[^`]+)`)?\s*(?P<text>.+)$")
_WHERE = re.compile(r"^(?P<file>[^:\s]+\.(?:tex|bib|sty|cls)):(?P<line>\d+)(?:-\d+)?$")

_running: dict[str, str] = {}  # project root -> id of the pass running
GRACE = 30.0  # seconds past passes.timeout_s before proef gives a pass up itself
_lock = threading.Lock()


def _dir(p: Project) -> Path:
    return p.root / META / "passes"


def numbered_sources(p: Project, limit: int) -> tuple[str, list[str]]:
    """The paper's .tex files in reading order (then .bib), each line numbered."""
    from .regions import Paper

    paper = Paper(p)
    files = list(dict.fromkeys(rel for rel, _, _ in paper.segs))
    bibs = sorted(
        str(f.relative_to(p.root))
        for f in p.root.rglob("*.bib")
        if not any(x.startswith(".") for x in f.relative_to(p.root).parts)
    )
    out, used, left = [], 0, []
    for rel in files + bibs:
        f = p.root / rel
        if not f.is_file():
            continue
        text = f.read_text(errors="replace")
        body = "\n".join(f"{n}| {ln}" for n, ln in enumerate(text.splitlines(), 1))
        block = f"=== file: {rel} ===\n{body}\n"
        if used + len(block) > limit:
            left.append(rel)
            continue
        out.append(block)
        used += len(block)
    return "".join(out), left


def messages(p: Project, prompt: str, with_pdf: bool) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cfg = ctxconfig.load(p)["passes"]
    src, left = numbered_sources(p, int(cfg["max_chars"]))
    style = (p.root / "proef-style.md").read_text(errors="replace") if (p.root / "proef-style.md").is_file() else ""
    system = SYSTEM + (f"\n\n# The author's house style for this paper\n{style.strip()}" if style.strip() else "")
    text = f"# Focus of this pass\n{prompt.strip()}\n\n# The paper (main file: {p.main})\n{src}" + (
        f"\n[left out for length: {', '.join(left)}]" if left else ""
    )
    content: list[dict[str, Any]] = [{"type": "text", "text": text}]
    pdf_bytes = 0
    if with_pdf:
        if not p.pdf.is_file():
            raise PassError("there is no compiled PDF yet: compile first, or run without the PDF")
        data = p.pdf.read_bytes()
        pdf_bytes = len(data)
        if pdf_bytes > int(cfg["max_pdf_mb"]) * 1_000_000:
            raise PassError(f"the PDF is {pdf_bytes / 1e6:.1f} MB, over the {cfg['max_pdf_mb']} MB limit for a pass")
        content.insert(
            0,
            {
                "type": "file",
                "file": {"file_data": "data:application/pdf;base64," + base64.b64encode(data).decode()},
            },
        )
        content[-1]["text"] += "\n\nThe compiled PDF is attached: use it for the figures and the layout."
    info = {"chars": len(text), "left_out": left, "pdf_bytes": pdf_bytes}
    return [{"role": "system", "content": system}, {"role": "user", "content": content}], info


class PassError(RuntimeError):
    pass


def action_items(md: str) -> list[dict[str, Any]]:
    """The checklist under "## Action items", each with where it points."""
    items: list[dict[str, Any]] = []
    inside = False
    for ln in md.splitlines():
        if ln.startswith("## "):
            inside = ln.strip().lower().startswith("## action items")
            continue
        if not inside:
            continue
        m = _ITEM.match(ln)
        if not m:
            continue
        where = (m.group("where") or "").strip()
        w = _WHERE.match(where)
        items.append(
            {
                "n": len(items),
                "text": m.group("text").strip(),
                "where": where or None,
                "file": w.group("file") if w else None,
                "line": int(w.group("line")) if w else None,
                "done": m.group(1).lower() == "x",
            }
        )
    return items


def with_ticks(md: str, done: set[int]) -> str:
    """The report with the action items ticked off so far shown as [x]."""
    out, inside, n = [], False, 0
    for ln in md.splitlines():
        if ln.startswith("## "):
            inside = ln.strip().lower().startswith("## action items")
        elif inside and _ITEM.match(ln):
            if n in done:
                ln = re.sub(r"\[ \]", "[x]", ln, count=1)
            n += 1
        out.append(ln)
    return "\n".join(out) + ("\n" if md.endswith("\n") else "")


def _meta_path(p: Project, pid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{8,16}", pid):
        raise PassError("no such pass")
    return _dir(p) / f"{pid}.json"


def _save(p: Project, meta: dict[str, Any], md: str | None = None) -> None:
    d = _dir(p)
    d.mkdir(parents=True, exist_ok=True)
    if md is not None:
        (d / f"{meta['id']}.md").write_text(md)
    tmp = d / f"{meta['id']}.json.tmp"
    tmp.write_text(json.dumps(meta, indent=1))
    tmp.replace(d / f"{meta['id']}.json")
    rec = dict(meta)
    if md is not None or (d / f"{meta['id']}.md").is_file():
        rec["report"] = (d / f"{meta['id']}.md").read_text(errors="replace")
    trail.put(p.root, "passes", [rec])


def _settle(p: Project, meta: dict[str, Any]) -> dict[str, Any]:
    """A pass marked running that no thread of this editor runs was cut off (the editor stopped)."""
    if meta.get("status") == "running" and _running.get(str(p.root)) != meta.get("id"):
        meta.update(status="failed", error="interrupted: the editor stopped while the pass was running")
        with contextlib.suppress(OSError):
            _meta_path(p, meta["id"]).write_text(json.dumps(meta, indent=1))
    return meta


def cancel(p: Project, pid: str) -> dict[str, Any]:
    """Give up a running pass now; a late answer still appears, marked late."""
    f = _meta_path(p, pid)
    if not f.is_file():
        raise PassError("no such pass")
    with _lock:
        meta = json.loads(f.read_text())
        if meta.get("status") == "running":
            meta.update(status="failed", error="cancelled by the author")
            f.write_text(json.dumps(meta, indent=1))
        if _running.get(str(p.root)) == pid:
            _running.pop(str(p.root), None)
    return get(p, pid)


def _ticked(p: Project, meta: dict[str, Any]) -> set[int]:
    """Items the author ticked, plus items with an accepted fix, minus items the
    author unticked again after that."""
    s = set(meta.get("done", []))
    fixes = meta.get("fixes") or {}
    if fixes:
        props = p.proposals()
        for n, ids in fixes.items():
            if any((props.get(i) or {}).get("status") == "accepted" for i in ids):
                s.add(int(n))
    return s - set(meta.get("unticked", []))


def get(p: Project, pid: str) -> dict[str, Any]:
    f = _meta_path(p, pid)
    if not f.is_file():
        raise PassError("no such pass")
    meta = _settle(p, json.loads(f.read_text()))
    md_file = f.with_suffix(".md")
    md = md_file.read_text(errors="replace") if md_file.is_file() else ""
    ticked = _ticked(p, meta)
    md = with_ticks(md, ticked)
    items = action_items(md)
    fixes = meta.get("fixes") or {}
    for it in items:
        it["fixes"] = fixes.get(str(it["n"]), [])
    return {**meta, "report": md, "items": items}


def all_passes(p: Project) -> list[dict[str, Any]]:
    out = []
    for f in sorted(_dir(p).glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True):
        with contextlib.suppress(ValueError, OSError):
            m = _settle(p, json.loads(f.read_text()))
            md = f.with_suffix(".md")
            items = action_items(md.read_text(errors="replace")) if md.is_file() else []
            ticked = _ticked(p, m)
            m["items_total"] = len(items)
            m["items_done"] = sum(1 for i in items if i["done"] or i["n"] in ticked)
            out.append(m)
    return out


def mark(p: Project, pid: str, n: int, done: bool) -> dict[str, Any]:
    f = _meta_path(p, pid)
    if not f.is_file():
        raise PassError("no such pass")
    meta = json.loads(f.read_text())
    s = set(meta.get("done", []))
    off = set(meta.get("unticked", []))
    (s.add if done else s.discard)(n)
    # unticking an item whose fix was accepted must stick
    (off.discard if done else off.add)(n)
    meta["done"], meta["unticked"] = sorted(s), sorted(off)
    _save(p, meta)
    return get(p, pid)


def delete(p: Project, pid: str) -> None:
    f = _meta_path(p, pid)
    for g in (f, f.with_suffix(".md")):
        g.unlink(missing_ok=True)


def running(p: Project) -> str | None:
    return _running.get(str(p.root))


def start(
    p: Project, complete: Any, model: str, preset: str, prompt: str, with_pdf: bool, wait: bool = False
) -> dict[str, Any]:
    """Begin a pass; the report appears when the model has answered."""
    if preset not in PRESETS:
        raise PassError(f"unknown preset {preset!r}")
    prompt = (prompt or "").strip() or PRESETS[preset]["prompt"]
    if not prompt:
        raise PassError("write what this pass should look at")
    msgs, info = messages(p, prompt, with_pdf)  # errors (no PDF, too large) before anything starts
    with _lock:
        if _running.get(str(p.root)):
            raise PassError("a pass over this paper is already running")
        pid = uuid.uuid4().hex[:12]
        _running[str(p.root)] = pid
    head = p.history(1)
    meta = {
        "id": pid,
        "created": time.time(),
        "preset": preset,
        "label": PRESETS[preset]["label"],
        "prompt": prompt,
        "with_pdf": with_pdf,
        "model": model,
        "commit": head[0]["id"] if head else None,
        "status": "running",
        "error": None,
        "seconds": None,
        "done": [],
        **info,
    }
    _save(p, meta)

    limit = float(ctxconfig.load(p)["passes"]["timeout_s"])
    out_tokens = int(ctxconfig.load(p)["passes"]["max_output_tokens"])
    root = str(p.root)

    def header() -> str:
        return (
            f"# {meta['label']}: {p.alias or p.name}\n\n"
            f"*{time.strftime('%Y-%m-%d %H:%M', time.localtime(meta['created']))}"
            f" · model {model or 'default'}"
            f"{' · with the PDF' if with_pdf else ''}"
            f"{' · version ' + str(meta['commit'])[:8] if meta['commit'] else ''}*\n\n"
            f"> {prompt.strip()}\n\n"
        )

    def finish(status: str, **kw: Any) -> None:
        """Record the outcome once: the deadline and a late answer must not both win."""
        with _lock:
            cur = json.loads(_meta_path(p, pid).read_text())
            if cur.get("status") == "done" or (cur.get("status") != "running" and status != "done"):
                return  # already decided; only a late answer may still turn a given-up pass into a report
            md = kw.pop("report", None)
            meta.update(status=status, error=kw.pop("error", None) if status == "failed" else None, **kw)
            meta["received_chars"] = cur.get("received_chars", 0)
            _save(p, meta, md)
            if _running.get(root) == pid:
                _running.pop(root, None)

    def call_model() -> None:
        """The model call, streamed when the router can: the page sees the answer arrive."""
        from . import llm as llm_mod
        from .regions import call

        t0 = time.time()
        last = [0.0]

        def progress(n: int) -> None:  # characters of the answer so far, saved every few seconds
            if time.time() - last[0] > 3:
                last[0] = time.time()
                with _lock, contextlib.suppress(Exception):
                    cur = json.loads(_meta_path(p, pid).read_text())
                    if cur.get("status") == "running":
                        cur["received_chars"] = n
                        _meta_path(p, pid).write_text(json.dumps(cur, indent=1))

        llm_mod.progress_sink.fn = progress
        try:
            reply = call(complete, msgs, out_tokens)
            md = reply.strip()
            k = md.find("## ")
            md = md[k:] if k > 0 else md  # anything before the first heading is chatter
            took = round(time.time() - t0, 1)
            late = took > limit
            finish("done", seconds=took, late=late, report=header() + md + "\n")
        except Exception as exc:  # noqa: BLE001 - shown on the page
            took = round(time.time() - t0, 1)
            what = f"{type(exc).__name__}: {exc}"[:500]
            if "timeout" in what.lower() or "timed out" in what.lower():
                what = (
                    f"the model did not answer within {limit:.0f} s (gave up after {took:.0f} s). "
                    "Raise passes.timeout_s under Paper -> Context, pick a faster model, or leave out the PDF. "
                    f"({what})"
                )
            finish("failed", error=what, seconds=took)
        finally:
            llm_mod.progress_sink.fn = None

    def work() -> None:
        # the HTTP client's own timeout counts the wait between bytes, not the whole call, so a
        # proxy that keeps the line open can hold it for ever: proef keeps its own deadline
        t = threading.Thread(target=call_model, name=f"proef-pass-call-{pid}", daemon=True)
        t.start()
        t.join(limit + GRACE)
        if t.is_alive():
            finish(
                "failed",
                seconds=round(limit + GRACE),
                error=(
                    f"no complete answer within {limit:.0f} s, so the pass was given up (the call itself may still "
                    "finish: if it does, its report appears here, marked late). Raise passes.timeout_s under "
                    "Paper -> Context, pick a faster model, or leave out the PDF."
                ),
            )

    if wait:
        work()
    else:
        threading.Thread(target=work, name=f"proef-pass-{pid}", daemon=True).start()
    return get(p, pid)


# ---- from an action item to a proposed edit ----------------------------------------------


def _paragraph(text: str, line: int) -> tuple[int, int, str]:
    """The paragraph (between blank lines) holding a line: start and end offsets, and its text."""
    lines = text.splitlines(keepends=True)
    if not lines:
        return 0, 0, ""
    k = max(0, min(line - 1, len(lines) - 1))
    a = k
    while a > 0 and lines[a - 1].strip():
        a -= 1
    b = k
    while b + 1 < len(lines) and lines[b + 1].strip():
        b += 1
    start = sum(len(x) for x in lines[:a])
    body = "".join(lines[a : b + 1]).rstrip("\n")
    return start, start + len(body), body


def fix(p: Project, pid: str, n: int, propose: Any) -> dict[str, Any]:
    """One action item to a proposed edit, by its own model call: the item becomes a
    typed remark on the paragraph it points to (or, for a general item, a remark the
    editor routes to its places), and the proposal joins Review -> Suggestions,
    grouped per pass. ``propose`` is the editor's remark-to-proposal call."""
    r = get(p, pid)
    item = next((i for i in r["items"] if i["n"] == n), None)
    if item is None:
        raise PassError("no such action item")
    words = re.sub(r"\*\*(.+?)\*\*", r"\1", item["text"]).strip()
    said = f"{words} (action item {n + 1} of a {r['label'].lower()} of the whole paper)"
    ann: dict[str, Any] = {
        "id": f"urn:proef:pass:{pid}:{n}",
        "type": "Annotation",
        "body": {"type": "TextualBody", "value": said},
        "target": [],
        "proef:pass": {"id": pid, "n": n, "label": r["label"]},
    }
    if item.get("file") and item.get("line"):
        f = p.root / item["file"]
        if not f.is_file() or ".." in item["file"]:
            raise PassError(f"{item['file']} is not a file of this paper")
        a, b, para = _paragraph(f.read_text(errors="replace"), int(item["line"]))
        ann["target"] = [
            {
                "stem:kind": "source",
                "source": item["file"],
                "selector": [
                    {"type": "TextPositionSelector", "start": a, "end": b},
                    {"type": "TextQuoteSelector", "exact": para},
                ],
            }
        ]
    made = propose([ann])
    tagged = []
    for rec in made:
        rec = dict(rec)
        rec.update(
            source="full-paper pass",
            group=f"pass-{pid}",
            group_label=f"fixes from the {r['label'].lower()} of {time.strftime('%d %b %H:%M', time.localtime(r['created']))}",
            **{"pass": {"id": pid, "n": n}},
        )
        tagged.append(rec)
    p.merge_proposals(tagged)
    meta = json.loads(_meta_path(p, pid).read_text())
    meta.setdefault("fixes", {})[str(n)] = [r["id"] for r in tagged]
    _save(p, meta)
    return {"proposals": tagged, "pass": get(p, pid)}
