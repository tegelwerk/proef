"""Incoming reviews: no change can slip through at Finish without the author choosing it.

The case from design_summary (2026-12-15): three Figure 3 changes, each to the same
script and image, two of them under one finding with near-identical subjects. The
author took the first, believed the rest were in, and finished: the last two were
recorded as "not decided". Now finishing with open changes is refused unless the
author says so, "take all remaining" takes them in branch order, and a finished
review can be reopened or followed up.
"""

from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_reviews import AGENT, git
from test_rollback import EditLLM

from tegel_proef.projects import ProjectStore
from tegel_proef.server import Settings, create_app

RID = "2026-12-15-figure-edits"
FIG = "figures/fig3.png"
SCRIPT = "figures/fig3.py"


def png(shade: int) -> bytes:
    """A real 2x2 grey PNG, so before and after differ as binary images."""
    raw = b"".join(b"\x00" + bytes([shade]) * 2 for _ in range(2))

    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def session(root: Path, base: str) -> dict[str, str]:
    git(root, "switch", "-q", "-c", f"review/{RID}", base)
    folder = root / "reviews" / RID
    folder.mkdir(parents=True)
    pid = git(root, "rev-list", "--max-parents=0", "HEAD").strip()
    (folder / "meta.json").write_text(
        json.dumps({"paper_id": pid, "review": RID, "base_commit": base, "agent": "session"})
    )
    (folder / "review.md").write_text("## Summary\nFigure 3.\n\n## Action items\n- [ ] `general` **Fix Figure 3.**\n")
    (folder / "findings.json").write_text("[]")
    (folder / "receipts.jsonl").write_text("")
    (folder / "transcript.md").write_text("figure 3\n")
    git(root, *AGENT, "add", "reviews")
    git(root, *AGENT, "commit", "-q", "-m", "Review folder")
    shas: dict[str, str] = {}
    steps = [
        ("one", "Figure 3: panels a and b at equal height", None, 80),
        ("two", "Figure 3: letters on one line, one-line titles, panels of equal height", "F2", 120),
        ("three", "Figure 3: label under panel a, shorter title and a key for lines in panel b", "F2", 160),
    ]
    for key, subject, finding, shade in steps:
        (root / SCRIPT).write_text((root / SCRIPT).read_text() + f"# {key}\n")
        (root / FIG).write_bytes(png(shade))
        git(root, *AGENT, "add", "figures")
        msg = subject + (f"\n\nReview: {RID}\nProef-Finding: {finding}" if finding else "")
        git(root, *AGENT, "commit", "-q", "-m", msg)
        shas[key] = git(root, "rev-parse", "HEAD").strip()
    git(root, "switch", "-q", "-")
    return shas


@pytest.fixture()
def app(tmp_path: Path) -> tuple[TestClient, Any, dict[str, str]]:
    c = TestClient(create_app(Settings(projects=str(tmp_path / "projects"), router=None), llm=EditLLM()))  # type: ignore[arg-type]
    c.post("/projects", json={"name": "paper", "template": "article"})
    p = ProjectStore(tmp_path / "projects").get("paper")
    (p.root / "figures").mkdir(exist_ok=True)
    (p.root / SCRIPT).write_text("# figure 3\n")
    (p.root / FIG).write_bytes(png(40))
    git(p.root, "add", "figures")
    git(p.root, "commit", "-q", "-m", "Figure 3")
    shas = session(p.root, git(p.root, "rev-parse", "HEAD").strip())
    return c, p, shas


def url(sha: str, what: str) -> str:
    return f"/projects/paper/reviews/{RID}/changes/{sha}/{what}"


def test_look_alike_changes_are_told_apart(app):
    c, p, s = app
    r = c.get(f"/projects/paper/reviews/{RID}").json()
    paper = {x["sha"]: x for x in r["commits"] if x["kind"] == "paper"}
    assert r["counts"] == {"changes": 3, "open": 3, "taken": 0, "left": 0}
    # files, with the image marked; later changes build on earlier ones, not repeat them
    two = paper[s["two"]]
    assert {f["path"]: (f["change"], f["binary"], f["image"]) for f in two["changes"]} == {
        SCRIPT: ("modified", False, False),
        FIG: ("modified", True, True),
    }
    assert paper[s["one"]]["builds_on"] == []
    assert [(b["sha"], sorted(b["files"])) for b in two["builds_on"]] == [(s["one"], sorted([SCRIPT, FIG]))]
    assert [b["sha"] for b in paper[s["three"]]["builds_on"]] == [s["two"]]
    assert two["finding_part"] == {"n": 1, "of": 2} and paper[s["three"]]["finding_part"] == {"n": 2, "of": 2}
    # before and after pictures
    before = c.get(url(s["three"], "image"), params={"path": FIG, "side": "before"})
    after = c.get(url(s["three"], "image"), params={"path": FIG, "side": "after"})
    assert before.headers["content-type"] == "image/png" and before.content == png(120) and after.content == png(160)
    assert c.get(url(s["three"], "image"), params={"path": SCRIPT}).status_code == 404  # only images


