"""The paper's stable identity: its repository's first commit.

A folder can be renamed or cloned elsewhere, and a Tiled server sees many
machines; the first commit of the paper's git history is the same in every
clone. It is stored in .proef/project.json the first time it is asked for, so
it stays put even if history is later rewritten, and it names the paper in the
Tiled edit trail, in AGENTS.md, in review folders and in the provenance export.
"""

from __future__ import annotations

import contextlib
import json
import subprocess
from pathlib import Path

META = ".proef"


def _git(root: Path, *args: str) -> str:
    r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=30)
    return r.stdout.strip() if r.returncode == 0 else ""


def paper_id(root: Path) -> str | None:
    """The full hash of the first commit, or None for a folder without history."""
    f = root / META / "project.json"
    meta: dict = {}
    with contextlib.suppress(OSError, ValueError):
        meta = json.loads(f.read_text())
    if meta.get("paper_id"):
        return str(meta["paper_id"])
    if not (root / ".git").exists():
        return None
    roots = _git(root, "rev-list", "--max-parents=0", "HEAD").split()
    if not roots:
        return None
    # several roots (histories joined by a merge): the oldest is the paper's beginning
    first = min(roots, key=lambda c: (int(_git(root, "log", "-1", "--format=%ct", c) or 0), c))
    if f.parent.is_dir():
        with contextlib.suppress(OSError):
            f.write_text(json.dumps({**meta, "paper_id": first}, indent=1))
    return first


def paper_key(root: Path) -> str:
    """The paper's key in Tiled: p-<first 16 hex of the first commit>, else the folder name."""
    pid = paper_id(root)
    return f"p-{pid[:16]}" if pid else root.name
