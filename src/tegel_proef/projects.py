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

import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import trail

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
TEXT_EXT = {".tex", ".bib", ".sty", ".cls", ".bst", ".bbx", ".cbx", ".txt", ".md", ".cfg", ".def"}
FIGURE_EXT = {".png", ".jpg", ".jpeg", ".pdf", ".eps", ".svg"}
TEMPLATES = Path(__file__).parent / "templates"
META = ".proef"


class ProjectError(ValueError):
    """Bad name, bad path, missing file: a 4xx for the caller."""


class Conflict(RuntimeError):
    """The file changed since the version the caller started from."""


class NumbersUnconfirmed(Conflict):
    """A change adds, removes or alters numbers the author has not confirmed."""


def version_of(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _identity() -> list[str]:
    """Commits carry the author's own name when git knows it (PROEF_GIT_NAME and
    PROEF_GIT_EMAIL, else the user's git config); "proef editor" only as a fallback."""
    global _IDENT
    if _IDENT is None:
        out: list[str] = []
        wanted = (("user.name", "PROEF_GIT_NAME", "proef editor"), ("user.email", "PROEF_GIT_EMAIL", "proef@localhost"))
        for key, env, fallback in wanted:
            v = os.environ.get(env, "").strip()
            if not v and shutil.which("git"):
                r = subprocess.run(["git", "config", "--get", key], capture_output=True, text=True, timeout=10)
                v = r.stdout.strip() if r.returncode == 0 else ""
                if v:
                    continue  # git has it: let git use it (a project's own config may override)
            out += ["-c", f"{key}={v or fallback}"]
        _IDENT = out
    return _IDENT


_IDENT: list[str] | None = None


def _git(
    root: Path, *args: str, check: bool = False, timeout: float = 30, input_text: str | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *_identity(), *args],
        cwd=root,
        capture_output=True,
        text=True,
        errors="replace",  # a file git takes for text may not be UTF-8 (an image, a Latin-1 .bib)
        input=input_text,
        check=check,
        timeout=timeout,
        # a remote that wants a password fails at once instead of waiting for a prompt nobody sees
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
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
    def paper_id(self) -> str | None:
        """The repository's first commit: the paper's identity across clones (ids.py)."""
        from .ids import paper_id

        return paper_id(self.root)

    @property
    def alias(self) -> str:
        """A short name for the header ("JAC geometry"); empty when none is set."""
        return str(self.meta.get("alias", "") or "")

    def set_alias(self, alias: str) -> str:
        alias = " ".join(alias.split())
        if len(alias) > 32:
            raise ProjectError("a short name is up to 32 characters")
        f = self.root / META / "project.json"
        meta = {**self.meta}
        if alias:
            meta["alias"] = alias
        else:
            meta.pop("alias", None)
        f.parent.mkdir(exist_ok=True)
        f.write_text(json.dumps(meta, indent=1))
        return alias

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

    def commit(self, message: str, trailers: list[tuple[str, str]] | None = None) -> str | None:
        """Commit everything; trailers ("Proef-Proposal", id) go at the end of the message."""
        if not (self.root / ".git").exists() or not shutil.which("git"):
            return None
        _git(self.root, "add", "-A")
        extra = ["-m", "\n".join(f"{k}: {v}" for k, v in trailers)] if trailers else []
        r = _git(self.root, "commit", "-q", "-m", message, *extra)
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

    # ---- remote (GitHub or any git server) ---------------------------------------------
    #
    # Only the paper goes to the remote: .build/ and .proef/ never leave this machine
    # (the edit trail goes to Tiled instead). Pulls merge rather than rebase, so the
    # commits named in the trail keep their ids.

    def remote(self, fetch: bool = False) -> dict[str, Any]:
        """The remote, the branch, and how far this copy is ahead of and behind it."""
        if not (self.root / ".git").exists():
            return {"url": None}
        r = _git(self.root, "remote", "get-url", "origin")
        url = r.stdout.strip() if r.returncode == 0 else None
        branch = _git(self.root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        out: dict[str, Any] = {"url": _shown(url) if url else None, "branch": branch}
        if not url:
            return out
        if fetch:
            f = _git(self.root, "fetch", "-q", "origin", timeout=REMOTE_TIMEOUT)
            if f.returncode != 0:
                out["error"] = _remote_error(f.stderr)
        up = _git(self.root, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}")
        if up.returncode == 0:
            c = _git(self.root, "rev-list", "--left-right", "--count", f"HEAD...origin/{branch}").stdout.split()
            out["ahead"], out["behind"] = (int(c[0]), int(c[1])) if len(c) == 2 else (None, None)
        else:
            out["ahead"], out["behind"] = None, None  # nothing pushed yet
        out["unsaved"] = bool(_git(self.root, "status", "--porcelain").stdout.strip())
        return out

    def set_remote(self, url: str) -> dict[str, Any]:
        check_url(url)
        has = _git(self.root, "remote", "get-url", "origin").returncode == 0
        r = _git(self.root, "remote", "set-url" if has else "add", "origin", url)
        if r.returncode != 0:
            raise ProjectError(r.stderr.strip() or "could not set the remote")
        trail.sync_project(self.root)
        return self.remote()

    def push(self) -> dict[str, Any]:
        """Save point for uncommitted work, then push this branch (setting its upstream)."""
        if _git(self.root, "remote", "get-url", "origin").returncode != 0:
            raise ProjectError("no remote yet: give the GitHub repository's address first")
        self.commit("Save point before push")
        branch = _git(self.root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        r = _git(self.root, "push", "-u", "origin", f"HEAD:refs/heads/{branch}", timeout=REMOTE_TIMEOUT)
        if r.returncode != 0:
            if "rejected" in r.stderr or "fetch first" in r.stderr or "non-fast-forward" in r.stderr:
                raise Conflict("the remote has changes this copy does not have: pull first, then push")
            raise ProjectError(_remote_error(r.stderr))
        return self.remote()

    def pull(self) -> dict[str, Any]:
        """Save point for uncommitted work, then merge the remote's changes in. If they
        clash with changes here, nothing changes and the clash is reported."""
        if _git(self.root, "remote", "get-url", "origin").returncode != 0:
            raise ProjectError("no remote yet: give the GitHub repository's address first")
        self.commit("Save point before pull")
        branch = _git(self.root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        f = _git(self.root, "fetch", "-q", "origin", timeout=REMOTE_TIMEOUT)
        if f.returncode != 0:
            raise ProjectError(_remote_error(f.stderr))
        if _git(self.root, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}").returncode != 0:
            return {**self.remote(), "pulled": 0}
        before = _git(self.root, "rev-parse", "HEAD").stdout.strip()
        said = f"Merge changes from {branch} on the remote"
        m = _git(self.root, "merge", "--no-edit", "-m", said, f"origin/{branch}")
        if m.returncode != 0:
            clash = _git(self.root, "diff", "--name-only", "--diff-filter=U").stdout.split()
            _git(self.root, "merge", "--abort")
            raise Conflict(
                "the remote changed the same lines as edits here"
                + (f" ({', '.join(clash)})" if clash else "")
                + ": nothing was changed. Resolve it with git in the project folder,"
                " or undo the clashing edit here and pull again."
            )
        pulled = int(_git(self.root, "rev-list", "--count", f"{before}..HEAD").stdout.strip() or 0)
        out = {**self.remote(), "pulled": pulled, "digest": None}
        if pulled:
            from . import digest  # what came in, summarised; nothing is gated

            after = _git(self.root, "rev-parse", "HEAD").stdout.strip()
            d = digest.make(self, before, after, "pull")
            if d:
                out["digest"] = {"id": d["id"], "counts": d["counts"], "authors": d["authors"]}
        return out

    # ---- annotations and proposals ---------------------------------------------

    def _metafile(self, name: str) -> Path:
        d = self.root / META
        d.mkdir(exist_ok=True)
        return d / name

    def add_annotations(self, anns: list[dict[str, Any]]) -> None:
        recs = [{"received": time.time(), **a} for a in anns]
        with self._metafile("annotations.jsonl").open("a") as f:
            for r in recs:
                f.write(json.dumps(r) + "\n")
        trail.put(self.root, "annotations", recs)

    def proposals(self) -> dict[str, dict[str, Any]]:
        p = self._metafile("proposals.json")
        return json.loads(p.read_text()) if p.exists() else {}

    def save_proposals(self, props: dict[str, dict[str, Any]]) -> None:
        p = self._metafile("proposals.json")
        with self.lock():
            tmp = p.with_suffix(f".{threading.get_ident()}.tmp")
            text = json.dumps(props, indent=1)
            tmp.write_text(text)
            tmp.replace(p)
        if trail.get() is not None:  # a copy: callers go on changing their records
            trail.put(self.root, "proposals", list(json.loads(text).values()))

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

REMOTE_TIMEOUT = 600  # a first clone or push of a paper with figures can take a while
_URL = re.compile(r"^(https://[^\s]+|ssh://[^\s]+|[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+:[^\s]+)$")


def check_url(url: str) -> None:
    """https:// or ssh addresses only: no local paths, file:// or git's helper transports."""
    if not _URL.match(url.strip()) or url.strip().startswith("-"):
        raise ProjectError("give an https:// or ssh address (git@github.com:owner/repo.git)")


def _shown(url: str) -> str:
    """The address without any token written into it."""
    return re.sub(r"^(https?://)[^/@]+@", r"\1", url)


def _remote_error(stderr: str) -> str:
    s = stderr.strip()
    if "could not read Username" in s or "Authentication failed" in s or "Permission denied" in s:
        return (
            "the remote refused this machine's credentials: sign in once with `gh auth login` "
            "(or set up an SSH key) on the machine running proef, then try again"
        )
    if "not found" in s.lower() or "does not exist" in s:
        return "no such repository, or this machine's GitHub account cannot see it"
    return s.splitlines()[-1] if s else "git failed"


def _find_main(d: Path) -> str:
    if (d / "main.tex").is_file():
        return "main.tex"
    for p in sorted(d.rglob("*.tex"), key=lambda p: (len(p.parts), str(p))):
        if any(part.startswith(".") for part in p.relative_to(d).parts):
            continue
        with contextlib.suppress(OSError):
            if "\\documentclass" in p.read_text(errors="replace")[:5000]:
                return str(p.relative_to(d))
    return "main.tex"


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
                out.append(
                    {
                        "name": pr.name,
                        "alias": pr.alias,
                        "main": pr.main,
                        "pdf": pr.pdf.exists(),
                        "modified": d.stat().st_mtime,
                    }  # fmt: skip
                )
        return out

    def get(self, name: str) -> Project:
        if not NAME.match(name):
            raise ProjectError(f"bad project name: {name!r}")
        d = self.root / name
        if not (d / META / "project.json").exists():
            raise ProjectError(f"no such project: {name}")
        return Project(d)

    def clone(self, url: str, name: str | None = None, main: str | None = None) -> Project:
        """A project from a git repository (GitHub, or an Overleaf project's git address).
        The paper's own files are left as they are: proef keeps its build output and
        notes out of the repository through .git/info/exclude, not its .gitignore."""
        url = url.strip()
        check_url(url)
        name = (name or "").strip() or re.sub(r"\.git$", "", url.rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1])
        if not NAME.match(name):
            raise ProjectError("names are letters, digits, '.', '_' and '-' (up to 64)")
        d = self.root / name
        if d.exists():
            raise ProjectError(f"{name} already exists")
        r = _git(self.root, "clone", "-q", "--", url, name, timeout=REMOTE_TIMEOUT)
        if r.returncode != 0:
            shutil.rmtree(d, ignore_errors=True)
            raise ProjectError(_remote_error(r.stderr))
        if main:
            Project(d).path(main)  # must be a file in the repository
        (d / META).mkdir(exist_ok=True)
        (d / META / "project.json").write_text(
            json.dumps({"main": main or _find_main(d), "created": time.time(), "cloned_from": _shown(url)}, indent=1)
        )
        ex = d / ".git" / "info" / "exclude"
        ex.parent.mkdir(parents=True, exist_ok=True)
        with ex.open("a") as fh:
            fh.write("\n# proef: build output and the editor's own notes stay on this machine\n.build/\n.proef/\n")
        trail.sync_project(d)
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
