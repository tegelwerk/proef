"""Changes on main: what arrived from elsewhere, summarised, without blocking anyone.

Coworkers may change the paper on main directly: from Overleaf (its GitHub sync
writes to the default branch), by hand, or with any tool. proef does not stop or
gate that. Whenever a pull brings commits in (or on request, between any two
versions), it writes a digest: each commit with its author, files, line counts,
images before and after, and the numbers it adds or removes in the LaTeX sources;
the paper's number ledger before and after; and, on request, a short summary in
plain words written by a model. The author marks a digest read; that is recorded,
nothing else is required.

Digests are kept in .proef/digests/<id>.json and go to the Tiled edit trail
(kind "digests"); the provenance export names, for each commit made outside
proef, the digest that summarised it and who read it.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from . import numbers as nb
from . import trail
from .projects import META, Project, ProjectError, _git

# trailers that mark a commit made through proef's own flows
PROEF_TRAILERS = ("Proef-Proposal", "Proef-Action", "Review-Commit", "Proef-Pass", "Review-Branch-Head")
MAX_DIFF = 60000  # characters of the combined change shown to the model


def _out(p: Project, *args: str) -> str:
    r = _git(p.root, *args)
    return r.stdout if r.returncode == 0 else ""


def _dir(p: Project) -> Path:
    return p.root / META / "digests"


def _trailers(msg: str) -> dict[str, list[str]]:
    from .reviews import trailers

    return trailers(msg)


def _commit(p: Project, sha: str) -> dict[str, Any]:
    from . import generated as gen
    from .reviews import _file_changes

    msg = _out(p, "log", "-1", "--format=%B", sha)
    t = _trailers(msg)
    files = _file_changes(p, sha, own=f"{META}/")
    is_gen = gen.matcher(p, sha)
    for f in files:
        f["generated"] = is_gen(f["path"])
    written = [f["path"] for f in files if not f["generated"]]
    full = _out(p, "show", "--format=", "-U0", sha, "--", *written) if written else ""
    via = (
        "proef"
        if any(k in t for k in PROEF_TRAILERS) or msg.startswith(("Save point", "Undo ", "Restore "))
        else "outside"
    )
    return {
        "sha": sha,
        "subject": msg.strip().splitlines()[0] if msg.strip() else "",
        "message": msg.strip(),
        "author": _out(p, "log", "-1", "--format=%an <%ae>", sha).strip(),
        "time": _out(p, "log", "-1", "--format=%aI", sha).strip(),
        "via": via,  # outside: made on main by someone or something other than proef
        "changes": files,
        "numbers": nb.of_diff(full),
        "diff": _out(p, "show", "--format=", "-U3", sha, "--", *[f["path"] for f in files])[:40000] if files else "",
    }


def make(p: Project, before: str, after: str, why: str = "pull") -> dict[str, Any] | None:
    """A digest of the commits in before..after (merges left out: their sides are listed).
    None when nothing came in."""
    from .reviews import number_ledger

    shas = _out(p, "rev-list", "--reverse", "--no-merges", f"{before}..{after}").split()
    if not shas:
        return None
    commits = [_commit(p, s) for s in shas]
    outside = [c for c in commits if c["via"] == "outside"]
    files: dict[str, dict[str, Any]] = {}
    for c in commits:
        for f in c["changes"]:
            files.setdefault(f["path"], {"path": f["path"], "commits": [], "image": f["image"]})["commits"].append(
                c["sha"]
            )
    authors = sorted({c["author"] for c in outside})
    did = time.strftime("%Y%m%d-%H%M%S")
    rec = {
        "id": f"{did}-{after[:8]}",
        "why": why,  # pull, or asked for between two versions
        "before": before,
        "after": after,
        "created": time.time(),
        "commits": commits,
        "counts": {"commits": len(commits), "outside": len(outside), "files": len(files)},
        "authors": authors,
        "files": list(files.values()),
        "numbers": number_ledger(p, before, after),
        "summary": None,  # a model's plain-words summary, on request
        "read": None,  # who marked it read, and when
    }
    _save(p, rec)
    return rec


def _save(p: Project, rec: dict[str, Any]) -> None:
    d = _dir(p)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{rec['id']}.json").write_text(json.dumps(rec, indent=1))
    trail.put(p.root, "digests", [{k: v for k, v in rec.items() if k != "commits"} | {"commits": [
        {k: v for k, v in c.items() if k != "diff"} for c in rec["commits"]]}])  # fmt: skip


def get(p: Project, did: str) -> dict[str, Any]:
    f = _dir(p) / f"{did}.json"
    if "/" in did or not f.is_file():
        raise ProjectError(f"no digest {did}")
    return dict(json.loads(f.read_text()))


def listing(p: Project) -> list[dict[str, Any]]:
    d = _dir(p)
    out = []
    for f in sorted(d.glob("*.json"), reverse=True) if d.is_dir() else []:
        try:
            r = json.loads(f.read_text())
        except ValueError:
            continue
        row = {k: r.get(k) for k in ("id", "why", "before", "after", "created", "counts", "authors", "read")}
        row["numbers_clean"] = (r.get("numbers") or {}).get("clean")
        row["summarised"] = bool(r.get("summary"))
        out.append(row)
    return out


def image(p: Project, did: str, sha: str, path: str, side: str) -> tuple[bytes, str]:
    """An image a commit of the digest changed, before or after it."""
    import subprocess

    from .reviews import IMAGES

    rec = get(p, did)
    c = next((c for c in rec["commits"] if c["sha"] == sha), None)
    if c is None or not any(f["path"] == path and f["image"] for f in c["changes"]):
        raise ProjectError("not an image of this digest")
    at = f"{sha}^" if side == "before" else sha
    r = subprocess.run(["git", "cat-file", "blob", f"{at}:{path}"], cwd=p.root, capture_output=True, timeout=30)
    if r.returncode != 0 or not path.lower().endswith(IMAGES):
        raise ProjectError(f"{path} does not exist {side} this change")
    ext = path.lower().rsplit(".", 1)[-1]
    return r.stdout, {"svg": "image/svg+xml", "jpg": "image/jpeg"}.get(ext, f"image/{ext}")


def unread(p: Project) -> int:
    return sum(1 for r in listing(p) if not r["read"])


def mark_read(p: Project, did: str, who: str, read: bool = True) -> dict[str, Any]:
    rec = get(p, did)
    rec["read"] = {"by": who, "at": time.time()} if read else None
    _save(p, rec)
    return rec


SYSTEM = """You summarise changes that coworkers made to a scientific paper, for its author.
You are given the commits (author, message) and their combined diff of the LaTeX
sources and other files. Write Markdown, short and plain:

