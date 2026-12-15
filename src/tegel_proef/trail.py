"""The edit trail in Tiled: what was said, what was proposed, what was decided.

The paper lives in git (and on GitHub, when the project has a remote). Everything
else about how it changed goes to the Tiled server that stem already writes its
sessions, audio and transcripts to:

    <root>/                          container, spec "proef-root"
      projects/
        <paper>/                     container, spec "proef-project", keyed p-<first 16 hex
                                     of the repository's first commit> (ids.py), so
                                     clones and renamed folders meet; metadata["proef"]:
                                     name, paper_id, main file, git remote
          annotations/<key>          one spoken or typed remark as stem sent it
          proposals/<id>             one proposal; its metadata is updated as it is
                                     accepted, rejected or undone, and holds the commit
          llm/<id>                   one model call: a summary in metadata, the whole
                                     exchange as JSON bytes in the array "exchange"
          passes/<id>                one whole-paper pass: prompt, model, the Markdown
                                     report and which action items are done
          reviews/<id>               one outside session's review branch: meta, report,
                                     findings, receipts with their checks, transcript,
                                     and the author's decision on each change

Each accepted edit's commit names its proposal, the stem utterances behind it and
this record's URI in git trailers (Proef-Proposal, Stem-Utterance, Proef-Trail), so
from any line of the paper there is a way back to what was said.

The files in ``.proef/`` stay as the editor's working copy: the editor reads them
on every request, and a Tiled lookup is an HTTP request. Writing to Tiled happens in
a background thread and never slows or breaks an edit. If Tiled is down the writes
wait; at start-up, and whenever a write failed, the local files are synced again, so
nothing is lost. Inbox material, summaries and rule state stay on this machine only.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import queue
import re
import threading
import time
from pathlib import Path
from typing import Any

from .ids import paper_id, paper_key

ROOT_SPEC = "proef-root"
PROJECT_SPEC = "proef-project"
SPECS = {
    "annotations": "proef-annotation",
    "proposals": "proef-proposal",
    "llm": "proef-llm-call",
    "passes": "proef-pass",  # whole-paper passes: the prompt, the report, the action items ticked
    "reviews": "proef-review",  # outside sessions: meta, findings, receipts and checks, transcript, decisions
    "digests": "proef-digest",  # changes that arrived on main from elsewhere, summarised, and who read them
}
KINDS = tuple(SPECS)
RETRY_S = 30.0


def key_of(s: str) -> str:
    """A Tiled key for an id: annotation ids are URNs (``urn:stem:<utt>:0``)."""
    return re.sub(r"[^A-Za-z0-9_.-]", "_", str(s))[:120] or "_"


def _plain(x: Any) -> Any:
    return json.loads(json.dumps(x, default=str))


def _hash(x: Any) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()[:16]


class Trail:
    """Writes trail records to a writable Tiled server from one background thread."""

    def __init__(self, uri: str, api_key: str | None = None, root: str = "proef", client: Any = None):
        self.uri = uri.rstrip("/")
        self.api_key = api_key
        self.root_key = root
        self._client = client  # tests pass an in-process client
        self._own_client = client is None
        self._projects: Any = None
        self._nodes: dict[tuple[str, ...], Any] = {}
        self._seen: dict[tuple[str, str], dict[str, str]] = {}  # (project, kind) -> key -> hash
        self._q: queue.Queue[tuple[str, Any] | None] = queue.Queue()
        self._resync: set[str] = set()
        self._resync_paths: dict[str, Path] = {}
        self.written = 0
        self.error: str | None = None
        self.connected = False
        self._idle = threading.Event()
        self._idle.set()
        self._thread = threading.Thread(target=self._run, name="proef-trail", daemon=True)
        self._thread.start()

    # ---- public ------------------------------------------------------------------

    def put(self, project: Path, kind: str, records: list[dict[str, Any]]) -> None:
        """Queue records of one kind; each has an "id". Never raises."""
        if records:
            self._idle.clear()
            self._q.put(("put", (Path(project), kind, records)))

    def sync(self, project: Path) -> None:
        """Queue everything in a project's local files (start-up, after a failure)."""
        self._idle.clear()
        self._q.put(("sync", Path(project)))

    def project_uri(self, root: Path) -> str:
        return f"{self.uri}/api/v1/metadata/{self.root_key}/projects/{key_of(paper_key(Path(root)))}"

    def record_uri(self, root: Path, kind: str, rid: str) -> str:
        return f"{self.project_uri(root)}/{kind}/{key_of(rid)}"

    def status(self) -> dict[str, Any]:
        return {
            "uri": f"{self.uri}/api/v1/metadata/{self.root_key}",
            "connected": self.connected,
            "written": self.written,
            "waiting": self._q.qsize(),
            "error": self.error,
        }

    def flush(self, timeout: float = 30.0) -> bool:
        """Wait until everything queued so far is written (tests, shutdown)."""
        end = time.time() + timeout
        while time.time() < end:
            if self._q.empty() and self._idle.wait(0.05) and self._q.empty():
                return True
            time.sleep(0.02)
        return False

    # ---- worker --------------------------------------------------------------------

    def _run(self) -> None:
        last_try = 0.0
        try:  # connect now, so the status says whether Tiled answers before anything is written
            self._connect()
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"[:300]
            self._projects = None
            if self._own_client:
                self._client = None
        while True:
            try:
                item = self._q.get(timeout=RETRY_S)
            except queue.Empty:
                item = None
            if item is None:
                if self._resync and time.time() - last_try >= RETRY_S:
                    for name in list(self._resync):
                        self._q.put(("sync", self._resync_paths[name]))
                    self._resync.clear()
                if self._q.empty():
                    self._idle.set()
                continue
            what, arg = item
            root = arg if what == "sync" else arg[0]
            try:
                if what == "sync":
                    self._sync(arg)
                else:
                    self._put(*arg)
                self.error = None
            except Exception as e:  # Tiled down, a bad record: try the whole project again later
                last_try = time.time()
                self.connected = False
                self.error = f"{type(e).__name__}: {e}"[:300]
                self._resync.add(root.name)
                self._resync_paths[root.name] = root
                if self._own_client:
                    self._client = None  # connect afresh next time
                self._projects, self._nodes = None, {}
                self._seen = {k: v for k, v in self._seen.items() if k[0] != root.name}
            finally:
                if self._q.empty():
                    self._idle.set()

    def _connect(self) -> Any:
        if self._projects is not None:
            return self._projects
        if self._client is None:
            from tiled.client import from_uri

            self._client = from_uri(self.uri, api_key=self.api_key)
        c = self._client
        if self.root_key in c:
            root = c[self.root_key]
        else:
            root = c.create_container(self.root_key, metadata={"proef": {"kind": "root"}}, specs=[ROOT_SPEC])
        if "projects" not in root:
            root.create_container("projects", metadata={"proef": {"kind": "projects"}})
        self._projects = root["projects"]
        self.connected = True
        return self._projects

    def _project_node(self, root: Path) -> Any:
        k = ("p", root.name)
        if k in self._nodes:
            return self._nodes[k]
        projects = self._connect()
        meta = {"proef": _plain(_project_meta(root))}
        key = key_of(paper_key(root))
        if key in projects:
            node = projects[key]
            if _plain(node.metadata.get("proef")) != meta["proef"]:
                node.update_metadata(metadata=meta)
        else:
            node = projects.create_container(key, metadata=meta, specs=[PROJECT_SPEC])
        for kind in KINDS:
            if kind not in node:
                node.create_container(kind, metadata={"proef": {"kind": kind}})
        self._nodes[k] = node
        return node

    def _container(self, root: Path, kind: str) -> tuple[Any, dict[str, str]]:
        k = ("c", root.name, kind)
        seen_key = (root.name, kind)
        if k in self._nodes and seen_key in self._seen:
            return self._nodes[k], self._seen[seen_key]
        node = self._project_node(root)[kind]
        seen: dict[str, str] = {}
        for key, child in node.items():  # one paged listing: what is there already
            seen[key] = str((child.metadata or {}).get("proef_hash", ""))
        self._nodes[k] = node
        self._seen[seen_key] = seen
        return node, seen

    def _put(self, root: Path, kind: str, records: list[dict[str, Any]]) -> None:
        node, seen = self._container(root, kind)
        for rec in records:
            rid = rec.get("id")
            if not rid:
                continue
            key = key_of(rid)
            if kind == "llm":
                meta_rec, blob = _llm_summary(rec), json.dumps(rec, default=str).encode()
            else:
                meta_rec, blob = _plain(rec), None
            h = _hash(meta_rec)
            if seen.get(key) == h:
                continue
            meta = {"proef": meta_rec, "proef_hash": h}
            if key in seen:
                node[key].update_metadata(metadata=meta)
            else:
                child = node.create_container(key, metadata=meta, specs=[SPECS[kind]])
                if blob is not None:
                    import numpy as np

                    arr = np.frombuffer(blob, dtype=np.uint8)
                    child.write_array(arr, key="exchange", metadata={"mime": "application/json"})
            seen[key] = h
            self.written += 1

    def _sync(self, root: Path) -> None:
        self._nodes.pop(("p", root.name), None)  # project metadata (remote, main) may have changed
        for kind in KINDS:
            recs = _local(root, kind)
            for i in range(0, len(recs), 200):
                self._put(root, kind, recs[i : i + 200])