def test_finish_is_refused_while_a_change_is_open(app):
    c, p, s = app
    assert c.post(url(s["one"], "take")).status_code == 200
    assert c.post(url(s["two"], "take")).status_code == 200
    r = c.post(f"/projects/paper/reviews/{RID}/finish", json={"statement": "Done."})
    assert (
        r.status_code == 400
        and "1 of 3 changes are still open" in r.json()["detail"]
        and s["three"][:8] in r.json()["detail"]
    )
    assert not (p.root / "reviews" / RID).exists()  # nothing recorded
    view = c.get(f"/projects/paper/reviews/{RID}").json()
    assert [o["sha"] for o in view["open"]] == [s["three"]]
    # main does not hold the branch's figure: said, with the change that is missing
    (mis,) = [m for m in view["branch_vs_main"] if m["path"] == FIG]
    assert [x["sha"] for x in mis["not_taken"]] == [s["three"]]


def test_take_all_remaining_lands_them_in_order_and_finish_records_no_open_change(app):
    c, p, s = app
    c.post(url(s["one"], "take"))
    r = c.post(f"/projects/paper/reviews/{RID}/take-remaining").json()
    assert r["took_now"] == [s["two"], s["three"]] and r["stopped"] is None and r["open"] == []
    assert (p.root / FIG).read_bytes() == png(160) and (p.root / SCRIPT).read_text().endswith("# one\n# two\n# three\n")
    log = [x for x in git(p.root, "log", "--format=%s", "-8").splitlines() if x.startswith("Figure 3:")]
    assert log == [
        "Figure 3: label under panel a, shorter title and a key for lines in panel b",
        "Figure 3: letters on one line, one-line titles, panels of equal height",
        "Figure 3: panels a and b at equal height",
    ]
    assert r["branch_vs_main"] == []  # main ends where the branch ends
    done = c.post(f"/projects/paper/reviews/{RID}/finish", json={"statement": "All three."}).json()
    assert done["finished"]
    rec = json.loads((p.root / "reviews" / RID / "decisions.json").read_text())
    assert [x["decision"] for x in rec["changes"]] == ["taken"] * 3
    assert not any(x.get("left_open_at_finish") for x in rec["changes"])
    assert git(p.root, "log", "-1", "--format=%s").startswith(f"Review {RID}: took 3 of 3 changes")


def test_take_all_remaining_stops_at_a_change_that_does_not_apply(app):
    c, p, s = app
    # main moves the script on so that the second change no longer applies
    (p.root / SCRIPT).write_text("# figure 3, rewritten on main\n")
    git(p.root, "commit", "-q", "-am", "rewrite the script")
    r = c.post(f"/projects/paper/reviews/{RID}/take-remaining").json()
    assert r["took_now"] == [] and r["stopped"]["sha"] == s["one"] and r["stopped"]["why"] == "conflict"
    assert len(r["open"]) == 3


def test_finishing_with_open_changes_on_purpose_then_reopen_and_follow_up(app):
    c, p, s = app
    c.post(url(s["one"], "take"))
    c.post(url(s["two"], "take"))
    done = c.post(f"/projects/paper/reviews/{RID}/finish", json={"statement": "Later.", "leave_open": True}).json()
    rec = json.loads((p.root / "reviews" / RID / "decisions.json").read_text())
    (last,) = [x for x in rec["changes"] if x["decision"] == "not decided"]
    assert last["commit"] == s["three"] and last["left_open_at_finish"] is True
    msg = git(p.root, "log", "-1", "--format=%B")
    assert "Finished with these open, on purpose:" in msg and s["three"][:8] in msg
    assert done["counts"]["open"] == 1
    # a follow-up branch offers only the change not taken
    fu = c.post(f"/projects/paper/reviews/{RID}/follow-up").json()
    assert fu["id"] == f"{RID}-rest1" and fu["meta"]["follows"] == RID
    assert [x["subject"] for x in fu["commits"] if x["kind"] == "paper"] == [
        "Figure 3: label under panel a, shorter title and a key for lines in panel b"
    ]
    assert c.get(f"/projects/paper/reviews/{RID}").json()["followups"] == [f"{RID}-rest1"]
    # or: reopen the finished review, take the last change, finish again
    c.post(f"/projects/paper/reviews/{RID}/reopen")
    assert c.post(url(s["three"], "take")).status_code == 200
    again = c.post(f"/projects/paper/reviews/{RID}/finish", json={"statement": "Now all."}).json()
    assert again["finished"] and len(again["finishes"]) == 1
    rec = json.loads((p.root / "reviews" / RID / "decisions.json").read_text())
    assert [x["decision"] for x in rec["changes"]] == ["taken"] * 3 and rec["reopened"] == 1
    assert git(p.root, "log", "-1", "--format=%s").strip().endswith("took 3 of 3 changes (reopened)")
    assert (p.root / FIG).read_bytes() == png(160)
