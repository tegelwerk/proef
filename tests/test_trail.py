"""The edit trail in Tiled, commit trailers, and GitHub-style push and pull.

The Tiled tests start a temporary Tiled server (or use PROEF_TEST_TILED_URI); they
are skipped when the Tiled server extras are not installed. The remote tests use a
bare repository on disk in place of GitHub.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_rollback import EditLLM, remark

from tegel_proef import projects, trail
from tegel_proef.ids import paper_key
from tegel_proef.projects import ProjectStore
from tegel_proef.server import Settings, create_app


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def tiled_server(tmp_path_factory: pytest.TempPathFactory):
    uri = os.environ.get("PROEF_TEST_TILED_URI")
    if uri:
        yield uri, os.environ.get("PROEF_TEST_TILED_API_KEY")
        return
    if any(importlib.util.find_spec(m) is None for m in ("sqlalchemy", "tiled.server")):
        pytest.skip('Tiled server not installed: pip install "tiled[server]"')
    local = Path(sys.executable).parent / "tiled"
    exe = str(local) if local.exists() else shutil.which("tiled")
    if not exe:
        pytest.skip("tiled command not found")
    port, key = _free_port(), "testsecret"
    work = tmp_path_factory.mktemp("tiled")
    log = open(work / "tiled.log", "w")  # noqa: SIM115
    proc = subprocess.Popen(
        [exe, "serve", "catalog", "--temp", "--api-key", key, "--port", str(port)], cwd=work, stdout=log, stderr=log
    )
    uri = f"http://127.0.0.1:{port}"
    import httpx

    for _ in range(300):
        try:
            if httpx.get(f"{uri}/api/v1/").status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    else:
        proc.kill()
        pytest.fail("Tiled did not start: " + (work / "tiled.log").read_text()[-2000:])
    yield uri, key
    proc.terminate()
    proc.wait(10)
    log.close()


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout


def _app(tmp_path: Path, uri: str | None = None, key: str | None = None) -> TestClient:
    s = Settings(projects=str(tmp_path / "projects"), router=None, tiled_uri=uri, tiled_api_key=key)
    return TestClient(create_app(s, llm=EditLLM()))  # type: ignore[arg-type]


def _edit(c: TestClient, p: projects.Project, text: str, quote: str, uid: str, session: str = "s1") -> dict[str, Any]:
    f = p.root / "sections/anatomy.tex"
    ann = remark(text, "sections/anatomy.tex", f.read_text(), quote, uid)
    ann["stem:utterance"]["session"] = session
    (prop,) = c.post(f"/projects/{p.name}/annotations", json={"annotations": [ann]}).json()["proposals"]
    return c.post(f"/projects/{p.name}/proposals/{prop['id']}/accept").json()


# ---- commit trailers (no Tiled needed) ---------------------------------------------------


def test_accepted_edit_commit_names_its_proposal_and_utterance(tmp_path: Path):
    c = _app(tmp_path)
    c.post("/projects", json={"name": "paper", "template": "article"})
    p = ProjectStore(tmp_path / "projects").get("paper")
    rec = _edit(c, p, "first: say vascular cambium", "thin cambium", "u1")
    body = _git(p.root, "log", "-1", "--format=%B")
    assert body.startswith("Voice edit: first: say vascular cambium")
    assert f"Proef-Proposal: {rec['id']}" in body
    assert "Stem-Utterance: s1/u1" in body
    assert "Proef-Trail:" not in body  # no Tiled configured
    assert rec["utterances"] == ["s1/u1"]
    # the history still shows one line per version
    assert c.get("/projects/paper/history").json()[0]["message"] == "Voice edit: first: say vascular cambium"


def test_commits_use_the_configured_author(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("PROEF_GIT_NAME", "Petrus Zwart")
    monkeypatch.setenv("PROEF_GIT_EMAIL", "phzwart@example.org")
    monkeypatch.setattr(projects, "_IDENT", None)
    c = _app(tmp_path)
    c.post("/projects", json={"name": "paper", "template": "article"})
    p = ProjectStore(tmp_path / "projects").get("paper")
    assert _git(p.root, "log", "-1", "--format=%an <%ae>").strip() == "Petrus Zwart <phzwart@example.org>"
    monkeypatch.setattr(projects, "_IDENT", None)


# ---- the trail in Tiled ------------------------------------------------------------------


def test_remarks_proposals_and_decisions_go_to_tiled(tmp_path: Path, tiled_server):
    uri, key = tiled_server
    c = _app(tmp_path, uri, key)
    try:
        c.post("/projects", json={"name": "paper", "template": "article"})
        p = ProjectStore(tmp_path / "projects").get("paper")
        kept = _edit(c, p, "first: say vascular cambium", "thin cambium", "u1")
        f = p.root / "sections/anatomy.tex"
        ann = remark("second: gloss tyloses", "sections/anatomy.tex", f.read_text(), "tyloses", "u2")
        (dropped,) = c.post("/projects/paper/annotations", json={"annotations": [ann]}).json()["proposals"]
        c.post(f"/projects/paper/proposals/{dropped['id']}/reject")
        t = trail.get()
        assert t is not None and t.flush(60), t.status() if t else None
        assert t.error is None

        from tiled.client import from_uri

        pk = paper_key(p.root)
        assert pk == f"p-{p.paper_id[:16]}"  # the first commit names the paper, not the folder
        node = from_uri(uri, api_key=key)["proef"]["projects"][pk]
        assert node.metadata["proef"]["name"] == "paper" and node.metadata["proef"]["paper_id"] == p.paper_id
        props = node["proposals"]
        assert props[kept["id"]].metadata["proef"]["status"] == "accepted"
        assert props[kept["id"]].metadata["proef"]["commit"] == kept["commit"]
        assert props[dropped["id"]].metadata["proef"]["status"] == "rejected"
        anns = node["annotations"]
        assert {"urn_stem_u1_0", "urn_stem_u2_0"} <= set(anns)
        assert anns["urn_stem_u1_0"].metadata["proef"]["stem:utterance"]["session"] == "s1"
        # the commit points at the proposal's record
        body = _git(p.root, "log", "--format=%B", "-1", kept["commit"])
        assert f"Proef-Trail: {uri}/api/v1/metadata/proef/projects/{pk}/proposals/{kept['id']}" in body
        assert c.get("/config").json()["trail"]["connected"] is True
    finally:
        trail.configure(None)


def test_model_calls_go_to_tiled_with_the_whole_exchange(tmp_path: Path, tiled_server):
    uri, key = tiled_server
    c = _app(tmp_path, uri, key)
    try:
        c.post("/projects", json={"name": "calls", "template": "article"})
        p = ProjectStore(tmp_path / "projects").get("calls")
        _edit(c, p, "first: say vascular cambium", "thin cambium", "u9")
        t = trail.get()
        assert t is not None and t.flush(60) and t.error is None
        from tiled.client import from_uri

        llm = from_uri(uri, api_key=key)["proef"]["projects"][paper_key(p.root)]["llm"]
        assert len(llm) >= 1
        call = next(iter(llm.values()))
        assert call.metadata["proef"]["purpose"]
        import json

        exchange = json.loads(bytes(call["exchange"].read()).decode())
        assert exchange["sent"] and exchange["used"]
    finally:
        trail.configure(None)


def test_work_done_without_tiled_is_synced_at_start(tmp_path: Path, tiled_server):
    uri, key = tiled_server
    c = _app(tmp_path)  # no Tiled: the trail stays in .proef/
    c.post("/projects", json={"name": "offline", "template": "article"})
    p = ProjectStore(tmp_path / "projects").get("offline")
    rec = _edit(c, p, "first: say vascular cambium", "thin cambium", "u3")
    _app(tmp_path, uri, key)  # restarted with Tiled
    try:
        t = trail.get()
        assert t is not None and t.flush(60) and t.error is None
        from tiled.client import from_uri

        node = from_uri(uri, api_key=key)["proef"]["projects"][paper_key(p.root)]
        assert node["proposals"][rec["id"]].metadata["proef"]["status"] == "accepted"
        assert "urn_stem_u3_0" in node["annotations"]
    finally:
        trail.configure(None)


def test_tiled_down_never_breaks_an_edit(tmp_path: Path):
    c = _app(tmp_path, f"http://127.0.0.1:{_free_port()}", "nope")
    try:
        c.post("/projects", json={"name": "paper", "template": "article"})
        p = ProjectStore(tmp_path / "projects").get("paper")
        rec = _edit(c, p, "first: say vascular cambium", "thin cambium", "u1")
        assert rec["status"] == "accepted"
        t = trail.get()
        assert t is not None
        t.flush(30)
        assert t.status()["connected"] is False and t.status()["error"]
    finally:
        trail.configure(None)


# ---- GitHub: clone, push, pull (a bare repository stands in for GitHub) ---------------------


@pytest.fixture()
def github(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A bare repository holding a paper, as GitHub would."""
    monkeypatch.setattr(projects, "check_url", lambda url: None)  # local paths stand in for https
    seed = tmp_path / "seed"
    shutil.copytree(Path(projects.TEMPLATES) / "article", seed)
    _git(seed, "init", "-q", "-b", "main")
    _git(seed, "add", "-A")
    _git(seed, "-c", "user.name=co", "-c", "user.email=co@x", "commit", "-q", "-m", "Paper")
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(seed), str(bare)], check=True)
    return bare