## Summary
Two to five sentences: what changed in the paper's content and argument, by whom.

## Changes worth checking
A bulleted list, most important first: each changed claim, number, equation, figure,
table, citation or section, with the file and line it is at (`file.tex:123`) and the
commit's short sha. Say plainly when a number or a result changed.

## Small edits
One line on wording, typos and layout, if any.

Do not judge or rewrite. Report only what the diff shows."""


def summarise(p: Project, did: str, complete: Any, max_tokens: int = 3000) -> dict[str, Any]:
    """A model's summary of a digest, in plain words, kept with the digest."""
    from .regions import call

    if complete is None:
        raise ProjectError("no model is set up for summaries")
    rec = get(p, did)
    head = "\n".join(f"- {c['sha'][:8]} {c['author']}: {c['subject']}" for c in rec["commits"])
    paths = [f["path"] for f in rec["files"] if not f["image"]]
    diff = _out(p, "diff", "-U2", rec["before"], rec["after"], "--", *paths)[:MAX_DIFF] if paths else ""
    nums = rec["numbers"]
    ledger = (
        f"Numbers in the LaTeX sources: {len(nums['changed'])} changed, {len(nums['lost'])} lost, "
        f"{len(nums['added'])} new."
    )
    msgs = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": f"Commits:\n{head}\n\n{ledger}\n\nCombined diff:\n```diff\n{diff}\n```"},
    ]
    text = call(complete, msgs, max_tokens).strip()
    k = text.find("## ")
    rec["summary"] = {"text": text[k:] if k > 0 else text, "at": time.time(), "truncated": len(diff) >= MAX_DIFF}
    _save(p, rec)
    return rec


def covering(p: Project) -> dict[str, dict[str, Any]]:
    """commit sha -> the digest that listed it, with whether and by whom it was read."""
    out: dict[str, dict[str, Any]] = {}
    for row in listing(p):
        rec = get(p, row["id"])
        for c in rec["commits"]:
            out.setdefault(
                c["sha"], {"digest": rec["id"], "read": rec.get("read"), "summarised": bool(rec.get("summary"))}
            )
    return out
