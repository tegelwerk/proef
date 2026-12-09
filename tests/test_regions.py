"""Edits bigger than a selection: named sections, the abstract, insertion
points, Inbox material, routing, guardrails."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from glossy_tex import inbox
from glossy_tex import regions as rg
from glossy_tex.projects import ProjectStore
from glossy_tex.server import Settings, create_app


class RegionLLM:
    """Answers region requests with scripted <text> replies, keyed on what was said;
    answers routing requests with a scripted <where/>."""

    def __init__(self, texts: dict[str, str], route: str = '<where region="none"/>'):
        self.texts, self.route = texts, route
        self.seen: list[dict[str, Any]] = []
        self.default = "scripted"
        self.aliases = ["scripted"]
        self.caching = True

    def describe(self) -> dict[str, Any]:
        return {"mock": True, "default": "scripted", "aliases": [{"alias": "scripted", "model": "test"}]}

    def completer(self, alias: str | None = None):
        def complete(messages: list[dict[str, Any]], max_tokens: int | None = None) -> str:
            self.seen.append({"messages": messages, "max_tokens": max_tokens})
            sysc = messages[0]["content"]
            if sysc == rg.PLAN_SYSTEM:
                return self.route
            if isinstance(sysc, str) and sysc == inbox.DIGEST_SYSTEM:
                return "digest notes"
            said = messages[-1]["content"].split("\n", 1)[0]
            for key, text in sorted(self.texts.items(), key=lambda kv: -len(kv[0])):
                if key in said:
                    return text
            return "<note>nothing to do</note>"

        return complete


def remark(text: str, targets: list[dict[str, Any]] | None = None, uid: str = "u1") -> dict[str, Any]:
    return {
        "id": f"urn:glossy:{uid}:0",
        "type": "Annotation",
        "body": {"type": "TextualBody", "value": text},
        "target": targets or [],
        "glossy:utterance": {"id": uid, "text": text},
    }


@pytest.fixture
def env(tmp_path: Path):
    def make(llm: RegionLLM):
        app = create_app(Settings(projects=str(tmp_path), router=None), llm=llm)  # type: ignore[arg-type]
        c = TestClient(app)
        assert c.post("/projects", json={"name": "paper", "template": "article"}).status_code == 200
        return c, ProjectStore(str(tmp_path)).get("paper")

    return make


def test_resolve_names_sections_abstract_and_paragraphs(tmp_path: Path):
    p = ProjectStore(str(tmp_path)).create("t", "article")
    assert rg.resolve(p, "summarize section 2").label == "section 2 Anatomy"  # type: ignore[union-attr]
    assert rg.resolve(p, "tighten section two").file == "sections/anatomy.tex"  # type: ignore[union-attr]
    assert rg.resolve(p, "expand the introduction").label == "section 1 Introduction"  # type: ignore[union-attr]
    ab = rg.resolve(p, "condense the abstract to 20 words")
    assert (
        ab
        and ab.label == "the abstract"
        and "Micro-CT shows" in p.root.joinpath("main.tex").read_text()[ab.start : ab.end]
    )  # noqa: E501
    para = rg.resolve(p, "rewrite the first paragraph of the anatomy section")
    assert para and para.label.startswith("paragraph 1 of section 2")
    imaging = rg.resolve(p, "shorten the imaging section")
    src = p.root.joinpath("main.tex").read_text()
    assert imaging and src[imaging.start : imaging.end].rstrip().endswith("\\end{figure}")  # stops at the bibliography
    assert rg.resolve(p, "fix the typo") is None
    assert rg.detect_op("summarize section 2") == "summarize"
    assert rg.detect_where("add a paragraph at the end of the imaging section", "draft") == "end"
    assert rg.detect_where("expand the introduction", "expand") == "replace"


def test_summarize_named_section_replaces_its_body(env):
    c, p = env(
        RegionLLM(
            {"summarize section 2": "<text>\nThe petiole is short.\n\\label{fig:section}\n</text><note>cut</note>"}
        )
    )
    r = c.post("/projects/paper/annotations", json={"annotations": [remark("summarize section 2")]}).json()
    (prop,) = r["proposals"]
    assert prop["status"] == "pending", prop
    assert prop["kind"] == "region" and prop["region"] == "section 2 Anatomy" and prop["op"] == "summarize"
    # dropped citations of the old text are flagged
    assert any("dropped" in w for w in prop["warnings"]) or prop["warnings"] == []
    assert c.post(f"/projects/paper/proposals/{prop['id']}/accept").status_code == 200
    text = p.root.joinpath("sections/anatomy.tex").read_text()
    assert text.startswith("\\section{Anatomy}")  # the heading stays
    assert "The petiole is short." in text and "tyloses" not in text


def test_guardrails_flag_lost_labels_and_unknown_citations(env):
    c, _ = env(RegionLLM({"summarize section 2": "<text>Short, see~\\cite{madeup2024}.</text>"}))
    (prop,) = c.post("/projects/paper/annotations", json={"annotations": [remark("summarize section 2")]}).json()[
        "proposals"
    ]
    w = " ".join(prop["warnings"])
    assert "dropped label(s): fig:section" in w
    assert "not in the bibliography: madeup2024" in w


def test_insert_at_end_of_section_keeps_the_section(env):
    c, p = env(RegionLLM({"add a paragraph": "<text>A new closing paragraph.</text>"}))
    before = p.root.joinpath("main.tex").read_text()
    (prop,) = c.post(
        "/projects/paper/annotations",
        json={"annotations": [remark("add a paragraph at the end of the introduction")]},
    ).json()["proposals"]
    assert prop["where"] == "end" and prop["status"] == "pending"
    c.post(f"/projects/paper/proposals/{prop['id']}/accept")
    after = p.root.joinpath("main.tex").read_text()
    assert after.replace("\n\nA new closing paragraph.", "") == before
    assert "pointing at them.\n\nA new closing paragraph.\n\n\\input" in after


def test_inbox_material_goes_in_its_own_cached_block(env):
    llm = RegionLLM({"inbox 1": "<text>Tyloses block old vessels.</text>"})
    c, p = env(llm)
    item = c.post("/projects/paper/inbox", json={"text": "Reviewer notes: tyloses form in old vessels.\nMore."}).json()
    assert item["name"] == "inbox 1" and item["words"] == 8
    assert not (p.root / ".glossy-tex/inbox").is_relative_to(p.root / "sections")
    (prop,) = c.post(
        "/projects/paper/annotations",
        json={"annotations": [remark("summarize inbox 1 at the end of the anatomy section")]},
    ).json()["proposals"]
    assert prop["status"] == "pending" and prop["material"] == ["inbox 1"]
    system = llm.seen[-1]["messages"][0]["content"]
    blocks = [b for b in system if "Material supplied" in b["text"]]
    assert blocks and "tyloses form in old vessels" in blocks[0]["text"] and blocks[0].get("cache_control")
    # the inbox stays out of git
    assert ".glossy-tex/inbox" not in "".join(str(v) for v in p.history(5)[0].values())
    assert c.get("/projects/paper/inbox").json()[0]["id"] == item["id"]
    assert c.delete(f"/projects/paper/inbox/{item['id']}").status_code == 200
    assert c.get("/projects/paper/inbox").json() == []


def test_clicked_inbox_item_and_cursor_here(env):
    c, p = env(RegionLLM({"put this here": "<text>From the notes.</text>"}))
    item = c.post("/projects/paper/inbox", json={"text": "notes"}).json()
    src = p.root.joinpath("main.tex").read_text()
    pos = src.index("Annotating these volumes")
    targets = [
        {"glossy:kind": "inbox", "glossy:item": item["id"]},
        {"glossy:kind": "cursor", "source": "main.tex", "glossy:position": pos},
    ]
    (prop,) = c.post("/projects/paper/annotations", json={"annotations": [remark("put this here", targets)]}).json()[
        "proposals"
    ]
    assert prop["status"] == "pending", prop
    c.post(f"/projects/paper/proposals/{prop['id']}/accept")
    assert "pointing at them.\n\nFrom the notes.\n\n\\input" in p.root.joinpath("main.tex").read_text()


def test_large_selection_is_rewritten_as_a_region(env):
    c, p = env(RegionLLM({"tighten": "<text>One short paragraph.</text>"}))
    src = p.root.joinpath("sections/anatomy.tex").read_text()
    a = src.index("The petiole joins")
    b = src.index("tyloses.") + len("tyloses.")
    t = {"glossy:kind": "source", "source": "sections/anatomy.tex", "selector": [
        {"type": "TextPositionSelector", "start": a, "end": b},
        {"type": "TextQuoteSelector", "exact": src[a:b]},
    ]}  # fmt: skip
    (prop,) = c.post("/projects/paper/annotations", json={"annotations": [remark("tighten this", [t])]}).json()[
        "proposals"
    ]
    assert prop["kind"] == "region" and prop["region"] == "the marked text" and prop["status"] == "pending"


def test_router_picks_the_part_when_nothing_is_named(env):
    c, p = env(
        RegionLLM(
            {"part about tissues": "<text>Tissues, briefly.</text>"},
            route='<where region="R3" at="replace" op="summarize"/>',
        )
    )
    (prop,) = c.post(
        "/projects/paper/annotations", json={"annotations": [remark("make the part about tissues shorter")]}
    ).json()["proposals"]
    assert prop["region"] == "section 2 Anatomy" and prop["status"] == "pending"


def test_unroutable_remark_says_how_to_name_a_place(env):
    c, _ = env(RegionLLM({}))
    (prop,) = c.post("/projects/paper/annotations", json={"annotations": [remark("hmm okay")]}).json()["proposals"]
    assert prop["status"] == "failed" and "section 2" in prop["error"]


def test_cut_off_reply_is_an_error_not_a_half_edit(env):
    c, _ = env(RegionLLM({"expand section 2": "<text>A long text that never"}))
    (prop,) = c.post("/projects/paper/annotations", json={"annotations": [remark("expand section 2")]}).json()[
        "proposals"
    ]
    assert prop["status"] == "error" and "cut off" in prop["error"]


def test_output_budget_scales_and_huge_regions_are_refused(env, monkeypatch):
    llm = RegionLLM({"expand section 2": "<text>x</text>"})
    c, _ = env(llm)
    c.post("/projects/paper/annotations", json={"annotations": [remark("expand section 2")]})
    assert llm.seen[-1]["max_tokens"] > 1500
    monkeypatch.setattr(rg, "OUTPUT_CAP", 500)
    (prop,) = c.post(
        "/projects/paper/annotations", json={"annotations": [remark("expand section 2", uid="u2")]}
    ).json()["proposals"]
    assert prop["status"] == "error" and "too long" in prop["error"]


def test_long_material_is_digested_once(env, monkeypatch):
    monkeypatch.setattr(inbox, "CHUNK_CHARS", 800)
    llm = RegionLLM({"inbox 1": "<text>Summary.</text>"})
    c, p = env(llm)
    c.put("/projects/paper/context-config", json={"config": {"inbox": {"material_chars": 1000}}})
    c.post("/projects/paper/inbox", json={"text": "word " * 600})
    c.post(
        "/projects/paper/annotations",
        json={"annotations": [remark("summarize inbox 1 at the end of the introduction")]},
    )
    digests = [s for s in llm.seen if s["messages"][0]["content"] == inbox.DIGEST_SYSTEM]
    assert len(digests) == 4  # 3000 characters in parts of 800
    c.post(
        "/projects/paper/annotations",
        json={"annotations": [remark("summarize inbox 1 at the end of the introduction", uid="u2")]},
    )
    assert len([s for s in llm.seen if s["messages"][0]["content"] == inbox.DIGEST_SYSTEM]) == 4  # reused


def test_anchored_edit_is_unique():
    src = "same\n\nsame\n\nsame end"
    e = rg.anchored_edit(src, 6, 10, "new")
    assert src.count(e["old"]) == 1
    assert src.replace(e["old"], e["new"]) == "same\n\nnew\n\nsame end"
