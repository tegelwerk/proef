"""From a full-paper pass's action item to a proposed edit, a commit and the provenance graph."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from tegel_proef import passes as pa
from tegel_proef import provenance as pv
from tegel_proef.projects import ProjectStore
from tegel_proef.reviews import trailers
from tegel_proef.server import Settings, create_app


class PassAndEditLLM:
    """Answers a pass with a report pointing at the cambium line; answers an edit call
    with an edit of that paragraph."""

    def __init__(self, line: int) -> None:
        self.default, self.aliases, self.caching = "m", ["m"], False
        self.line, self.sent = line, []

    def describe(self) -> dict[str, Any]:
        return {"mock": True, "default": "m", "aliases": [{"alias": "m", "model": "t"}]}

    def completer(self, alias: str | None = None):
        def complete(messages: list[dict[str, Any]], max_tokens: int | None = None) -> str:
            system = messages[0]["content"]
            system = system if isinstance(system, str) else " ".join(b.get("text", "") for b in system)
            self.sent.append(messages)
            if system.startswith(pa.SYSTEM[:40]):
                return (
                    "## Summary\nOne thing.\n\n## Action items\n"
                    f"- [ ] `sections/anatomy.tex:{self.line}` **Say which cambium.** Readers will ask.\n"
                    "- [ ] `general` **Check every acronym.** Some are not defined.\n\n## Feedback\n### Terms\nOk.\n"
                )
            return "<edit><old>thin cambium</old><new>thin vascular cambium</new></edit>"

        return complete


def test_an_action_item_becomes_a_proposal_a_commit_and_a_link(tmp_path: Path):
    root = tmp_path / "projects"
    c0 = TestClient(create_app(Settings(projects=str(root), router=None)))
    c0.post("/projects", json={"name": "paper", "template": "article"})
    p = ProjectStore(root).get("paper")
    line = next(
        n for n, ln in enumerate((p.root / "sections/anatomy.tex").read_text().splitlines(), 1) if "thin cambium" in ln
    )
    llm = PassAndEditLLM(line)
    c = TestClient(create_app(Settings(projects=str(root), router=None), llm=llm))  # type: ignore[arg-type]
    r = c.post("/projects/paper/passes?wait=true", json={"preset": "consistency"}).json()
    assert r["items"][0]["file"] == "sections/anatomy.tex" and r["items"][0]["fixes"] == []
    out = c.post(f"/projects/paper/passes/{r['id']}/items/0/fix").json()
    (prop,) = out["proposals"]
    assert (
        prop["status"] == "pending" and prop["source"] == "full-paper pass" and prop["pass"] == {"id": r["id"], "n": 0}
    )
    assert prop["group"] == f"pass-{r['id']}" and "thin vascular cambium" in prop["diff"]
    # its own call: the edit request carries the item and the paragraph, not the whole report
    edit_call = llm.sent[-1][-1]["content"]
    edit_text = edit_call if isinstance(edit_call, str) else " ".join(b.get("text", "") for b in edit_call)
    assert "Say which cambium" in edit_text and "## Feedback" not in edit_text
    assert out["pass"]["items"][0]["fixes"] == [prop["id"]]
    # accepted: the commit names the pass and the item
    acc = c.post(f"/projects/paper/proposals/{prop['id']}/accept").json()
    msg = subprocess.run(
        ["git", "log", "-1", "--format=%B", acc["commit"]], cwd=p.root, capture_output=True, text=True
    ).stdout
    assert trailers(msg)["Proef-Pass"] == [f"{r['id']}#1"]
    # accepting the fix ticks its action item, here and in the list of passes
    after = c.get(f"/projects/paper/passes/{r['id']}").json()
    assert after["items"][0]["done"] and not after["items"][1]["done"]
    assert "- [x] `sections/anatomy.tex" in after["report"]
    listed = next(x for x in c.get("/projects/paper/passes").json()["passes"] if x["id"] == r["id"])
    assert listed["items_done"] == 1
    # unticking it by hand sticks, and ticking it again works
    off = c.put(f"/projects/paper/passes/{r['id']}/items/0", json={"done": False}).json()
    assert not off["items"][0]["done"]
    on = c.put(f"/projects/paper/passes/{r['id']}/items/0", json={"done": True}).json()
    assert on["items"][0]["done"]
    # and the provenance graph links the change to the pass that suggested it
    pv.export(p, tmp_path / "crate")
    nodes = {n["@id"]: n for n in json.loads((tmp_path / "crate/provenance.jsonld").read_text())["@graph"]}
    act = next(
        n for n in nodes.values() if n["@type"] == "prov:Activity" and f"ent:p-{prop['id']}" in n.get("used", [])
    )
    assert f"ent:pass-{r['id']}" in act["used"]


def test_a_bad_item_is_refused(tmp_path: Path):
    root = tmp_path / "projects"
    TestClient(create_app(Settings(projects=str(root), router=None))).post(
        "/projects", json={"name": "paper", "template": "article"}
    )
    c = TestClient(create_app(Settings(projects=str(root), router=None), llm=PassAndEditLLM(1)))  # type: ignore[arg-type]
    r = c.post("/projects/paper/passes?wait=true", json={"preset": "consistency"}).json()
    assert c.post(f"/projects/paper/passes/{r['id']}/items/9/fix").status_code == 400


def test_paragraph_bounds():
    text = "a\nb\n\nc\nd\ne\n\nf\n"
    a, b, para = pa._paragraph(text, 5)
    assert para == "c\nd\ne" and text[a:b] == para
    assert pa._paragraph(text, 1)[2] == "a\nb"