def _colleague_commit(bare: Path, tmp: Path, path: str, old: str, new: str) -> None:
    w = tmp / f"colleague-{time.time_ns()}"
    subprocess.run(["git", "clone", "-q", str(bare), str(w)], check=True)
    f = w / path
    f.write_text(f.read_text().replace(old, new, 1))
    _git(w, "-c", "user.name=co", "-c", "user.email=co@x", "commit", "-q", "-am", "Colleague's change")
    _git(w, "push", "-q", "origin", "HEAD")


def test_clone_leaves_the_repository_files_alone(tmp_path: Path, github: Path):
    c = _app(tmp_path)
    r = c.post("/projects/clone", json={"url": str(github), "name": "shared"})
    assert r.status_code == 200, r.text
    assert r.json()["main"] == "main.tex"
    root = tmp_path / "projects" / "shared"
    assert _git(root, "status", "--porcelain") == ""  # .proef/ is excluded, not committed
    assert ".proef/" in (root / ".git/info/exclude").read_text()
    assert not (root / "proef-style.md").exists()
    st = c.get("/projects/shared/remote").json()
    assert st["url"] == str(github) and st["branch"] == "main" and st["ahead"] == 0 and st["behind"] == 0


def test_push_sends_accepted_edits(tmp_path: Path, github: Path):
    c = _app(tmp_path)
    c.post("/projects/clone", json={"url": str(github), "name": "shared"})
    p = ProjectStore(tmp_path / "projects").get("shared")
    rec = _edit(c, p, "first: say vascular cambium", "thin cambium", "u1")
    assert c.get("/projects/shared/remote").json()["ahead"] == 1
    out = c.post("/projects/shared/push").json()
    assert out["ahead"] == 0
    log = subprocess.run(["git", "log", "-1", "--format=%B"], cwd=github, capture_output=True, text=True).stdout
    assert f"Proef-Proposal: {rec['id']}" in log
    files = subprocess.run(["git", "ls-tree", "-r", "--name-only", "HEAD"], cwd=github, capture_output=True, text=True)
    assert not any(f.startswith((".proef", ".build")) for f in files.stdout.split())


