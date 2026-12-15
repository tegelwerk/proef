from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tegel_proef.llm import MockLLM, RouterLLM
from tegel_proef.projects import Conflict, ProjectError, ProjectStore
from tegel_proef.server import Settings, create_app

HAVE_TEX = all(shutil.which(t) for t in ("latexmk", "pdflatex", "bibtex", "synctex", "pdftotext"))
needs_tex = pytest.mark.skipif(not HAVE_TEX, reason="needs TeX Live (latexmk, bibtex, synctex) and pdftotext")


class ScriptedLLM:
    """Answers with the edits given for each instruction (matched by substring)."""

    def __init__(self, answers: dict[str, dict]):
        self.answers = answers
        self.seen: list[list[dict]] = []
        self.default = "scripted"

    def describe(self) -> dict:
        return {"mock": True, "default": "scripted", "aliases": [{"alias": "scripted", "model": "test"}]}

    def completer(self, alias=None):
        def complete(messages):
            self.seen.append(messages)
            said = messages[-1]["content"]
            for key, ans in sorted(self.answers.items(), key=lambda kv: -len(kv[0])):  # most specific first
                if key in said.split("\n", 1)[0]:
                    return json.dumps(ans)
            return json.dumps({"edits": [], "note": "nothing to do"})

        return complete


@pytest.fixture
def app_and_llm(tmp_path: Path):
    llm = ScriptedLLM(
        {
            "fibres": {"edits": [{"old": "sclerenchyma fibers sits", "new": "sclerenchyma fibres sit"}], "note": ""},
            # one remark, two clauses (text + figure): one request, both edits
            "fibres, and this figure": {
                "edits": [
                    {"old": "sclerenchyma fibers sits", "new": "sclerenchyma fibres sit"},
                    {"old": "and pith.}", "new": "and pith. Scale bar 200~\\textmu m.}"},
                ],
                "note": "",
            },
            # two clauses about the same sentence: the model merges them into one edit
            "fibres, and end this sentence": {
                "edits": [
                    {
                        "old": "A cap of sclerenchyma fibers sits outside the phloem of most bundles.",
                        "new": "A cap of sclerenchyma fibres sits outside the phloem.",
                    }
                ],
                "note": "merged",
            },
            # ... or gets it wrong and sends overlapping edits
            "overlap please": {
                "edits": [
                    {"old": "sclerenchyma fibers sits", "new": "sclerenchyma fibres sit"},
                    {"old": "fibers sits outside", "new": "fibers sits beyond"},
                ],
                "note": "",
            },
            "scale bar": {"edits": [{"old": "and pith.}", "new": "and pith. Scale bar 200~\\textmu m.}"}], "note": ""},
            "shorter": {
                "edits": [
                    {
                        "old": "Voice annotation lets an expert name tissues while pointing at them.",
                        "new": "Experts name tissues by voice while pointing.",
                    }
                ],
                "note": "",
            },  # fmt: skip
        }
    )
    app = create_app(Settings(projects=str(tmp_path / "projects")), llm=llm)
    return TestClient(app), llm


def test_project_files_and_conflicts(tmp_path: Path) -> None:
    store = ProjectStore(tmp_path)
    p = store.create("paper", "article")
    paths = {f["path"]: f for f in p.files()}
    assert (
        paths["main.tex"]["main"]
        and paths["refs.bib"]["kind"] == "text"
        and paths["figures/section.png"]["kind"] == "figure"
    )
    text, v = p.read("sections/anatomy.tex")
    v2 = p.write("sections/anatomy.tex", text + "\n% edited\n", v)
    with pytest.raises(Conflict):
        p.write("sections/anatomy.tex", text, v)  # stale base
    for bad in ("../outside.tex", ".git/config", ".build/main.log", "figures/section.png"):
        with pytest.raises(ProjectError):
            p.write(bad, "x", None)
    assert p.read("sections/anatomy.tex")[1] == v2
    assert p.commit("edit") and p.history()[0]["message"] == "edit"
    with pytest.raises(ProjectError):
        store.create("bad name!", "article")
    with pytest.raises(ProjectError):
        store.create("paper", "article")


