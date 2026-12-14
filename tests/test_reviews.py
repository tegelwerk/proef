"""Incoming reviews: a branch from an outside session, checked, taken or left, finished."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_rollback import EditLLM

from tegel_proef.projects import ProjectStore
from tegel_proef.reviews import trailers
from tegel_proef.server import Settings, create_app

RID = "2026-12-14-consistency"
AGENT = ["-c", "user.name=claude-opus via Claude chat", "-c", "user.email=agent@example.org"]


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout


def session(root: Path, base: str) -> dict[str, str]:
    """What an outside session leaves under the AGENTS.md rules: a branch with the
    review folder and one commit per finding."""
    git(root, "switch", "-q", "-c", f"review/{RID}", base)
    sec = root / "sections/anatomy.tex"
    folder = root / "reviews" / RID
    folder.mkdir(parents=True)
    text = sec.read_text()
    line = next(n for n, ln in enumerate(text.splitlines(), 1) if "thin cambium" in ln)
    pid = git(root, "rev-list", "--max-parents=0", "HEAD").strip()
    (folder / "meta.json").write_text(json.dumps({
        "paper_id": pid, "review": RID, "branch": f"review/{RID}", "base_commit": base,
        "agent": "claude-opus via Claude chat", "author": "Peter", "started": "2026-12-14T14:00:00-08:00",
        "ended": "2026-12-14T14:30:00-08:00", "compiled": "not compiled"}))  # fmt: skip
    (folder / "review.md").write_text(
        f"## Summary\nTwo things.\n\n## Action items\n- [ ] `sections/anatomy.tex:{line}` **Name the cambium.** Clearer.\n"
        "- [ ] `general` **Gloss tyloses.** Readers outside botany.\n\n## Feedback\n### Terms\nFine otherwise.\n"
    )
    (folder / "findings.json").write_text(json.dumps([
        {"id": "F1", "severity": "minor", "where": f"sections/anatomy.tex:{line}", "quote": "thin cambium",
         "finding": "say which cambium", "suggestion": "vascular cambium", "status": "edited", "commits": [], "receipts": ["R1"]},
        {"id": "F2", "severity": "note", "where": "general", "quote": "tyloses", "finding": "gloss it",
         "suggestion": "add (gums)", "status": "edited", "commits": [], "receipts": ["R2", "R3"]}]))  # fmt: skip
    (folder / "receipts.jsonl").write_text(
        json.dumps({"id": "R1", "kind": "paper", "file": "sections/anatomy.tex", "line": line, "quote": "thin cambium"}) + "\n"
        + json.dumps({"id": "R2", "kind": "paper", "file": "sections/anatomy.tex", "line": 1, "quote": "words that are not there"}) + "\n"
        + json.dumps({"id": "R3", "kind": "source", "cite": "nosuchkey2020", "where": "p. 3", "quote": "x"}) + "\n"
    )  # fmt: skip
    (folder / "transcript.md").write_text("### 14:05 author\nName the cambium.\n### 14:06 agent\nDone, F1.\n")
    git(root, *AGENT, "add", "reviews")
    git(root, *AGENT, "commit", "-q", "-m", "Review folder")
    sec.write_text(text.replace("thin cambium", "thin vascular cambium", 1))
    git(root, *AGENT, "commit", "-q", "-am", "Name the cambium\n\nReview: " + RID + "\nProef-Finding: F1\n"
        "Agent: claude-opus via Claude chat\nAuthor-Decision: agreed in session")  # fmt: skip
    f1 = git(root, "rev-parse", "HEAD").strip()
    sec.write_text(sec.read_text().replace("tyloses", "tyloses (gums)", 1))
    git(
        root,
        *AGENT,
        "commit",
        "-q",
        "-am",
        f"Gloss tyloses\n\nReview: {RID}\nProef-Finding: F2\nAuthor-Decision: proposed only",
    )
    f2 = git(root, "rev-parse", "HEAD").strip()
    git(root, "switch", "-q", "-")
    return {"F1": f1, "F2": f2}


@pytest.fixture()
def app(tmp_path: Path) -> tuple[TestClient, Any, dict[str, str]]:
    c = TestClient(create_app(Settings(projects=str(tmp_path / "projects"), router=None), llm=EditLLM()))  # type: ignore[arg-type]
    c.post("/projects", json={"name": "paper", "template": "article"})
    p = ProjectStore(tmp_path / "projects").get("paper")
    shas = session(p.root, git(p.root, "rev-parse", "HEAD").strip())
    return c, p, shas


def test_a_review_branch_is_read_and_its_receipts_checked(app):
    c, p, shas = app
    lst = c.get("/projects/paper/reviews").json()["reviews"]
    assert [(r["id"], r["changes"], r["decided"]) for r in lst] == [(RID, 2, 0)]
    r = c.get(f"/projects/paper/reviews/{RID}").json()
    assert r["problems"] == [] and r["meta"]["agent"].startswith("claude-opus")
    assert [i["where"] for i in r["items"]][1] == "general"
    paper = [x for x in r["commits"] if x["kind"] == "paper"]
    assert [x["finding"] for x in paper] == ["F1", "F2"] and [x["kind"] for x in r["commits"]][0] == "record"
    assert "+thin vascular cambium" in paper[0]["diff"].replace("\n+", "\n+") or "vascular" in paper[0]["diff"]
    checks = {x["id"]: x["check"] for x in r["receipts"]}
    assert (
        checks["R1"]["status"] == "found"
        and checks["R1"]["note"] == "at the line given"
        and checks["R1"]["still_in_paper"]
    )
    assert checks["R1"]["line"] == next(
        n for n, ln in enumerate((p.root / "sections/anatomy.tex").read_text().splitlines(), 1) if "thin cambium" in ln
    )
    assert checks["R2"]["status"] == "not found"
    assert checks["R3"]["status"] == "not cited"
    assert "Name the cambium." in r["transcript"]


def test_take_one_leave_one_and_finish(app):
    c, p, shas = app
    took = c.post(f"/projects/paper/reviews/{RID}/changes/{shas['F1']}/take").json()
    d = next(x for x in took["commits"] if x["sha"] == shas["F1"])["decision"]
    assert d["decision"] == "taken"
    new = d["landed_as"]
    msg = git(p.root, "log", "-1", "--format=%B", new)
    t = trailers(msg)
    assert (
        t["Review-Commit"] == [shas["F1"]] and t["Proef-Finding"] == ["F1"] and t["Review-Branch"] == [f"review/{RID}"]
    )
    assert "Accepted-By" in t
    assert (
        git(p.root, "log", "-1", "--format=%an", new).strip() == "claude-opus via Claude chat"
    )  # the session wrote it
    assert "thin vascular cambium" in (p.root / "sections/anatomy.tex").read_text()
    assert not (p.root / "reviews").exists()  # only the paper change came over
    # taking it twice is refused; leaving the other with a reason
    assert c.post(f"/projects/paper/reviews/{RID}/changes/{shas['F1']}/take").status_code == 400
    c.post(f"/projects/paper/reviews/{RID}/changes/{shas['F2']}/leave", json={"why": "the gloss is in the caption"})
    assert "tyloses (gums)" not in (p.root / "sections/anatomy.tex").read_text()
    # finishing needs the author's own words
    assert c.post(f"/projects/paper/reviews/{RID}/finish", json={"statement": " "}).status_code == 400
    done = c.post(f"/projects/paper/reviews/{RID}/finish", json={"statement": "Read both; kept the cambium."}).json()
    assert done["finished"]["statement"] == "Read both; kept the cambium."
    rec = json.loads((p.root / "reviews" / RID / "decisions.json").read_text())
    assert rec["paper_id"] == p.paper_id and rec["statement"] == "Read both; kept the cambium."
    assert [(x["finding"], x["decision"], bool(x["landed_as"])) for x in rec["changes"]] == [
        ("F1", "taken", True),
        ("F2", "left", False),
    ]
    assert rec["changes"][1]["why"] == "the gloss is in the caption"
    assert {r["id"]: r["status"] for r in rec["receipts"]} == {"R1": "found", "R2": "not found", "R3": "not cited"}
    head = git(p.root, "log", "-1", "--format=%B")
    assert head.startswith(f"Review {RID}: took 1 of 2 changes") and "Read both; kept the cambium." in head
    assert (p.root / "reviews" / RID / "transcript.md").is_file()  # the whole record came into the paper
    assert c.post(f"/projects/paper/reviews/{RID}/changes/{shas['F2']}/take").status_code == 400  # finished


def test_a_change_that_no_longer_applies_changes_nothing(app):
    c, p, shas = app
    sec = p.root / "sections/anatomy.tex"
    sec.write_text(sec.read_text().replace("thin cambium", "narrow cambium", 1))
    p.commit("The author's own change to the same words")
    head = git(p.root, "rev-parse", "HEAD")
    r = c.post(f"/projects/paper/reviews/{RID}/changes/{shas['F1']}/take")
    assert r.status_code == 409 and "no longer applies" in r.json()["detail"]
    assert git(p.root, "rev-parse", "HEAD") == head and git(p.root, "status", "--porcelain") == ""


def test_a_branch_for_another_paper_is_flagged(app, tmp_path: Path):
    c, p, shas = app
    git(p.root, "switch", "-q", f"review/{RID}")
    meta = p.root / "reviews" / RID / "meta.json"
    m = json.loads(meta.read_text())
    meta.write_text(json.dumps({**m, "paper_id": "0" * 40}))
    git(p.root, *AGENT, "commit", "-q", "-am", "wrong paper")
    git(p.root, "switch", "-q", "-")
    r = c.get(f"/projects/paper/reviews/{RID}").json()
    assert any("names paper 000000000000" in x for x in r["problems"])
    assert c.get("/projects/paper/reviews/..%2F..").status_code in (400, 404)