def test_pull_merges_a_colleagues_change_and_keeps_commit_ids(tmp_path: Path, github: Path):
    c = _app(tmp_path)
    c.post("/projects/clone", json={"url": str(github), "name": "shared"})
    p = ProjectStore(tmp_path / "projects").get("shared")
    rec = _edit(c, p, "first: say vascular cambium", "thin cambium", "u1")
    _colleague_commit(github, tmp_path, "sections/anatomy.tex", "tyloses", "tyloses (gums)")
    # pushing first is refused: the remote moved on
    r = c.post("/projects/shared/push")
    assert r.status_code == 409 and "pull first" in r.json()["detail"]
    out = c.post("/projects/shared/pull").json()
    assert out["pulled"] == 2  # the colleague's commit and the merge
    text = (p.root / "sections/anatomy.tex").read_text()
    assert "vascular cambium" in text and "tyloses (gums)" in text
    # the accepted edit's commit is still in the history under the same id (merge, not rebase)
    assert _git(p.root, "cat-file", "-t", rec["commit"]).strip() == "commit"
    assert c.post("/projects/shared/push").json()["ahead"] == 0


def test_pull_with_a_clash_changes_nothing(tmp_path: Path, github: Path):
    c = _app(tmp_path)
    c.post("/projects/clone", json={"url": str(github), "name": "shared"})
    p = ProjectStore(tmp_path / "projects").get("shared")
    _edit(c, p, "first: say vascular cambium", "thin cambium", "u1")
    head = _git(p.root, "rev-parse", "HEAD")
    _colleague_commit(github, tmp_path, "sections/anatomy.tex", "thin cambium", "narrow cambium")
    r = c.post("/projects/shared/pull")
    assert r.status_code == 409 and "sections/anatomy.tex" in r.json()["detail"]
    assert _git(p.root, "rev-parse", "HEAD") == head
    assert _git(p.root, "status", "--porcelain") == ""


