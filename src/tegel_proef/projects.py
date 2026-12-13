"""Projects: a folder of LaTeX sources that is also a git repository.

Layout of a project folder:

    <projects root>/<name>/
        main.tex, sections/, figures/, refs.bib ...   the sources
        .build/                                      latexmk output (PDF, SyncTeX, aux, log)
        .proef/project.json                     main file, created
        .proef/annotations.jsonl                every voice annotation received
        .proef/proposals.json                   LLM edit proposals and their status
        .git/                                        one commit per accepted edit or save point

Paths from the browser are relative to the project folder; anything that
resolves outside it, or into a hidden folder, is refused.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
TEXT_EXT = {".tex", ".bib", ".sty", ".cls", ".bst", ".bbx", ".cbx", ".txt", ".md", ".cfg", ".def"}
FIGURE_EXT = {".png", ".jpg", ".jpeg", ".pdf", ".eps", ".svg"}
TEMPLATES = Path(__file__).parent / "templates"
META = ".proef"


class ProjectError(ValueError):
    """Bad name, bad path, missing file: a 4xx for the caller."""


class Conflict(RuntimeError):
    """The file changed since the version the caller started from."""


def version_of(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _git(root: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-c", "user.name=proef editor", "-c", "user.email=proef@localhost", *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=check,
        timeout=30,
    )


@dataclass
class Project:
    root: Path

    @property
    def name(self) -> str:
        return self.root.name

    @property
    def meta(self) -> dict[str, Any]:
        p = self.root / META / "project.json"
        return json.loads(p.read_text()) if p.exists() else {"main": "main.tex"}

    @property
    def main(self) -> str:
        return str(self.meta.get("main", "main.tex"))

    @property
    def build(self) -> Path:
        return self.root / ".build"

    @property
    def pdf(self) -> Path:
        return self.build / (Path(self.main).stem + ".pdf")

    def path(self, rel: str, must_exist: bool = True) -> Path:
        rel = rel.replace("\\", "/").lstrip("/")
        if not rel or any(part.startswith(".") for part in Path(rel).parts):
            raise ProjectError(f"not a project file: {rel!r}")
        p = (self.root / rel).resolve()
        if self.root.resolve() not in p.parents:
            raise ProjectError(f"outside the project: {rel!r}")
        if must_exist and not p.is_file():
            raise ProjectError(f"no such file: {rel}")
        return p

    def rel(self, p: str | Path) -> str:
        return str(Path(p).resolve().relative_to(self.root.resolve()))

    def files(self) -> list[dict[str, Any]]:
        out = []
        for p in sorted(self.root.rglob("*")):
            r = p.relative_to(self.root)
            if not p.is_file() or any(part.startswith(".") for part in r.parts):
                continue
            ext = p.suffix.lower()
            kind = "text" if ext in TEXT_EXT else "figure" if ext in FIGURE_EXT else "other"
            out.append({"path": str(r), "kind": kind, "size": p.stat().st_size, "main": str(r) == self.main})
        return out

    def read(self, rel: str) -> tuple[str, str]:
        p = self.path(rel)
        if p.suffix.lower() not in TEXT_EXT:
            raise ProjectError(f"not a text file: {rel}")
        text = p.read_text(errors="replace")
        return text, version_of(text)

    def write(self, rel: str, text: str, base: str | None) -> str:
        """Write a text file. base is the version the edit started from: if the
        file has changed since, nothing is written (Conflict). base=None only
        for new files."""
        p = self.path(rel, must_exist=False)
        if p.suffix.lower() not in TEXT_EXT:
            raise ProjectError(f"only text files can be written: {rel}")
        if p.exists():
            current = version_of(p.read_text(errors="replace"))
            if base != current:
                raise Conflict(f"{rel} changed since version {base}; current is {current}")
        elif base is not None:
            raise Conflict(f"{rel} no longer exists")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return version_of(text)

    # ---- versions -------------------------------------------------------------

    def commit(self, message: str) -> str | None:
        if not (self.root / ".git").exists() or not shutil.which("git"):
            return None
        _git(self.root, "add", "-A")
        r = _git(self.root, "commit", "-q", "-m", message)
        if r.returncode != 0:
            return None  # nothing to commit
        return _git(self.root, "rev-parse", "--short", "HEAD").stdout.strip()

    def history(self, n: int = 30) -> list[dict[str, Any]]:
        if not (self.root / ".git").exists():
            return []
        r = _git(self.root, "log", f"-{n}", "--pretty=format:%h%x09%aI%x09%p%x09%s")
        out = []
        for ln in r.stdout.splitlines():
            h, t, parents, msg = (ln.split("\t", 3) + ["", "", "", ""])[:4]
            out.append({"id": h, "time": t, "message": msg, "undoable": bool(parents.strip())})
        return out

    def _commit_id(self, c: str) -> str:
        r = _git(self.root, "rev-parse", "--verify", "--quiet", f"{c}^{{commit}}")
        if r.returncode != 0 or not re.fullmatch(r"[0-9a-fA-F]{4,40}", c):
            raise ProjectError(f"no version {c}")
        return r.stdout.strip()

    def _subject(self, full: str) -> str:
        return _git(self.root, "log", "-1", "--pretty=%s", full).stdout.strip()

    def show(self, c: str) -> dict[str, Any]:
        """What one version changed: its files (lines added and removed) and the diff."""
        full = self._commit_id(c)
        stat = _git(self.root, "show", "--numstat", "--format=", full).stdout
        files = []
        for ln in stat.splitlines():
            parts = ln.split("\t", 2)
            if len(parts) == 3:
                files.append({"path": parts[2], "added": parts[0], "removed": parts[1]})
        diff = _git(self.root, "show", "--format=", "-U3", full).stdout
        parent = _git(self.root, "rev-parse", "--verify", "--quiet", f"{full}^").returncode == 0
        return {
            "id": full[:7],
            "message": self._subject(full),
            "files": files,
            "diff": diff[:200000],
            "undoable": parent,
        }

    def undo(self, c: str) -> str | None:
        """Undo one version's change, keeping everything since (a new commit). Uncommitted
        work is saved first. If later changes touch the same lines, nothing changes."""
        full = self._commit_id(c)
        if _git(self.root, "rev-parse", "--verify", "--quiet", f"{full}^").returncode != 0:
            raise ProjectError("this is where the project began: restore to a later version instead")
        subject = self._subject(full)
        self.commit("Save point before undo")
        r = _git(self.root, "revert", "--no-edit", full)
        if r.returncode != 0:
            _git(self.root, "revert", "--abort")
            raise Conflict(
                "later changes touch the same lines, so this one cannot be undone on its own; "
                "undo those first, or restore the paper to a version before it"
            )
        # undoing an undo puts the change back: say so
        said = f"Redo: {subject[6:]}" if subject.startswith("Undo: ") else f"Undo: {subject}"
        _git(self.root, "commit", "--amend", "-q", "-m", said)
        return _git(self.root, "rev-parse", "--short", "HEAD").stdout.strip()

    def restore(self, c: str) -> tuple[str | None, list[str]]:
        """The paper as it was at a version, as a new commit (itself undoable). Uncommitted
        work is saved first. Returns the new commit and the versions it rolled back."""
        full = self._commit_id(c)
        self.commit("Save point before restore")
        later = _git(self.root, "rev-list", f"{full}..HEAD").stdout.split()
        then = set(_git(self.root, "ls-tree", "-r", "--name-only", full).stdout.splitlines())
        now = set(_git(self.root, "ls-files").stdout.splitlines())
        _git(self.root, "checkout", full, "--", ".")
        for gone in sorted(now - then):
            _git(self.root, "rm", "-q", "--", gone)
        head = self.commit(f"Restore to {full[:7]} ({self._subject(full)[:60]})")
        return head, later

    # ---- annotations and proposals ---------------------------------------------

    def _metafile(self, name: str) -> Path:
        d = self.root / META
        d.mkdir(exist_ok=True)
        return d / name

    def add_annotations(self, anns: list[dict[str, Any]]) -> None:
        with self._metafile("annotations.jsonl").open("a") as f:
            for a in anns:
                f.write(json.dumps({"received": time.time(), **a}) + "\n")

    def proposals(self) -> dict[str, dict[str, Any]]:
        p = self._metafile("proposals.json")
        return json.loads(p.read_text()) if p.exists() else {}

    def save_proposals(self, props: dict[str, dict[str, Any]]) -> None:
        p = self._metafile("proposals.json")
        with self.lock():
            tmp = p.with_suffix(f".{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(props, indent=1))
            tmp.replace(p)

    def lock(self) -> threading.RLock:
        """One lock per project for read-modify-write of proposals: requests and
        background jobs (summaries, repeats, rules, look-overs) all write them."""
        return _LOCKS.setdefault(str(self.root.resolve()), threading.RLock())

    def merge_proposals(self, recs: list[dict[str, Any]]) -> None:
        """Add or replace records against the file as it is now, never a stale copy."""
        if not recs:
            return
        with self.lock():
            props = self.proposals()
            for r in recs:
                props[r["id"]] = r
            self.save_proposals(props)


_LOCKS: dict[str, threading.RLock] = {}


_RENAMED = ((".glossy-tex", META), ("glossy-style.md", "proef-style.md"), ("glossy-context.yaml", "proef-context.yaml"))


def migrate(d: Path) -> bool:
    """Rename a project made by GLOSSY TeX (proef's earlier name) in place; True if anything moved."""
    moved = False
    for old, new in _RENAMED:
        if (d / old).exists() and not (d / new).exists():
            tracked = shutil.which("git") and (d / ".git").exists() and old != ".glossy-tex"
            if tracked and _git(d, "mv", old, new).returncode == 0:
                moved = True
                continue
            (d / old).rename(d / new)
            moved = True
    gi = d / ".gitignore"
    if moved and gi.exists():
        gi.write_text(gi.read_text().replace(".glossy-tex", META))
    if moved and shutil.which("git") and (d / ".git").exists():
        for path in (".gitignore", "proef-style.md", "proef-context.yaml", ".glossy-tex", META):
            _git(d, "add", "-A", "--", path)  # one at a time: a path git does not know is skipped
        _git(d, "commit", "-q", "-m", "Rename GLOSSY TeX project files for proef")
    return moved


class ProjectStore:
    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        for d in self.root.iterdir():
            if d.is_dir() and (d / ".glossy-tex" / "project.json").exists():
                migrate(d)

    def all(self) -> list[dict[str, Any]]:
        out = []
        for d in sorted(self.root.iterdir()):
            if d.is_dir() and (d / META / "project.json").exists():
                pr = Project(d)
                out.append({"name": pr.name, "main": pr.main, "pdf": pr.pdf.exists(), "modified": d.stat().st_mtime})
        return out

    def get(self, name: str) -> Project:
        if not NAME.match(name):
            raise ProjectError(f"bad project name: {name!r}")
        d = self.root / name
        if not (d / META / "project.json").exists():
            raise ProjectError(f"no such project: {name}")
        return Project(d)

    @staticmethod
    def templates() -> list[str]:
        return sorted(p.name for p in TEMPLATES.iterdir() if p.is_dir())

    def create(self, name: str, template: str = "article", source: str | Path | None = None) -> Project:
        """A new project from a template, or a copy of an existing folder of sources."""
        if not NAME.match(name):
            raise ProjectError("names are letters, digits, '.', '_' and '-' (up to 64)")
        d = self.root / name
        if d.exists():
            raise ProjectError(f"{name} already exists")
        src = Path(source).expanduser() if source else TEMPLATES / template
        if not src.is_dir():
            raise ProjectError(f"no such template or folder: {source if source else template}")
        shutil.copytree(src, d, ignore=shutil.ignore_patterns(".git", ".build", META, "*.aux", "*.log", "*.synctex.gz"))
        main = "main.tex" if (d / "main.tex").exists() else next((p.name for p in d.glob("*.tex")), "main.tex")
        (d / META).mkdir()
        (d / META / "project.json").write_text(json.dumps({"main": main, "created": time.time()}, indent=1))
        if not (d / "proef-style.md").exists():
            from .context import DEFAULT_STYLE

            (d / "proef-style.md").write_text(DEFAULT_STYLE)
        if not (d / "proef-context.yaml").exists():
            from .ctxconfig import DEFAULTS, render

            (d / "proef-context.yaml").write_text(render(DEFAULTS))
        (d / ".gitignore").write_text(".build/\n.proef/*\n!.proef/project.json\n")
        if shutil.which("git"):
            _git(d, "init", "-q")
            Project(d).commit(f"Create {name} from {'folder ' + str(src) if source else 'template ' + template}")
        return Project(d)
