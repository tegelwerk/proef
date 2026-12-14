"""proef provenance: the history as one record (RO-Crate around a pygrits graph)."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_reviews import RID, session
from test_rollback import EditLLM, remark

from tegel_proef import provenance as pv
from tegel_proef.projects import ProjectStore
from tegel_proef.server import Settings, create_app


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout


@pytest.fixture()
def paper(tmp_path: Path):
    """A paper with one of each: a voice edit, the author's own typing, the rules,
    and an outside review with one change taken and one left."""
    c = TestClient(create_app(Settings(projects=str(tmp_path / "projects"), router=None), llm=EditLLM()))  # type: ignore[arg-type]
    c.post("/projects", json={"name": "paper", "template": "article"})
    p = ProjectStore(tmp_path / "projects").get("paper")
    shas = session(p.root, git(p.root, "rev-parse", "HEAD").strip())  # an outside session starts here
    f = p.root / "sections/anatomy.tex"
    ann = remark("first: say vascular cambium", "sections/anatomy.tex", f.read_text(), "thin cambium", "u1")
    (prop,) = c.post("/projects/paper/annotations", json={"annotations": [ann]}).json()["proposals"]
    c.post(f"/projects/paper/proposals/{prop['id']}/accept")
    intro = p.root / "main.tex"
    intro.write_text(intro.read_text().replace("\\begin{document}", "\\begin{document}\n% typed by hand", 1))
    p.commit("Save point: typing")
    c.post("/projects/paper/agents")
    c.post(f"/projects/paper/reviews/{RID}/changes/{shas['F2']}/take")
    c.post(f"/projects/paper/reviews/{RID}/changes/{shas['F1']}/leave", json={"why": "already clear"})
    c.post(f"/projects/paper/reviews/{RID}/finish", json={"statement": "Took the gloss, left the cambium."})
    return c, p, prop


def test_the_export_joins_every_version_to_its_reasons(paper, tmp_path: Path):
    c, p, prop = paper
    out = tmp_path / "crate"
    r = pv.export(p, out)
    assert r["paper_id"] == p.paper_id and r["head"] == git(p.root, "rev-parse", "HEAD").strip()
    graph = json.loads((out / "provenance.jsonld").read_text())
    nodes = {n["@id"]: n for n in graph["@graph"]}
    # the voice edit: the remark (a quote), the model's proposal, the version it made
    utt = next(n for i, n in nodes.items() if i.startswith("evi:u-"))
    assert utt["how"] == "quote" and utt["target"]["selector"]["exact"] == "first: say vascular cambium"
    assert nodes[f"ent:p-{prop['id']}"]["agent"] == "model m"
    edit = next(
        n for n in nodes.values() if n["@type"] == "prov:Activity" and f"ent:p-{prop['id']}" in n.get("used", [])
    )
    assert utt["@id"] in edit["used"] and edit["plan"] == "plan:voice-edit"
    # the review: the taken change rests on finding F2 and its receipts; F1 was left, with the reason
    f2 = nodes[f"ent:f-{RID}-F2"]
    assert f2["how"] == "inferred" and "gloss" in f2["rationale"]
    assert nodes[f"evi:r-{RID}-R2"]["how"] == "quote"  # a paper receipt, as a quote of the file at its commit
    assert any(n.get("kind") == "contradiction" and f"evi:r-{RID}-R2" in n["used"] for n in nodes.values())  # not found
    left = nodes[f"act:x-{RID}-F1"]
    assert left["kind"] == "adjudication" and "already clear" in left["rationale"]
    taken = next(
        n
        for n in nodes.values()
        if n["@type"] == "prov:Activity" and f"ent:f-{RID}-F2" in n.get("used", []) and n.get("generated")
    )
    assert "Accepted-By" not in taken["performed_by"] and taken["performed_by"]  # the author took it
    # gaps: the typing is one; the rules and the editor's bookkeeping are not
    gaps = (out / "gaps.md").read_text()
    assert "Save point: typing" in gaps and "Rules for LLM sessions" not in gaps
    assert any(i.startswith("evi:gap-") and n["result"] == "absent" for i, n in nodes.items())
    hist = (out / "history.md").read_text()
    assert "proef-action" in hist and "Took the gloss, left the cambium." in hist
    # every node names a plan in the graph; every source has a sha256
    plans = {i for i, n in nodes.items() if n["@type"] == "prov:Plan"}
    assert all(n.get("plan") in plans for n in nodes.values() if n["@type"] != "prov:Plan")
    assert all(len(n["source"]["sha256"]) == 64 for n in nodes.values() if "source" in n)
    # the review folder and the records travel with it
    assert (out / f"reviews/{RID}/transcript.md").is_file() and (out / "records/remarks.json").is_file()


def test_the_crate_lists_its_files_with_their_hashes(paper, tmp_path: Path):
    _, p, _ = paper
    out = tmp_path / "crate"
    pv.export(p, out)
    crate = json.loads((out / "ro-crate-metadata.json").read_text())
    g = {n["@id"]: n for n in crate["@graph"]}
    assert g["ro-crate-metadata.json"]["conformsTo"]["@id"] == "https://w3id.org/ro/crate/1.1"
    root = g["./"]
    assert root["identifier"] == f"git:paper/{p.paper_id}"
    for part in root["hasPart"]:
        f = g[part["@id"]]
        assert f["sha256"] == hashlib.sha256((out / part["@id"]).read_bytes()).hexdigest()
    assert g["provenance.jsonld"]["conformsTo"]["@id"] == pv.GRITS_NS
    assert (
        g["#export"]["@type"] == "CreateAction" and g["#paper"]["version"] == git(p.root, "rev-parse", "HEAD").strip()
    )


def test_the_graph_is_valid_under_pygrits(paper, tmp_path: Path):
    pygrits = pytest.importorskip("pygrits")
    _, p, _ = paper
    r = pv.export(p, tmp_path / "crate")
    assert r["validation"].startswith("valid under pygrits"), r["validation"]
    bundle = pygrits.load(tmp_path / "crate" / "provenance.jsonld")
    pygrits.validate(bundle)
    assert all(n.content_hash for n in bundle.graph)


def test_download_as_zip(paper):
    c, p, _ = paper
    r = c.get("/projects/paper/provenance.zip")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip" and r.content[:2] == b"PK"
