"""The number guard and the number ledger of the LaTeX sources."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
from test_reviews import AGENT, git
from test_rollback import EditLLM

from tegel_proef import numbers as nb
from tegel_proef.projects import ProjectStore
from tegel_proef.reviews import trailers
from tegel_proef.server import Settings, create_app


def test_numbers_read_from_tex():
    got = [
        v for v, _ in nb.numbers(r"the no-hit chance $(1-c_D)^n$ is 0.96 in $d = 3$, pages 69--78, $-0.70$, 1,000 runs")
    ]
    assert got == ["0.96", "69", "78", "-0.70", "1,000"]
    # bookkeeping is not a result: comments, labels, references, citations, file names
    tex = r"See Table~\ref{tab:3}\label{sec:2} \cite{z2019} \includegraphics[width=0.8\textwidth]{f2.png} % 0.7"
    assert nb.numbers(tex) == []


def test_rewording_is_no_number_change():
    assert not nb.compare("We ran 1,000 trials at 3.5e-4.", "At 3.5e-4, we ran 1,000 trials.")["changed"]
    c = nb.compare("an error of 0.054 in one dimension", "an error of 0.048 in one dimension")
    assert [x["value"] for x in c["removed"]] == ["0.054"] and [x["value"] for x in c["added"]] == ["0.048"]


def test_the_ledger_finds_changed_lost_and_new_numbers_in_tables():
    old = {
        "m.tex": "\\begin{table}\n\\caption{Errors}\\label{tab:balls}\n\\begin{tabular}{cc}\n1 & 0.054\\\\\n2 & 0.048\n"
        "\\end{tabular}\n\\end{table}\nThe rim constant is 0.80.\nAbout 500 points.\n"
    }
    new = {
        "m.tex": "\\begin{table}\n\\caption{Errors}\\label{tab:balls}\n\\begin{tabular}{cc}\n1 & 0.050\\\\\n2 & 0.048\n"
        "\\end{tabular}\n\\end{table}\nThe constant of the rim is 0.80.\nA new value, 4.2.\n"
    }
    r = nb.compare_ledgers(nb.ledger(old), nb.ledger(new))
    (ch,) = r["changed"]
    assert (ch["old"]["value"], ch["new"]["value"], ch["new"]["in"], ch["new"]["label"]) == (
        "0.054",
        "0.050",
        "table",
        "tab:balls",
    )
    assert [(e["value"], e["line"]) for e in r["lost"]] == [("500", 9)]
    assert [e["value"] for e in r["added"]] == ["4.2"]
    assert not r["clean"] and nb.compare_ledgers(nb.ledger(old), nb.ledger(old))["clean"]


def _client(tmp_path: Path):
    c = TestClient(create_app(Settings(projects=str(tmp_path / "projects"), router=None), llm=EditLLM()))  # type: ignore[arg-type]
    c.post("/projects", json={"name": "paper", "template": "article"})
    return c, ProjectStore(tmp_path / "projects").get("paper")


def test_a_suggestion_that_changes_a_number_waits_for_the_author(tmp_path: Path):
    c, p = _client(tmp_path)
    f = "sections/anatomy.tex"
    (p.root / f).write_text((p.root / f).read_text() + "\nThe error is 0.054 in one dimension.\n")
    p.commit("a number")
    # two suggestions: one rewords, one changes the number
    recs = [
        {"id": "s-word", "status": "pending", "kind": "rule", "source": "style check", "instruction": "reword", "file": f,
         "created": 1.0, "parts": [{"file": f, "edits": [{"old": "The error is 0.054", "new": "Its error is 0.054"}]}]},
        {"id": "s-num", "status": "pending", "kind": "rule", "source": "style check", "instruction": "fix the value", "file": f,
         "created": 2.0, "parts": [{"file": f, "edits": [{"old": "0.054 in one", "new": "0.048 in one"}]}]},
    ]  # fmt: skip
    p.merge_proposals(recs)
    listed = {r["id"]: r for r in c.get("/projects/paper/proposals").json()}
    assert not listed["s-word"]["numbers"]["changed"] and listed["s-num"]["numbers"]["changed"]
    assert c.post("/projects/paper/proposals/s-word/accept").status_code == 200  # rewording: no tick needed
    refused = c.post("/projects/paper/proposals/s-num/accept")
    assert refused.status_code == 409 and "touches numbers (-0.054 +0.048)" in refused.json()["detail"]
    assert "0.048" not in (p.root / f).read_text()
    ok = c.post("/projects/paper/proposals/s-num/accept?confirm_numbers=true").json()
    assert ok["numbers_confirmed"]["removed"][0]["value"] == "0.054" and "0.048" in (p.root / f).read_text()
    msg = git(p.root, "log", "-1", "--format=%B", ok["commit"])
    assert trailers(msg)["Numbers-Confirmed"] == ["-0.054 +0.048"]


def test_a_review_change_that_changes_a_number_waits_and_the_ledger_shows_it(tmp_path: Path):
    c, p = _client(tmp_path)
    f = p.root / "sections/anatomy.tex"
    f.write_text(f.read_text() + "\nThe error is 0.054 in one dimension, over 500 runs.\n")
    p.commit("numbers")
    base = git(p.root, "rev-parse", "HEAD").strip()
    rid = "2026-12-14-numbers"
    git(p.root, "switch", "-q", "-c", f"review/{rid}", base)
    folder = p.root / "reviews" / rid
    folder.mkdir(parents=True)
    (folder / "meta.json").write_text(json.dumps({"review": rid, "base_commit": base}))
    git(p.root, *AGENT, "add", "reviews")
    git(p.root, *AGENT, "commit", "-q", "-m", "Review folder")
    f.write_text(f.read_text().replace("The error is", "Its error is"))
    git(p.root, *AGENT, "commit", "-q", "-am", "Reword")
    word = git(p.root, "rev-parse", "HEAD").strip()
    f.write_text(f.read_text().replace("0.054", "0.048").replace(", over 500 runs", ""))
    git(p.root, *AGENT, "commit", "-q", "-am", "Change the value")
    num = git(p.root, "rev-parse", "HEAD").strip()
    git(p.root, "switch", "-q", "-")

    r = c.get(f"/projects/paper/reviews/{rid}").json()
    by = {x["sha"]: x for x in r["commits"]}
    assert not by[word]["numbers"]["changed"] and by[num]["numbers"]["changed"]
    led = r["numbers"]
    assert [(x["old"]["value"], x["new"]["value"]) for x in led["changed"]] == [("0.054", "0.048")]
    assert [(e["value"], e["file"]) for e in led["lost"]] == [("500", "sections/anatomy.tex")]

    assert c.post(f"/projects/paper/reviews/{rid}/changes/{word}/take").status_code == 200
    assert c.post(f"/projects/paper/reviews/{rid}/changes/{num}/take").status_code == 409
    took = c.post(f"/projects/paper/reviews/{rid}/changes/{num}/take?confirm_numbers=true").json()
    d = next(x for x in took["commits"] if x["sha"] == num)["decision"]
    assert d["numbers_confirmed"]["added"][0]["value"] == "0.048"
    assert "Numbers-Confirmed" in trailers(git(p.root, "log", "-1", "--format=%B", d["landed_as"]))
    # the ledger between any two versions: the paper now against where the review started
    now = c.get("/projects/paper/numbers", params={"old": base}).json()
    assert [(x["old"]["value"], x["new"]["value"]) for x in now["changed"]] == [("0.054", "0.048")]
    rec = c.post(f"/projects/paper/reviews/{rid}/finish", json={"statement": "Checked the value."}).json()
    assert rec["finished"]
    dec = json.loads((p.root / "reviews" / rid / "decisions.json").read_text())
    assert next(x for x in dec["changes"] if x["commit"] == num)["numbers_confirmed"]["removed"][0]["value"] == "0.054"
