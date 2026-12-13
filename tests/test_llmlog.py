"""The model-call log: what was sent and what came back, exactly."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tegel_proef import llmlog
from tegel_proef.llm import RouterLLM
from tegel_proef.projects import ProjectStore
from tegel_proef.server import Settings, create_app

pytest.importorskip("litellm")


def ann(text: str, targets: list[dict[str, Any]]) -> dict[str, Any]:
    return {"id": "urn:stem:u1:0", "type": "Annotation", "body": {"type": "TextualBody", "value": text},
            "target": targets, "stem:utterance": {"id": "u1", "text": text}}  # fmt: skip


def test_a_spoken_edit_is_logged_exactly(tmp_path: Path):
    router = RouterLLM({
        "default": "m",
        "prompt_caching": True,
        "model_list": [{"model_name": "m", "litellm_params": {"model": "anthropic/claude-x", "api_key": "k",
                        "mock_response": "<think>weighing it</think><edit><old>thin cambium</old><new>thin vascular cambium</new></edit>"}}],
    })  # fmt: skip
    c = TestClient(create_app(Settings(projects=str(tmp_path), router=None), llm=router))
    c.post("/projects", json={"name": "paper", "template": "article"})
    src = (tmp_path / "paper/sections/anatomy.tex").read_text()
    a = src.index("thin cambium")
    t = {"stem:kind": "source", "source": "sections/anatomy.tex", "selector": [
        {"type": "TextPositionSelector", "start": a, "end": a + 12}, {"type": "TextQuoteSelector", "exact": "thin cambium"}]}  # fmt: skip
    (prop,) = c.post("/projects/paper/annotations", json={"annotations": [ann("say vascular cambium", [t])]}).json()[
        "proposals"
    ]
    assert prop["status"] == "pending"
    log = c.get("/projects/paper/llm-log").json()
    (row,) = [r for r in log["calls"] if r["purpose"] == "edit"]
    assert row["alias"] == "m" and row["error"] is None and row["first_line"].startswith("What they said")
    e = c.get(f"/projects/paper/llm-log/{row['id']}").json()
    assert e["raw"].startswith("<think>weighing it</think>")  # exactly as received
    assert e["used"].startswith("<edit>")  # what the editor read after removing the reasoning
    system = e["sent"][0]["content"]
    assert isinstance(system, list) and any(b.get("cache_control") for b in system)  # as sent, markers and all
    assert e["params"]["model"] == "m" and e["params"]["temperature"] == 0
    assert c.delete("/projects/paper/llm-log").status_code == 200
    # (background summaries may log a call of their own right after)
    assert not any(r["purpose"] == "edit" for r in c.get("/projects/paper/llm-log").json()["calls"])


def test_purposes_errors_and_switching_off(tmp_path: Path):
    p = ProjectStore(str(tmp_path)).create("t", "article")
    from tegel_proef import regions

    def boom(messages: list[dict[str, Any]], max_tokens: int | None = None) -> str:
        raise RuntimeError("the pool is busy")

    w = llmlog.wrap(p, boom, "x")
    with pytest.raises(RuntimeError):
        w([{"role": "system", "content": regions.PLAN_SYSTEM}, {"role": "user", "content": "hi"}], max_tokens=50)
    (e,) = llmlog.entries(p)
    assert (
        e["purpose"] == "routing"
        and e["error"] == "RuntimeError: the pool is busy"
        and e["params"] == {"max_tokens": 50}
    )
    from tegel_proef import ctxconfig

    ctxconfig.save(p, {"llm_log": {"enabled": False}})
    with pytest.raises(RuntimeError):
        w([{"role": "user", "content": "again"}])
    assert len(llmlog.entries(p)) == 1