def test_link_a_local_project_and_push_it(tmp_path: Path, github: Path):
    empty = tmp_path / "empty.git"
    subprocess.run(["git", "init", "-q", "--bare", str(empty)], check=True)
    c = _app(tmp_path)
    c.post("/projects", json={"name": "mine", "template": "article"})
    assert c.get("/projects/mine/remote").json()["url"] is None
    assert c.post("/projects/mine/push").status_code == 400
    assert c.put("/projects/mine/remote", json={"url": str(empty)}).json()["ahead"] is None
    out = c.post("/projects/mine/push").json()
    assert out["ahead"] == 0


@pytest.mark.parametrize(
    "url", ["/tmp/x", "file:///tmp/x", "ext::sh -c touch% /tmp/pwned", "--upload-pack=touch /tmp/x", "http://x/y"]
)
def test_only_https_and_ssh_addresses(tmp_path: Path, url: str):
    c = _app(tmp_path)
    r = c.post("/projects/clone", json={"url": url})
    assert r.status_code == 400 and "https://" in r.json()["detail"]


def test_https_and_ssh_addresses_pass(tmp_path: Path):
    for url in ("https://github.com/tegelwerk/proef.git", "git@github.com:tegelwerk/proef.git", "ssh://git@x/y"):
        projects.check_url(url)
    assert projects._shown("https://user:tok@github.com/a/b.git") == "https://github.com/a/b.git"


def test_the_paper_keeps_its_id_when_cloned_or_renamed(tmp_path: Path, github: Path):
    """Two clones of one paper, under different folder names, share one id."""
    c = _app(tmp_path)
    c.post("/projects/clone", json={"url": str(github), "name": "here"})
    c.post("/projects/clone", json={"url": str(github), "name": "there"})
    store = ProjectStore(tmp_path / "projects")
    a, b = store.get("here"), store.get("there")
    assert a.paper_id and a.paper_id == b.paper_id == _git(github, "rev-list", "--max-parents=0", "HEAD").strip()
    assert paper_key(a.root) == paper_key(b.root)
    # stored, so it stays even if the history is later rewritten
    assert json.loads((a.root / ".proef/project.json").read_text())["paper_id"] == a.paper_id
