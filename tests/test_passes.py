"""Whole-paper passes: what is sent, the saved report, its action items."""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tegel_proef import llmlog
from tegel_proef import passes as pa
from tegel_proef.projects import ProjectStore
from tegel_proef.server import Settings, create_app

REPORT = """Sure, here is the report.

## Summary
The numbers mostly agree; two places do not.

## Action items
- [ ] `sections/anatomy.tex:3` **Use one name for the cambium.** It is called two things.
- [ ] `general` **Define every acronym once.** Some are defined twice.
- [ ] **Check the abstract's count.** It differs from Results.

## Feedback
### Numbers
All fine apart from the count.
"""


class PassLLM:
    """Answers a pass with REPORT and keeps what it was sent."""

    def __init__(self, reply: str = REPORT, delay: float = 0.0) -> None:
        self.default, self.aliases, self.caching = "m", ["m", "best"], False
        self.sent: list[list[dict[str, Any]]] = []
        self.reply, self.delay, self.used = reply, delay, []

    def describe(self) -> dict[str, Any]:
        return {"mock": True, "default": "m", "aliases": [{"alias": a, "model": "t"} for a in self.aliases]}

    def completer(self, alias: str | None = None):
        def complete(messages: list[dict[str, Any]], max_tokens: int | None = None) -> str:
            self.sent.append(messages)
            self.used.append(alias)
            time.sleep(self.delay)
            return self.reply

        return complete


def _app(tmp_path: Path, llm: PassLLM) -> tuple[TestClient, Any]:
    c = TestClient(create_app(Settings(projects=str(tmp_path / "projects"), router=None), llm=llm))  # type: ignore[arg-type]
    c.post("/projects", json={"name": "paper", "template": "article"})
    return c, ProjectStore(tmp_path / "projects").get("paper")


def test_a_pass_sends_the_numbered_paper_and_saves_the_report(tmp_path: Path):
    llm = PassLLM()
    c, p = _app(tmp_path, llm)
    r = c.post("/projects/paper/passes?wait=true", json={"preset": "consistency"}).json()
    assert r["status"] == "done", r
    system, user = llm.sent[0]
    assert "file:line" in system["content"]
    text = user["content"][-1]["text"]
    assert "Do a consistency pass" in text
    assert "=== file: main.tex ===" in text and "\n1| \\documentclass" in text
    assert llm.used == ["best"]  # the strongest model, when the router has one
    # the report: header, then from the first heading on (chatter dropped)
    assert r["report"].startswith("# Consistency pass: paper")
    assert "Sure, here is" not in r["report"] and "## Action items" in r["report"]
    items = r["items"]
    assert [i["where"] for i in items] == ["sections/anatomy.tex:3", "general", None]
    assert items[0]["file"] == "sections/anatomy.tex" and items[0]["line"] == 3
    assert items[0]["text"].startswith("**Use one name")
    # listed, ticked, downloaded, deleted
    lst = c.get("/projects/paper/passes").json()
    assert [x["key"] for x in lst["presets"]] == ["consistency", "mock_review", "clarity", "custom"]
    assert lst["passes"][0]["items_total"] == 3 and lst["passes"][0]["items_done"] == 0
    after = c.put(f"/projects/paper/passes/{r['id']}/items/1", json={"done": True}).json()
    assert [i["done"] for i in after["items"]] == [False, True, False]
    assert c.get("/projects/paper/passes").json()["passes"][0]["items_done"] == 1
    md = c.get(f"/projects/paper/passes/{r['id']}/report.md")
    assert md.headers["content-type"].startswith("text/markdown") and "attachment" in md.headers["content-disposition"]
    assert md.text == c.get(f"/projects/paper/passes/{r['id']}").json()["report"]
    assert "- [x] `general`" in md.text and "- [ ] `sections/anatomy.tex:3`" in md.text  # the ticks so far
    assert c.delete(f"/projects/paper/passes/{r['id']}").status_code == 200
    assert c.get(f"/projects/paper/passes/{r['id']}").status_code == 404
    assert c.get("/projects/paper/passes/../../etc").status_code == 404


