"""Generated files: written by a script, never by hand.

A paper marks them in its root ``.gitattributes`` with ``linguist-generated`` (GitHub's
own convention; GitHub collapses their diffs too), for example

    jsr-paper/trace/TRACE.md linguist-generated=true

proef reads that at a given version. Changes that touch only generated files need no
approval in Incoming reviews: they are taken when the review is finished, from the
branch's last version of those files, and recorded as taken automatically. The number
guard and the number ledger leave generated files out: their numbers are derived.
"""

from __future__ import annotations

import fnmatch
from collections.abc import Callable

from .projects import Project, _git

ATTR = "linguist-generated"


def _rules(text: str) -> list[tuple[str, bool]]:
    out = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        pattern, *attrs = line.split()
        for a in attrs:
            if a in (ATTR, f"{ATTR}=true"):
                out.append((pattern, True))
            elif a in (f"-{ATTR}", f"!{ATTR}", f"{ATTR}=false"):
                out.append((pattern, False))
    return out


def _matches(pattern: str, path: str) -> bool:
    """gitattributes matching, simplified: a pattern without a slash matches the file
    name anywhere; with one, the path from the repository root (** for any folders)."""
    p = pattern.lstrip("/")
    if "/" not in pattern.rstrip("/"):
        return fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], p)
    if p.endswith("/"):
        return path.startswith(p)
    return fnmatch.fnmatchcase(path, p) or fnmatch.fnmatchcase(path, p.replace("**/", ""))


def matcher(p: Project, ref: str | None = "HEAD") -> Callable[[str], bool]:
    """A test for "is this path generated", from .gitattributes at that version (None:
    the file as it is on disk). The last matching line wins, as in git."""
    if ref is None:
        f = p.root / ".gitattributes"
        text = f.read_text(errors="replace") if f.is_file() else ""
    else:
        r = _git(p.root, "show", f"{ref}:.gitattributes")
        text = r.stdout if r.returncode == 0 else ""
    rules = _rules(text)

    def is_generated(path: str) -> bool:
        hit = False
        for pattern, value in rules:
            if _matches(pattern, path):
                hit = value
        return hit

    return is_generated


def summary(diff: str) -> str:
    """One line on what a change to a generated file did: whether anything beyond
    commit hashes changed, and how many lines."""
    import re
    from collections import Counter

    gone = [ln[1:] for ln in diff.splitlines() if ln.startswith("-") and not ln.startswith("---")]
    came = [ln[1:] for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++")]
    if not gone and not came:
        return "no change"
    norm = re.compile(r"\b[0-9a-f]{7,40}\b")
    n = lambda k: f"{k} line{'' if k == 1 else 's'}"  # noqa: E731
    if Counter(norm.sub("#", x) for x in gone) == Counter(norm.sub("#", x) for x in came):
        return f"{n(len(came))}, only commit ids changed"
    return f"{n(len(came))} in, {len(gone)} out"