# ---- reading a project's local files ------------------------------------------------


def _project_meta(root: Path) -> dict[str, Any]:
    import subprocess

    meta: dict[str, Any] = {"name": root.name, "paper_id": paper_id(root)}
    pj = root / ".proef" / "project.json"
    with contextlib.suppress(Exception):
        meta["main"] = json.loads(pj.read_text()).get("main", "main.tex")
    with contextlib.suppress(Exception):
        r = subprocess.run(["git", "remote", "get-url", "origin"], cwd=root, capture_output=True, text=True, timeout=10)
        if r.returncode == 0 and r.stdout.strip():
            meta["remote"] = _strip_credentials(r.stdout.strip())
    return meta


def _strip_credentials(url: str) -> str:
    """https://user:token@github.com/... -> https://github.com/..."""
    return re.sub(r"^(https?://)[^/@]+@", r"\1", url)


def _local(root: Path, kind: str) -> list[dict[str, Any]]:
    d = root / ".proef"
    if kind == "proposals":
        with contextlib.suppress(Exception):
            return list(json.loads((d / "proposals.json").read_text()).values())
        return []
    if kind == "reviews":
        from . import reviews as rv
        from .projects import Project

        out_r: list[dict[str, Any]] = []
        for f in sorted((d / "reviews").glob("*.json")):
            with contextlib.suppress(Exception):
                r = rv.get(Project(root), f.stem)
                rec = {k: v for k, v in r.items() if k != "commits"}
                rec["commits"] = [{k: v for k, v in c.items() if k != "diff"} for c in r["commits"]]
                out_r.append(rec)
        return out_r
    if kind == "digests":
        out_d: list[dict[str, Any]] = []
        for f in sorted((d / "digests").glob("*.json")):
            with contextlib.suppress(Exception):
                rec = json.loads(f.read_text())
                rec["commits"] = [{k: v for k, v in c.items() if k != "diff"} for c in rec.get("commits", [])]
                out_d.append(rec)
        return out_d
    if kind == "passes":
        out: list[dict[str, Any]] = []
        for f in sorted((d / "passes").glob("*.json")):
            with contextlib.suppress(Exception):
                rec = json.loads(f.read_text())
                md = f.with_suffix(".md")
                if md.is_file():
                    rec["report"] = md.read_text(errors="replace")
                out.append(rec)
        return out
    name = {"annotations": "annotations.jsonl", "llm": "llm-log.jsonl"}[kind]
    out = []
    with contextlib.suppress(FileNotFoundError):
        for ln in (d / name).read_text().splitlines():
            with contextlib.suppress(ValueError):
                out.append(json.loads(ln))
    return out


def _llm_summary(e: dict[str, Any]) -> dict[str, Any]:
    from . import llmlog

    try:
        s = llmlog.summary(e)
    except Exception:
        s = {"id": e.get("id"), "time": e.get("time")}
    return _plain({**s, "served_by": e.get("served_by"), "usage": e.get("usage")})


# ---- the process-wide trail ------------------------------------------------------------

_trail: Trail | None = None


def configure(t: Trail | None) -> None:
    global _trail
    _trail = t


def get() -> Trail | None:
    return _trail


def put(root: Path, kind: str, records: list[dict[str, Any]]) -> None:
    if _trail is not None:
        with contextlib.suppress(Exception):
            _trail.put(root, kind, records)


def sync_project(root: Path) -> None:
    if _trail is not None:
        with contextlib.suppress(Exception):
            _trail.sync(root)


def record_uri(root: Path, kind: str, rid: str) -> str | None:
    return _trail.record_uri(root, kind, rid) if _trail is not None else None


def status() -> dict[str, Any] | None:
    return _trail.status() if _trail is not None else None
