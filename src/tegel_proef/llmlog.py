"""Every model call, exactly as it went: the model-call log.

The server wraps each completer it hands out with ``wrap(project, completer, alias)``.
Each call is recorded in ``.proef/llm-log.jsonl`` (on this machine, never
committed; also in the Tiled edit trail when one is configured, see trail.py):
the messages as sent (cache markers included, after the router's own
changes), the parameters, the reply as it came back (before reasoning is stripped),
any reasoning the provider returned separately, the text the editor then used,
token counts, time taken, and the error if the call failed. What the call was for is
read off its system prompt. The newest ``llm_log.keep`` calls are kept.
"""

from __future__ import annotations

import contextlib
import json
import threading
import time
import uuid
from typing import Any

from . import ctxconfig, trail
from .projects import META, Project

_locks: dict[str, threading.Lock] = {}


def _purposes() -> list[tuple[str, str]]:
    """(the start of a system prompt, what the call is for)."""
    from tegel_proef import latex as lx

    from . import consistency, inbox, passes, regions, repeats, rules, summaries, sweep

    def head(t: str) -> str:
        return t.split("{", 1)[0][:70]

    return [
        (head(regions.REGION_SYSTEM), "region rewrite"),
        (head(regions.PLAN_SYSTEM), "routing"),
        (head(inbox.DIGEST_SYSTEM), "inbox digest"),
        (head(repeats.CHECK_SYSTEM), "repeat check"),
        (head(rules.SYSTEM), "house style"),
        (head(consistency.SYSTEM), "consistency"),
        (head(sweep.SYSTEM), "look over"),
        (head(passes.SYSTEM), "paper pass"),
        (head(summaries.SECTION_PROMPT), "section summary"),
        (head(summaries.PAPER_PROMPT), "paper summary"),
        (head(lx.SYSTEM), "edit"),
    ]


def _text(content: Any) -> str:
    if isinstance(content, list):
        return "\n\n".join(str(b.get("text", "")) for b in content if isinstance(b, dict))
    return str(content or "")


def purpose(messages: list[dict[str, Any]]) -> str:
    system = next((_text(m.get("content")) for m in messages if m.get("role") == "system"), "")
    user = _text(messages[-1].get("content")) if messages else ""
    for start, name in _purposes():
        if start and system.startswith(start):
            if name == "edit" and "Fix this LaTeX compile problem" in user:
                return "compile fix"
            return name
    return "other"


def _file(p: Project):
    return p.root / META / "llm-log.jsonl"


def _slim(messages: Any) -> Any:
    """Attached files (a pass's PDF) are logged as their size, not their bytes."""
    if not isinstance(messages, list):
        return messages
    out = []
    for m in messages:
        c = m.get("content") if isinstance(m, dict) else None
        if isinstance(c, list):
            blocks = []
            for b in c:
                data = ((b.get("file") or {}).get("file_data") or "") if isinstance(b, dict) else ""
                if data:
                    blocks.append(
                        {"type": "file", "file": {"file_data": f"[attached file, {len(data) * 3 // 4} bytes]"}}
                    )
                else:
                    blocks.append(b)
            m = {**m, "content": blocks}
        out.append(m)
    return out


def record(p: Project, entry: dict[str, Any]) -> None:
    entry = {**entry, "sent": _slim(entry.get("sent"))}
    cfg = ctxconfig.load(p)["llm_log"]
    if not cfg["enabled"]:
        return
    keep = int(cfg["keep"])
    f = _file(p)
    f.parent.mkdir(parents=True, exist_ok=True)
    with _locks.setdefault(str(f), threading.Lock()):
        with f.open("a") as out:
            out.write(json.dumps(entry, default=str) + "\n")
        # trim now and then, not on every call
        if f.stat().st_size > 1_000_000:
            lines = f.read_text().splitlines()
            if len(lines) > keep * 1.25:
                f.write_text("\n".join(lines[-keep:]) + "\n")
    trail.put(p.root, "llm", [entry])  # the Tiled copy keeps every call, also those trimmed here


def entries(p: Project) -> list[dict[str, Any]]:
    f = _file(p)
    if not f.exists():
        return []
    out = []
    for ln in f.read_text().splitlines():
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def summary(e: dict[str, Any]) -> dict[str, Any]:
    usage = e.get("usage") or {}
    return {
        "id": e["id"],
        "time": e["time"],
        "purpose": e.get("purpose"),
        "alias": e.get("alias"),
        "seconds": e.get("seconds"),
        "error": e.get("error"),
        "sent_chars": sum(len(_text(m.get("content"))) for m in e.get("sent") or []),
        "reply_chars": len(e.get("raw") or ""),
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "cached_tokens": usage.get("cached_tokens"),
        "finish_reason": e.get("finish_reason"),
        "first_line": next(
            (ln for ln in _text((e.get("sent") or [{}])[-1].get("content")).splitlines() if ln.strip()), ""
        )[:140],
    }


def _first_line(e: dict[str, Any]) -> str:
    last = (e.get("sent") or [{}])[-1]
    return next((ln for ln in _text(last.get("content")).splitlines() if ln.strip()), "")[:140]


def clear(p: Project) -> None:
    f = _file(p)
    if f.exists():
        f.unlink()


class Logged:
    """A completer that records each call it passes on."""

    def __init__(self, p: Project, inner: Any, alias: str | None):
        self.p, self.inner, self.alias = p, inner, alias

    @property
    def calls(self) -> list[dict[str, Any]]:
        return getattr(self.inner, "calls", [])

    def __call__(self, messages: list[dict[str, Any]], max_tokens: int | None = None) -> str:
        t0 = time.time()
        text: str | None = None
        error: str | None = None
        n_before = len(self.calls)
        try:
            if max_tokens:
                try:
                    text = self.inner(messages, max_tokens=max_tokens)
                except TypeError:  # a completer without options (tests, older stand-ins)
                    text = self.inner(messages)
            else:
                text = self.inner(messages)
            return str(text)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            ex = getattr(self.inner, "last_exchange", None) or {}
            usage = self.calls[-1] if len(self.calls) > n_before else None
            with contextlib.suppress(Exception):  # the log never breaks a call
                record(
                    self.p,
                    {
                        "id": uuid.uuid4().hex[:12],
                        "time": t0,
                        "seconds": round(time.time() - t0, 3),
                        "purpose": purpose(messages),
                        "alias": (usage or {}).get("alias") or self.alias,
                        "served_by": ex.get("served_by"),
                        "params": ex.get("params") or ({"max_tokens": max_tokens} if max_tokens else {}),
                        "sent": ex.get("sent") or messages,
                        "raw": ex.get("raw") if ex.get("raw") is not None else text,
                        "reasoning": ex.get("reasoning"),
                        "used": text,
                        "finish_reason": ex.get("finish_reason"),
                        "usage": usage,
                        "error": error,
                    },
                )


def wrap(p: Project, inner: Any, alias: str | None = None) -> Any:
    return None if inner is None else Logged(p, inner, alias)