@needs_tex
def test_compile_synctex_and_voice_edits_end_to_end(app_and_llm) -> None:
    c, llm = app_and_llm
    assert c.post("/projects", json={"name": "paper", "template": "article"}).status_code == 200
    r = c.post("/projects/paper/compile").json()
    assert r["ok"] and r["pdf"] and r["errors"] == [], r
    pdf = c.get("/projects/paper/pdf")
    assert pdf.status_code == 200 and pdf.content[:5] == b"%PDF-"
    root = Path(c.get("/config").json()["projects"]) / "paper"
    built = root / ".build" / "main.pdf"
    bib = (root / ".build" / "main.bbl").read_text()
    assert "Esau" in bib and "Evert" in bib  # BibTeX ran

    # SyncTeX both ways: the word "fibers" on the page -> anatomy.tex, and back
    bbox = subprocess.run(["pdftotext", "-bbox", str(built), "-"], capture_output=True, text=True).stdout
    x0, y0, x1, y1 = map(
        float, re.findall(r'xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">fibers<', bbox)[0]
    )
    hits = c.post("/projects/paper/synctex/edit", json={"page": 1, "x": (x0 + x1) / 2, "y": (y0 + y1) / 2}).json()
    src = (root / "sections/anatomy.tex").read_text()
    cap_line = next(k for k, ln in enumerate(src.split("\n"), 1) if ln.startswith("A cap of sclerenchyma"))
    assert hits[0]["path"] == "sections/anatomy.tex" and hits[0]["line"] == cap_line
    boxes = c.post("/projects/paper/synctex/view", json={"path": "sections/anatomy.tex", "line": cap_line}).json()
    assert boxes and boxes[0]["page"] == 1 and abs(boxes[0]["y"] + boxes[0]["h"] - y1) < 15

    # one utterance, two clauses: text in the PDF, and Figure 1
    utter = "this should say fibres, and this figure needs a scale bar"
    pdf_text = {
        "type": "Annotation",
        "body": {"type": "TextualBody", "value": "this should say fibres,"},
        "stem:utterance": {"text": utter},
        "target": [{"stem:kind": "text", "selector": [
            {"type": "FragmentSelector", "value": "page=1",
             "refinedBy": {"type": "TextQuoteSelector", "exact": "fibers", "prefix": "A cap of sclerenchyma ", "suffix": " sits outside"}},
            {"type": "FragmentSelector", "value": f"page=1&viewrect={x0},{y0},{x1 - x0},{y1 - y0}"}]}],
    }  # fmt: skip
    figure = {
        "type": "Annotation",
        "body": {"type": "TextualBody", "value": "and this figure needs a scale bar"},
        "stem:utterance": {"text": utter},
        "target": [{"stem:kind": "figure", "stem:figure": {"id": "fig:1", "number": "1"},
                    "selector": [{"type": "FragmentSelector", "value": "page=1&viewrect=200,150,150,150"}]}],
    }  # fmt: skip
    # and a selection made in the source editor
    main = (root / "main.tex").read_text()
    sel = "Voice annotation lets an expert name tissues while pointing at them."
    s0 = main.index(sel)
    source = {
        "type": "Annotation",
        "body": {"type": "TextualBody", "value": "make this shorter"},
        "target": [{"stem:kind": "source", "source": "main.tex", "selector": [
            {"type": "TextPositionSelector", "start": s0, "end": s0 + len(sel)},
            {"type": "TextQuoteSelector", "exact": sel}]}],
    }  # fmt: skip
    made = c.post("/projects/paper/annotations", json={"annotations": [pdf_text, figure, source]}).json()["proposals"]
    # one proposal per remark: the two clauses (text + figure) are one request and one proposal
    assert [(m["file"], m["status"], m["method"]) for m in made] == [
        ("sections/anatomy.tex", "pending", "aux-label, exact"),
        ("main.tex", "pending", "selection"),
    ], made
    assert made[0]["clauses"] == ["this should say fibres,", "and this figure needs a scale bar"]
    assert len(made[0]["edits"]) == 2 and len(llm.seen) == 2
    assert (
        "They marked 2 places" in llm.seen[0][1]["content"]
        and "a figure (its LaTeX environment)" in llm.seen[0][1]["content"]
    )

    # accept both: one commit each (the caption edit adds a number, "200": the guard
    # holds it until the author confirms the numbers)
    for m in made:
        r = c.post(f"/projects/paper/proposals/{m['id']}/accept")
        if r.status_code == 409 and "touches numbers" in r.text:
            r = c.post(f"/projects/paper/proposals/{m['id']}/accept?confirm_numbers=true")
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "accepted" and r.json()["commit"]
    new = (root / "sections/anatomy.tex").read_text()
    assert "sclerenchyma fibres sit outside" in new and "Scale bar 200" in new
    assert "Experts name tissues by voice while pointing." in (root / "main.tex").read_text()
    assert c.post("/projects/paper/compile").json()["ok"]
    assert len(c.get("/projects/paper/history").json()) >= 3  # create + two voice edits

    # accepting twice, or a stale proposal, is refused
    assert c.post(f"/projects/paper/proposals/{made[0]['id']}/accept").status_code == 409
    again = c.post("/projects/paper/annotations", json={"annotations": [source]}).json()["proposals"][0]
    assert again["status"] == "failed" and "no longer" in again["error"]


