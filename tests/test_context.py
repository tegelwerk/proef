from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tegel_proef import context as ctx
from tegel_proef import latex as lx
from tegel_proef import proposals as props
from tegel_proef.compile import compile_project
from tegel_proef.llm import Completer, RouterLLM, strip_cache_control
from tegel_proef.projects import ProjectStore


@pytest.fixture
def project(tmp_path: Path):
    return ProjectStore(tmp_path).create("paper", "article")


def test_new_projects_get_a_style_file(project) -> None:
    assert (project.root / "proef-style.md").read_text().startswith("# House style")
    assert ctx.style(project) == (project.root / "proef-style.md").read_text()
    assert any(f["path"] == "proef-style.md" for f in project.files())  # editable in the editor


def test_paper_map_follows_inputs_and_lists_what_the_model_needs(project) -> None:
    m = ctx.paper_map(project)
    assert "Files in reading order: main.tex, sections/anatomy.tex" in m
    assert "Title: Petiole anatomy for micro-CT annotation" in m
    # in reading order: \\input{sections/anatomy} comes between Introduction and Imaging
    outline = m.split("Outline:\n")[1].split("\n\n")[0].splitlines()
    assert [ln.split("  [")[0] for ln in outline] == ["- 1 Introduction", "- 2 Anatomy", "- 3 Imaging"]
    assert outline[1].endswith("[sections/anatomy.tex:1]")
    assert "Figure ? \\label{fig:section}: Schematic cross-section of a grapevine petiole" in m
    assert "\\vv -> \\textit{Vitis vinifera}" in m
    assert "- esau: Esau 1977. Anatomy of Seed Plants" in m
    assert "- evert: Evert 2006. Esau's Plant Anatomy" in m
    assert "Bibliography (2 entries" in m


@pytest.mark.skipif(not shutil.which("latexmk"), reason="needs TeX")
def test_figure_numbers_come_from_the_last_compile(project) -> None:
    assert compile_project(project)["ok"]
    m = ctx.paper_map(project)
    assert "Figure 1 \\label{fig:section}" in m and "Figure 2 \\label{fig:vessels}" in m
    assert "- 1 Introduction" in m and "- 2 Anatomy" in m


def test_map_is_rebuilt_only_when_a_source_changes(project) -> None:
    a = ctx.paper_map(project)
    assert ctx.paper_map(project) is a  # cached
    f = project.root / "main.tex"
    f.write_text(f.read_text().replace("\\section{Imaging}", "\\section{Imaging and reconstruction}"))
    import os
    import time

    os.utime(f, (time.time() + 5, time.time() + 5))
    b = ctx.paper_map(project)
    assert "Imaging and reconstruction" in b and b is not a


def test_decisions_list_recent_accepts_and_rejects(project) -> None:
    store = {
        "a": {"status": "accepted", "accepted": 2, "created": 1, "instruction": "say fibres",
              "edits": [{"old": "fibers sits", "new": "fibres sit"}]},
        "b": {"status": "rejected", "decided": 3, "created": 1, "instruction": "make it bold",
              "edits": [{"old": "\\emph{x}", "new": "\\textbf{x}"}]},
        "c": {"status": "pending", "created": 4, "instruction": "not decided"},
    }  # fmt: skip
    project.save_proposals(store)
    d = ctx.decisions(project)
    assert d.splitlines() == [
        "- accepted: “say fibres”: 'fibers sits' -> 'fibres sit'",
        "- rejected: “make it bold”: '\\emph{x}' -> '\\textbf{x}'",
    ]


def test_system_message_puts_the_cache_breakpoint_after_the_map() -> None:
    c = lx.PaperContext(style="Short sentences.", paper="Outline: ...", decisions="- accepted: ...")
    sm = lx.system_message(c)
    blocks = sm["content"]
    assert "House style" in blocks[0]["text"] and "Short sentences." in blocks[0]["text"]
    assert "cache_control" not in blocks[0]
    assert blocks[1]["text"].startswith("# Map of the whole paper") and blocks[1]["cache_control"] == {
        "type": "ephemeral"
    }
    assert blocks[2]["text"].startswith("# Recent decisions") and "cache_control" not in blocks[2]
    off = lx.system_message(lx.PaperContext(style="x", paper="y", cache=False))
    assert all("cache_control" not in b for b in off["content"])
    assert lx.system_message(None) == {"role": "system", "content": lx.SYSTEM}
    assert all("cache_control" not in b for b in strip_cache_control([sm])[0]["content"])


def test_context_reaches_the_model_and_usage_is_recorded(project) -> None:
    seen = []

    def fn(messages):
        seen.append(messages)
        return json.dumps({"edits": [], "note": "ok"}), {
            "prompt_tokens": 1200,
            "completion_tokens": 20,
            "cached_tokens": 1000,
        }

    comp = Completer(fn)
    ann = {"body": {"value": "is this right?"}, "target": [{"stem:kind": "text", "selector": [
        {"type": "FragmentSelector", "value": "page=1", "refinedBy": {"type": "TextQuoteSelector", "exact": "fibers"}}]}]}  # fmt: skip
    made = props.propose_all(project, [ann], comp, "frontier", paper=ctx.paper_context(project))
    system = seen[0][0]["content"]
    assert any("Map of the whole paper" in b["text"] for b in system)
    assert made[0]["status"] == "note" and made[0]["usage"]["cached_tokens"] == 1000


def test_router_usage_comes_back_through_litellm() -> None:
    pytest.importorskip("litellm")
    r = RouterLLM({"model_list": [{"model_name": "frontier", "litellm_params": {
        "model": "anthropic/claude-sonnet-4-5", "api_key": "test", "mock_response": '{"edits": [], "note": "x"}'}}]})  # fmt: skip
    comp = r.completer()
    msgs = [lx.system_message(lx.PaperContext(style="s", paper="p")), {"role": "user", "content": "hi"}]
    assert json.loads(comp(msgs))["note"] == "x"
    assert comp.calls[0]["alias"] == "frontier" and "prompt_tokens" in comp.calls[0]
    assert (
        r.caching is True
        and RouterLLM({"prompt_caching": False, "model_list": r.config["model_list"]}).caching is False
    )
