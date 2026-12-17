"""Generated files (marked linguist-generated in .gitattributes) need no approval:
taken at Finish from the branch's last version, left out of the number guard."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
from test_reviews import AGENT, git
from test_rollback import EditLLM

from tegel_proef import generated as gen
from tegel_proef.projects import ProjectStore
from tegel_proef.server import Settings, create_app

RID = "2026-12-16-1600-trace"
TABLE = "trace/TRACE.md"
APPX = "trace/appendix_z.tex"
TXT = "sections/anatomy.tex"


def table(commit: str, value: str = "0.577") -> str:
    rows = [
        f"| row {i} | {value} | ok | [block](https://github.com/x/y/blob/{commit}/code.py#L{i}) |" for i in range(40)
    ]
    return "| place | printed | check | code |\n|---|---|---|---|\n" + "\n".join(rows) + "\n"


def setup(tmp_path: Path):
    c = TestClient(create_app(Settings(projects=str(tmp_path / "projects"), router=None), llm=EditLLM()))  # type: ignore[arg-type]
    c.post("/projects", json={"name": "paper", "template": "article"})
    p = ProjectStore(tmp_path / "projects").get("paper")
    (p.root / "trace").mkdir()
    (p.root / TABLE).write_text(table("a7783c6afb2f51f8e018fe7805321039bc8d052c"))
    (p.root / APPX).write_text("\\section{Number trace}\nZ1. 12 values checked.\n")
    (p.root / ".gitattributes").write_text(
        "# written by a script\ntrace/TRACE.md linguist-generated=true\ntrace/*.tex linguist-generated\n"
    )
    f = p.root / TXT
    f.write_text(f.read_text() + "\nThe ball radius is 0.577.\n")
    git(p.root, "add", "-A")
    git(p.root, "commit", "-q", "-m", "trace table")
    base = git(p.root, "rev-parse", "HEAD").strip()
    git(p.root, "switch", "-q", "-c", f"review/{RID}", base)
    folder = p.root / "reviews" / RID
    folder.mkdir(parents=True)
    (folder / "meta.json").write_text(json.dumps({"review": RID, "base_commit": base}))
    git(p.root, *AGENT, "add", "reviews")
    git(p.root, *AGENT, "commit", "-q", "-m", "Review folder")
    shas = {}
    f.write_text(f.read_text().replace("The ball radius", "The radius of the ball"))
    git(p.root, *AGENT, "commit", "-q", "-am", "Reword the radius sentence\n\nProef-Finding: F1")
    shas["text"] = git(p.root, "rev-parse", "HEAD").strip()
    (p.root / TABLE).write_text(table("4f94c52f44432d44c8278e3ab147c13e8ec3e6f8"))
    (p.root / APPX).write_text("\\section{Number trace}\nZ1. 13 values checked.\n")
    git(p.root, *AGENT, "commit", "-q", "-am", "Regenerate the trace table")
    shas["regen"] = git(p.root, "rev-parse", "HEAD").strip()
    f.write_text(f.read_text().replace("of the ball", "of a ball"))
    (p.root / TABLE).write_text(table("5555555544432d44c8278e3ab147c13e8ec3e6f8"))
    git(p.root, *AGENT, "commit", "-q", "-am", "Article, and the table again\n\nProef-Finding: F2")
    shas["mixed"] = git(p.root, "rev-parse", "HEAD").strip()
    git(p.root, "switch", "-q", "-")
    return c, p, shas


def url(sha: str, what: str) -> str:
    return f"/projects/paper/reviews/{RID}/changes/{sha}/{what}"


def test_reading_gitattributes():
    rules = gen._rules(
        "trace/TRACE.md linguist-generated=true\n*.pdf linguist-generated\nkeep.pdf -linguist-generated\n"
    )
    assert rules == [("trace/TRACE.md", True), ("*.pdf", True), ("keep.pdf", False)]
    assert gen._matches("*.pdf", "a/b/fig.pdf") and gen._matches("trace/*.tex", "trace/z.tex")
    assert not gen._matches("trace/*.tex", "jsr/trace/z.tex")
    assert gen.summary("-x blob/a7783c6afb2f x\n+x blob/4f94c52f4443 x\n") == "1 line, only commit ids changed"
    assert gen.summary("-x 0.577\n+x 0.578\n") == "1 line in, 1 out"


def test_generated_changes_need_no_decision_and_come_in_at_finish(tmp_path: Path):
    c, p, s = setup(tmp_path)
    v = c.get(f"/projects/paper/reviews/{RID}").json()
    by = {x["sha"]: x for x in v["commits"]}
    assert by[s["regen"]]["generated"] is True and by[s["mixed"]]["generated"] is False
    assert (
        by[s["regen"]]["generated_summary"]
        == "TRACE.md: 40 lines, only commit ids changed; appendix_z.tex: 1 line in, 1 out"
    )
    # open, counts and dependencies leave the generated-only change out
    assert [o["sha"] for o in v["open"]] == [s["text"], s["mixed"]]
    assert v["counts"]["changes"] == 2 and [g["sha"] for g in v["generated_pending"]] == [s["regen"]]
    assert by[s["mixed"]]["builds_on"] == [{"sha": s["text"], "files": [TXT]}]
    # the number guard ignores derived numbers (the appendix's 12 -> 13)
    assert not by[s["regen"]]["numbers"]["changed"]
    assert v["numbers"]["clean"]
    assert c.post(url(s["regen"], "take")).status_code == 400  # not taken one by one
    assert c.post(url(s["text"], "take")).status_code == 200
    took = c.post(url(s["mixed"], "take")).json()
    assert (p.root / TXT).read_text().rstrip().endswith("The radius of a ball is 0.577.")
    assert "a7783c6a" in (p.root / TABLE).read_text()  # the table waits for Finish
    assert took["open"] == []
    done = c.post(f"/projects/paper/reviews/{RID}/finish", json={"statement": "Read; table regenerated."}).json()
    assert done["finished"]
    head_table = git(p.root, "show", f"review/{RID}:{TABLE}")
    assert (p.root / TABLE).read_text() == head_table and "5555555544" in head_table
    assert "13 values" in (p.root / APPX).read_text()
    rec = json.loads((p.root / "reviews" / RID / "decisions.json").read_text())
    regen = next(x for x in rec["changes"] if x["commit"] == s["regen"])
    assert regen["decision"] == "taken" and not regen.get("left_open_at_finish")
    assert rec["generated"]["changed"] == [TABLE, APPX] and rec["generated"]["warning"] is None
    assert (
        git(p.root, "log", "-1", "--format=%s").strip() == f"Review {RID}: took 2 of 2 changes, and the generated files"
    )
    log = git(p.root, "log", "--format=%B", "-2")
    assert "Taken-Automatically: generated files" in log and "trace/TRACE.md: 40 lines, only commit ids changed" in log