@needs_tex
def test_proposal_conflicts_when_the_file_changed_underneath(app_and_llm) -> None:
    c, _ = app_and_llm
    c.post("/projects", json={"name": "p2", "template": "article"})
    root = Path(c.get("/config").json()["projects"]) / "p2"
    main = (root / "main.tex").read_text()
    sel = "Voice annotation lets an expert name tissues while pointing at them."
    s0 = main.index(sel)
    ann = {"body": {"value": "make this shorter"}, "target": [{"stem:kind": "source", "source": "main.tex",
           "selector": [{"type": "TextPositionSelector", "start": s0, "end": s0 + len(sel)}, {"type": "TextQuoteSelector", "exact": sel}]}]}  # fmt: skip
    prop = c.post("/projects/p2/annotations", json={"annotations": [ann]}).json()["proposals"][0]
    f = c.get("/projects/p2/file", params={"path": "main.tex"}).json()
    c.put(
        "/projects/p2/file",
        json={"path": "main.tex", "text": f["text"].replace(sel, sel + " " + sel), "base": f["version"]},
    )
    r = c.post(f"/projects/p2/proposals/{prop['id']}/accept")
    assert r.status_code == 409 and "2 times" in r.json()["detail"]


def test_router_config_and_mock() -> None:
    m = MockLLM()
    assert json.loads(m.completer()([{"role": "user", "content": "What they said: 'x'"}]))["edits"] == []
    r = RouterLLM.from_file(Path(__file__).parents[1] / "router.example.yaml")
    assert r.default == "frontier" and r.aliases == ["frontier", "fast"]
    with pytest.raises(Exception, match="unknown model alias"):
        r.completer("nope")
    pytest.importorskip("litellm")
    live = RouterLLM({"model_list": [{"model_name": "frontier", "litellm_params": {
        "model": "anthropic/claude-sonnet-4-5", "api_key": "test", "mock_response": '{"edits": [], "note": "routed"}'}}]})  # fmt: skip
    assert json.loads(live.completer()([{"role": "user", "content": "hi"}]))["note"] == "routed"


def test_token_is_enforced_when_set(tmp_path: Path) -> None:
    c = TestClient(create_app(Settings(projects=str(tmp_path), token="s3cret"), llm=MockLLM()))
    assert c.get("/projects").status_code == 401
    assert c.get("/projects", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    assert c.get("/health").status_code == 200


def _two_clauses_same_sentence(utter: str) -> list[dict]:
    def t(q):
        return {"stem:kind": "text", "selector": [{"type": "FragmentSelector", "value": "page=1",
                       "refinedBy": {"type": "TextQuoteSelector", "exact": q}}]}  # fmt: skip

    u = {"id": "u1", "text": utter}
    return [
        {"id": "a0", "body": {"value": "this should say fibres,"}, "stem:utterance": u, "target": [t("fibers")]},
        {"id": "a1", "body": {"value": "and end this sentence after bundles"}, "stem:utterance": u,
         "target": [t("of most bundles")]},
    ]  # fmt: skip


def test_overlapping_clauses_give_one_edit_that_accepts(app_and_llm) -> None:
    c, llm = app_and_llm
    c.post("/projects", json={"name": "ov", "template": "article"})
    made = c.post("/projects/ov/annotations", json={"annotations": _two_clauses_same_sentence(
        "this should say fibres, and end this sentence after bundles")}).json()["proposals"]  # fmt: skip
    assert len(made) == 1 and made[0]["status"] == "pending" and len(made[0]["edits"]) == 1, made
    assert c.post(f"/projects/ov/proposals/{made[0]['id']}/accept").status_code == 200
    root = Path(c.get("/config").json()["projects"]) / "ov"
    assert (
        "A cap of sclerenchyma fibres sits outside the phloem. Between" in (root / "sections/anatomy.tex").read_text()
    )


def test_overlapping_edits_from_the_model_are_refused(app_and_llm) -> None:
    c, _ = app_and_llm
    c.post("/projects", json={"name": "ov2", "template": "article"})
    made = c.post("/projects/ov2/annotations", json={"annotations": _two_clauses_same_sentence(
        "this should say fibres, overlap please")}).json()["proposals"]  # fmt: skip
    assert len(made) == 1 and made[0]["status"] == "error" and "overlap" in made[0]["error"], made
