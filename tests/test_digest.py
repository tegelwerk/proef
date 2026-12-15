"""Changes on main: coworkers (Overleaf, by hand) push straight to main; nothing is gated,
and a pull leaves a digest of what came in."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

from test_trail import _app, _git, github  # noqa: F401  (github is a fixture)

from tegel_proef import provenance as pv
from tegel_proef.projects import ProjectStore


def _overleaf_push(bare: Path, tmp: Path) -> None:
    """What Overleaf's GitHub sync does: commits from a coworker straight to main."""
    w = tmp / f"overleaf-{time.time_ns()}"
    subprocess.run(["git", "clone", "-q", str(bare), str(w)], check=True)
    f = w / "sections/anatomy.tex"
    f.write_text(f.read_text() + "\nThe error is 0.054 in one dimension.\n")
    _git(w, "-c", "user.name=Ada Coworker", "-c", "user.email=ada@x", "commit", "-q", "-am", "Update on Overleaf.")
    f.write_text(f.read_text().replace("0.054", "0.048").replace("tyloses", "tyloses (gums)", 1))
    (w / "figures").mkdir(exist_ok=True)
    (w / "figures" / "new.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    _git(w, "add", "-A")
    _git(w, "-c", "user.name=Ada Coworker", "-c", "user.email=ada@x", "commit", "-q", "-m", "Update on Overleaf.")
    _git(w, "push", "-q", "origin", "HEAD")


def test_a_pull_leaves_a_digest_of_what_came_in(tmp_path: Path, github: Path):  # noqa: F811
    c = _app(tmp_path)
    c.post("/projects/clone", json={"url": str(github), "name": "shared"})
    p = ProjectStore(tmp_path / "projects").get("shared")
    _overleaf_push(github, tmp_path)
    out = c.post("/projects/shared/pull").json()
    assert out["pulled"] == 2 and out["digest"]["counts"] == {"commits": 2, "outside": 2, "files": 2}
    assert out["digest"]["authors"] == ["Ada Coworker <ada@x>"]
    did = out["digest"]["id"]
    lst = c.get("/projects/shared/digests").json()
    assert lst["unread"] == 1 and lst["digests"][0]["id"] == did and lst["digests"][0]["numbers_clean"] is False
    d = c.get(f"/projects/shared/digests/{did}").json()
    first, second = d["commits"]
    assert first["via"] == second["via"] == "outside"
    assert [x["value"] for x in first["numbers"]["added"]] == ["0.054"]
    assert {f["path"]: f["image"] for f in second["changes"]} == {
        "sections/anatomy.tex": False,
        "figures/new.png": True,
    }
    # the ledger across the pull: one number arrived
    assert [e["value"] for e in d["numbers"]["added"]] == ["0.048"] and not d["numbers"]["lost"]
    # a summary on request, by the model; then read
    s = c.post(f"/projects/shared/digests/{did}/summary").json()
    assert s["summary"]["text"]
    r = c.post(f"/projects/shared/digests/{did}/read").json()
    assert r["read"]["by"] and c.get("/projects/shared/digests").json()["unread"] == 0
    # provenance names the digest for the commits made outside proef
    b = pv.build(p)
    gaps = [g for g in b["gaps"] if g["subject"] == "Update on Overleaf."]
    assert len(gaps) == 2 and all(g["digest"]["digest"] == did and "read by" in g["why"] for g in gaps)


def test_a_digest_between_any_two_versions_and_nothing_is_gated(tmp_path: Path, github: Path):  # noqa: F811
    c = _app(tmp_path)
    c.post("/projects/clone", json={"url": str(github), "name": "shared"})
    p = ProjectStore(tmp_path / "projects").get("shared")
    start = _git(p.root, "rev-parse", "HEAD").strip()
    _overleaf_push(github, tmp_path)
    c.post("/projects/shared/pull")
    # main took everything: nothing waits for anyone
    assert "0.048" in (p.root / "sections/anatomy.tex").read_text()
    d = c.post("/projects/shared/digests", json={"since": start}).json()
    assert d["why"] == "asked" and d["counts"]["commits"] == 2
    head = _git(p.root, "rev-parse", "HEAD").strip()
    assert c.post("/projects/shared/digests", json={"since": head}).status_code == 400  # nothing between
    assert c.post("/projects/shared/digests", json={"since": "HEAD~1"}).status_code == 404  # versions by id
    assert c.get("/projects/shared/digests/nope").status_code == 400
