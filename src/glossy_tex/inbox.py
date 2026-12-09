"""Outside material for a paper: pasted text and dropped files.

Items live in ``.glossy-tex/inbox/`` inside the project, which git ignores: they
stay on this machine and are never committed with the paper. Each has a short
spoken name ("inbox 1", "inbox 2"), used in remarks ("summarize inbox 2 into
the introduction"), or is pointed at by clicking it while talking.

Material up to inbox.material_chars (glossy-context.yaml) goes to the model whole. Longer material is
condensed first, part by part, into notes that keep numbers, methods, findings
and citations; the digest is kept next to the item and reused.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any

from .projects import META, Project

MATERIAL_CHARS = 360000  # default (about 100k tokens); glossy-context.yaml inbox.material_chars
CHUNK_CHARS = 60000


class InboxError(ValueError):
    pass


def _dir(p: Project):
    d = p.root / META / "inbox"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _index(p: Project) -> list[dict[str, Any]]:
    f = _dir(p) / "index.json"
    return json.loads(f.read_text()) if f.exists() else []


def _save(p: Project, rows: list[dict[str, Any]]) -> None:
    (_dir(p) / "index.json").write_text(json.dumps(rows, indent=1))


def items(p: Project) -> list[dict[str, Any]]:
    return _index(p)


def add(p: Project, text: str, title: str = "", origin: str = "pasted") -> dict[str, Any]:
    text = text.replace("\r\n", "\n")
    if not text.strip():
        raise InboxError("nothing to add: the text is empty")
    rows = _index(p)
    n = max((r["n"] for r in rows), default=0) + 1
    first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    item = {
        "id": hashlib.sha1(f"{time.time()}{n}".encode()).hexdigest()[:10],
        "n": n,
        "name": f"inbox {n}",
        "title": (title or first)[:80],
        "origin": origin,
        "chars": len(text),
        "words": len(text.split()),
        "created": time.time(),
    }
    (_dir(p) / f"{item['id']}.txt").write_text(text)
    rows.append(item)
    _save(p, rows)
    return item


def get(p: Project, item_id: str) -> tuple[dict[str, Any], str]:
    row = next((r for r in _index(p) if r["id"] == item_id), None)
    if row is None:
        raise InboxError(f"no inbox item {item_id}")
    return row, (_dir(p) / f"{item_id}.txt").read_text(errors="replace")


def delete(p: Project, item_id: str) -> None:
    rows = _index(p)
    if not any(r["id"] == item_id for r in rows):
        raise InboxError(f"no inbox item {item_id}")
    for f in _dir(p).glob(f"{item_id}*"):
        f.unlink()
    _save(p, [r for r in rows if r["id"] != item_id])


_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}


def named_in(p: Project, said: str) -> list[str]:
    """Inbox items a remark names: "inbox 2", "inbox two"; a bare "the inbox"
    or "the pasted text" means the newest item."""
    rows = _index(p)
    if not rows:
        return []
    s = said.lower()
    out = []
    for m in re.finditer(r"\binbox(?:\s+(?:item\s+)?(\d+|" + "|".join(_NUM) + r"))?\b", s):
        if m.group(1):
            n = int(m.group(1)) if m.group(1).isdigit() else _NUM[m.group(1)]
            out += [r["id"] for r in rows if r["n"] == n]
        else:
            out.append(rows[-1]["id"])
    if not out and re.search(r"\b(?:the )?(pasted|dropped) (text|material|notes|document)\b", s):
        out.append(rows[-1]["id"])
    return list(dict.fromkeys(out))


DIGEST_SYSTEM = """You condense one part of a longer document into notes for a scientist who will
use them to write a paper. Keep every number with its unit, every named method, sample, dataset,
finding and citation (author, year, title or DOI as given). Drop repetition and filler. Write
plain text in short paragraphs or bullet lines; no preamble."""


def material(p: Project, item_id: str, complete: Any = None) -> tuple[str, dict[str, Any]]:
    """The text the model gets for an item: whole, or its digest when too long."""
    row, text = get(p, item_id)
    from .ctxconfig import load as load_config

    limit = int(load_config(p)["inbox"]["material_chars"])
    if len(text) <= limit or complete is None:
        return text[:limit], {"digest": False}
    key = hashlib.sha1(text.encode()).hexdigest()[:12]
    cached = _dir(p) / f"{item_id}.digest-{key}.txt"
    if cached.exists():
        return cached.read_text(), {"digest": True, "cached": True}
    from .regions import call

    chunks = [text[i : i + CHUNK_CHARS] for i in range(0, len(text), CHUNK_CHARS)]
    notes = []
    for k, chunk in enumerate(chunks, 1):
        msgs = [
            {"role": "system", "content": DIGEST_SYSTEM},
            {"role": "user", "content": f"Part {k} of {len(chunks)} of “{row['title']}”:\n\n{chunk}"},
        ]
        notes.append(f"[Part {k} of {len(chunks)}]\n" + call(complete, msgs, 3000).strip())
    digest = "\n\n".join(notes)
    cached.write_text(digest)
    return digest, {"digest": True, "cached": False, "parts": len(chunks)}


def render(p: Project, ids: list[str], complete: Any = None) -> tuple[str, list[str], int, list[str]]:
    """The material block for a request: (text, names, characters, notes)."""
    blocks, names, notes = [], [], []
    for i in ids:
        try:
            row, _ = get(p, i)
        except InboxError as e:
            notes.append(str(e))
            continue
        text, info = material(p, i, complete)
        if info.get("digest"):
            notes.append(f"{row['name']} is long ({row['words']} words); the model got a condensed version")
        names.append(row["name"])
        blocks.append(f"## {row['name']}: {row['title']}\n{text}")
    joined = "\n\n".join(blocks)
    return joined, names, len(joined), notes