def test_custom_prompt_and_the_pdf(tmp_path: Path):
    llm = PassLLM()
    c, p = _app(tmp_path, llm)
    assert c.post("/projects/paper/passes", json={"preset": "custom"}).status_code == 400  # nothing asked
    r = c.post("/projects/paper/passes", json={"preset": "custom", "prompt": "x", "with_pdf": True})
    assert r.status_code == 400 and "compile first" in r.json()["detail"]
    p.build.mkdir(exist_ok=True)
    p.pdf.write_bytes(b"%PDF-1.5 tiny")
    r = c.post(
        "/projects/paper/passes?wait=true", json={"preset": "custom", "prompt": "Is the title right?", "with_pdf": True}
    )
    assert r.json()["status"] == "done"
    blocks = llm.sent[-1][-1]["content"]
    assert blocks[0]["type"] == "file" and blocks[0]["file"]["file_data"].startswith("data:application/pdf;base64,")
    assert "Is the title right?" in blocks[-1]["text"]
    # the model-call log keeps the PDF's size, not its bytes
    logged = (
        llmlog.entries(p)[0]
        if hasattr(llmlog, "entries")
        else json.loads((p.root / ".proef/llm-log.jsonl").read_text().splitlines()[-1])
    )
    assert "base64" not in json.dumps(logged["sent"]) and "attached file" in json.dumps(logged["sent"])


def test_one_pass_at_a_time_and_a_failure_is_kept(tmp_path: Path):
    llm = PassLLM(delay=1.0)
    c, p = _app(tmp_path, llm)
    first = c.post("/projects/paper/passes", json={"preset": "mock_review"}).json()
    assert first["status"] == "running"
    assert c.post("/projects/paper/passes", json={"preset": "clarity"}).status_code == 400
    assert c.get("/projects/paper/passes").json()["running"] == first["id"]
    for _ in range(50):
        if c.get(f"/projects/paper/passes/{first['id']}").json()["status"] != "running":
            break
        time.sleep(0.1)
    assert c.get(f"/projects/paper/passes/{first['id']}").json()["status"] == "done"

    class Broken(PassLLM):
        def completer(self, alias=None):
            def complete(messages, max_tokens=None):
                raise RuntimeError("context too long")

            return complete

    c2, _ = _app(tmp_path / "b", Broken())
    r = c2.post("/projects/paper/passes?wait=true", json={"preset": "consistency"}).json()
    assert r["status"] == "failed" and "context too long" in r["error"]


def test_action_items_parsing():
    items = pa.action_items(REPORT + "\n## Other\n- [ ] `x.tex:1` not an action item\n")
    assert len(items) == 3
    assert pa.action_items("- [x] `a.tex:2` done\n") == []  # only under ## Action items
    done = pa.action_items("## Action items\n- [x] `a.tex:2-5` **Done already.**\n")
    assert done[0]["done"] and done[0]["line"] == 2


@pytest.mark.skipif(not shutil.which("git"), reason="git")
def test_a_pass_records_the_version_it_read(tmp_path: Path):
    c, p = _app(tmp_path, PassLLM())
    r = c.post("/projects/paper/passes?wait=true", json={"preset": "consistency"}).json()
    assert r["commit"] == p.history(1)[0]["id"]
    assert r["commit"][:8] in r["report"]


def test_passes_get_their_own_time_limit_and_no_retries(tmp_path: Path):
    """The router's 120 s and 2 retries suit an edit; a whole paper gets timeout_s and
    passes.retries, and a timeout is reported in plain words."""
    from tegel_proef.llm import RouterLLM

    seen: dict[str, Any] = {}

    class FakeRouter:
        def completion(self, **kw):
            seen.update(kw)
            raise TimeoutError("Request timed out")

    r = RouterLLM({"model_list": [{"model_name": "best", "litellm_params": {"model": "x/y"}}]})
    r._router = FakeRouter()
    r.aliases = ["best"]
    c, p = _app(tmp_path, PassLLM())
    app = create_app(Settings(projects=str(tmp_path / "projects"), router=None), llm=r)  # type: ignore[arg-type]
    c = TestClient(app)
    out = c.post("/projects/paper/passes?wait=true", json={"preset": "consistency"}).json()
    assert seen["timeout"] == 900 and seen["num_retries"] == 0
    assert out["status"] == "failed" and "did not answer within 900 s" in out["error"]
    # the failed call is in the model-call log, with its error
    last = json.loads((p.root / ".proef/llm-log.jsonl").read_text().splitlines()[-1])
    assert last["purpose"] == "paper pass" and "timed out" in last["error"]
    assert c.get("/projects/paper/passes").json()["timeout_s"] == 900


