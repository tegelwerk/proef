"""Paper and section summaries, and the focus block sent with every request."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from glossy_tex import ctxconfig
from glossy_tex import summaries as sm
from glossy_tex.projects import ProjectStore
from glossy_tex.server import Settings, create_app


class SumLLM:
    """Writes numbered summaries; answers edits with a note; records every request."""

    def __init__(self) -> None:
        self.default, self.aliases, self.caching = "m", ["m"], True
        self.summary_calls: list[str] = []
        self.edit_requests: list[list[dict[str, Any]]] = []

    def describe(self) -> dict[str, Any]:
        return {"mock": True, "default": "m", "aliases": [{"alias": "m", "model": "test"}]}

    def summary_completer(self):
        def complete(messages: list[dict[str, Any]], max_tokens: int | None = None) -> str:
            user = messages[-1]["content"]
            self.summary_calls.append(user.split("\n", 1)[0])
            if messages[0]["content"] == sm.PAPER_SYSTEM:
                return "PAPER SUMMARY: petiole anatomy for annotation."
            return f"SUMMARY of {user.split(chr(10), 1)[0]}"

        return complete

    def completer(self, alias: str | None = None):
        def complete(messages: list[dict[str, Any]], max_tokens: int | None = None) -> str:
            self.edit_requests.append(messages)
            return "<note>ok</note>"

        return complete


def test_summaries_are_written_once_and_redone_only_for_changed_sections(tmp_path: Path):
    p = ProjectStore(str(tmp_path)).create("t", "article")
    llm = SumLLM()
    st = sm.refresh(p, llm.summary_completer())
    assert [r["label"] for r in st["sections"]] == ["1 Introduction", "2 Anatomy", "3 Imaging"]
    assert all(r["status"] == "current" for r in st["sections"]) and st["paper_status"] == "current"
    assert len(llm.summary_calls) == 4  # three sections and the paper
    sm.refresh(p, llm.summary_completer())
    assert len(llm.summary_calls) == 4  # nothing changed, nothing asked
    f = p.root / "sections/anatomy.tex"
    f.write_text(f.read_text().replace("tyloses.", "tyloses, which block them."))
    st = sm.state(p)
    assert [r["status"] for r in st["sections"]] == ["current", "stale", "current"]
    assert "written for an earlier version" in sm.render(p)
    sm.refresh(p, llm.summary_completer())
    assert llm.summary_calls[4:] == ["Section 2 Anatomy:", "Title: Petiole anatomy for micro-CT annotation"]
    assert not sm.needs_refresh(p)


def test_every_edit_request_carries_summaries_and_where_the_passage_is(tmp_path: Path):
    llm = SumLLM()
    c = TestClient(create_app(Settings(projects=str(tmp_path), router=None), llm=llm))  # type: ignore[arg-type]
    c.post("/projects", json={"name": "paper", "template": "article"})
    assert c.post("/projects/paper/summaries/refresh?wait=true").json()["paper_status"] == "current"
    src = (tmp_path / "paper/sections/anatomy.tex").read_text()
    a = src.index("thin cambium")
    t = {"glossy:kind": "source", "source": "sections/anatomy.tex", "selector": [
        {"type": "TextPositionSelector", "start": a, "end": a + 12},
        {"type": "TextQuoteSelector", "exact": src[a : a + 12]},
    ]}  # fmt: skip
    ann = {"id": "urn:glossy:u1:0", "type": "Annotation", "body": {"type": "TextualBody", "value": "fix this"},
           "target": [t], "glossy:utterance": {"id": "u1", "text": "fix this"}}  # fmt: skip
    c.post("/projects/paper/annotations", json={"annotations": [ann]})
    system = llm.edit_requests[-1][0]["content"]
    cached = [b for b in system if b.get("cache_control")]
    assert "PAPER SUMMARY" in cached[-1]["text"] and "Section 2 Anatomy: SUMMARY" in cached[-1]["text"]
    focus = next(b["text"] for b in system if b["text"].startswith("# Where this is"))
    assert "section 2 Anatomy" in focus and "the whole section" in focus
    assert "⟦PASSAGE⟧thin cambium⟦/PASSAGE⟧" in focus and "tyloses" in focus  # the rest of the section
    assert "PAPER SUMMARY" in c.get("/projects/paper/context").json()["paper"]


def test_long_sections_send_the_paragraphs_around_the_passage(tmp_path: Path):
    p = ProjectStore(str(tmp_path)).create("t", "article")
    ctxconfig.save(p, {"focus": {"around_chars": 500}})
    src = (p.root / "sections/anatomy.tex").read_text()
    a = src.index("thin cambium")
    out = sm.focus(p, "sections/anatomy.tex", a, a + 12)
    assert "the paragraphs around the passage" in out and "⟦PASSAGE⟧thin cambium" in out
    assert len(out) < 500 + 600
    ctxconfig.save(p, {"focus": {"enabled": False}})
    assert sm.focus(p, "sections/anatomy.tex", a, a + 12) == ""


def test_mock_model_writes_no_summaries(tmp_path: Path):
    c = TestClient(create_app(Settings(projects=str(tmp_path), router=None)))
    c.post("/projects", json={"name": "paper", "template": "article"})
    assert c.post("/projects/paper/summaries/refresh").status_code == 400
    assert c.get("/projects/paper/summaries").json()["paper_status"] == "missing"


def test_config_file_and_endpoint(tmp_path: Path):
    llm = SumLLM()
    c = TestClient(create_app(Settings(projects=str(tmp_path), router=None), llm=llm))  # type: ignore[arg-type]
    c.post("/projects", json={"name": "paper", "template": "article"})
    p = ProjectStore(str(tmp_path)).get("paper")
    assert (p.root / "glossy-context.yaml").exists()  # new projects get the defaults, commented
    got = c.get("/projects/paper/context-config").json()
    assert got["config"]["summaries"]["section_words"] == 90 and got["problems"] == []
    r = c.put(
        "/projects/paper/context-config",
        json={
            "config": {"summaries": {"section_words": 9999, "enabled": "no"}, "map": {"enabled": False}, "bogus": {}}
        },
    ).json()
    assert r["config"]["summaries"]["section_words"] == 400 and r["config"]["summaries"]["enabled"] is False
    text = (p.root / "glossy-context.yaml").read_text()
    assert "section_words: 400" in text and "# a summary of the paper" in text
    ctx = c.get("/projects/paper/context").json()
    assert ctx["paper"] == ""  # map and summaries both off
    # a hand-edited file with a typo still loads, with the problem reported
    (p.root / "glossy-context.yaml").write_text("decisions:\n  count: 3\n  cout: 4\n")
    got = c.get("/projects/paper/context-config").json()
    assert got["config"]["decisions"]["count"] == 3 and got["problems"] == ["unknown key decisions.cout"]


def test_changing_summary_length_redoes_summaries(tmp_path: Path):
    p = ProjectStore(str(tmp_path)).create("t", "article")
    llm = SumLLM()
    sm.refresh(p, llm.summary_completer())
    ctxconfig.save(p, {"summaries": {"section_words": 40}})
    assert sm.needs_refresh(p)
    sm.refresh(p, llm.summary_completer())
    assert len(llm.summary_calls) == 8 and not sm.needs_refresh(p)


def test_paper_model_is_used_unless_the_browser_picks_another(tmp_path: Path):
    llm = SumLLM()
    llm.aliases = ["m", "other"]
    used: list[str | None] = []
    real = llm.completer

    def completer(alias: str | None = None):
        used.append(alias)
        return real(alias)

    llm.completer = completer  # type: ignore[method-assign]
    c = TestClient(create_app(Settings(projects=str(tmp_path), router=None), llm=llm))  # type: ignore[arg-type]
    c.post("/projects", json={"name": "paper", "template": "article"})
    ann = {"id": "urn:glossy:u1:0", "type": "Annotation", "body": {"type": "TextualBody", "value": "summarize section 2"},
           "target": [], "glossy:utterance": {"id": "u1", "text": "summarize section 2"}}  # fmt: skip
    c.post("/projects/paper/annotations", json={"annotations": [ann]})
    c.put("/projects/paper/context-config", json={"config": {"model": {"edits": "other"}}})
    c.post("/projects/paper/annotations", json={"annotations": [ann]})
    c.post("/projects/paper/annotations", json={"annotations": [ann], "model": "m"})
    assert used == [None, "other", "m"]