def test_proef_gives_up_a_hanging_call_itself_and_keeps_a_late_answer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A proxy that keeps the line open defeats the HTTP timeout: proef's own deadline
    gives the pass up, frees the paper for another pass, and a late answer still lands."""
    from tegel_proef import ctxconfig

    real = ctxconfig.load

    def short(p):
        cfg = real(p)
        cfg["passes"]["timeout_s"] = 1
        return cfg

    monkeypatch.setattr(ctxconfig, "load", short)
    monkeypatch.setattr(pa, "GRACE", 0.2)
    llm = PassLLM(delay=3.0)
    c, p = _app(tmp_path, llm)
    r = c.post("/projects/paper/passes?wait=true", json={"preset": "consistency"}).json()
    assert r["status"] == "failed" and "no complete answer within 1 s" in r["error"]
    assert c.get("/projects/paper/passes").json()["running"] is None  # free for another pass
    for _ in range(40):  # the call ends after 3 s: its report still lands, marked late
        late = c.get(f"/projects/paper/passes/{r['id']}").json()
        if late["status"] == "done":
            break
        time.sleep(0.1)
    assert late["status"] == "done" and late["late"] and late["error"] is None and "## Action items" in late["report"]


def test_cancel_and_a_pass_cut_off_by_a_restart(tmp_path: Path):
    llm = PassLLM(delay=2.0)
    c, p = _app(tmp_path, llm)
    r = c.post("/projects/paper/passes", json={"preset": "consistency"}).json()
    out = c.post(f"/projects/paper/passes/{r['id']}/cancel").json()
    assert out["status"] == "failed" and out["error"] == "cancelled by the author"
    assert c.get("/projects/paper/passes").json()["running"] is None
    # a pass file left "running" by an editor that stopped
    f = p.root / ".proef/passes" / f"{r['id']}.json"
    m = json.loads(f.read_text())
    m.update(status="running", error=None)
    f.write_text(json.dumps(m))
    time.sleep(2.5)  # the cancelled call's own answer arrives meanwhile
    got = c.get(f"/projects/paper/passes/{r['id']}").json()
    assert got["status"] in ("done", "failed")
    if got["status"] == "failed":
        assert "interrupted" in got["error"]


def test_the_router_streams_when_a_pass_listens():
    from tegel_proef import llm as lm

    class Chunk:
        def __init__(self, text=None, usage=None, finish=None):
            delta = type("D", (), {"content": text})()
            self.choices = (
                [type("C", (), {"delta": delta, "finish_reason": finish})()] if text is not None or finish else []
            )
            self.usage, self.model = usage, "served/model"

    seen: dict[str, Any] = {}

    class Router:
        def completion(self, **kw):
            seen.update(kw)
            if kw.get("stream"):
                return iter([Chunk("## Sum"), Chunk("mary\nok"), Chunk(finish="stop"), Chunk(usage=None)])
            raise AssertionError("not streamed")

    r = lm.RouterLLM({"model_list": [{"model_name": "best", "litellm_params": {"model": "x/y"}}]})
    r._router = Router()
    heard: list[int] = []
    lm.progress_sink.fn = heard.append
    try:
        text = r.completer("best", timeout=5, retries=0)([{"role": "user", "content": "hi"}], max_tokens=100)
    finally:
        lm.progress_sink.fn = None
    assert text == "## Summary\nok" and heard == [6, 13] and seen["stream"] is True and seen["timeout"] == 5
