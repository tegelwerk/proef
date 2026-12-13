"""Looking over recent changes: follow-ups and house-style rules as proposals."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from tegel_proef import ctxconfig
from tegel_proef import sweep as sw
from tegel_proef.projects import ProjectStore
from tegel_proef.server import Settings, create_app

REPLY = """<follow_up><file>sections/anatomy.tex</file><old>thin cambium</old><new>thin vascular cambium</new><why>vascular cambium in the introduction</why></follow_up>
<follow_up><file>sections/anatomy.tex</file><old>the</old><new>THE</new><why>ambiguous</why></follow_up>
<follow_up><file>../outside.tex</file><old>x</old><new>y</new><why>outside</why></follow_up>
<rule><text>Say "vascular cambium", not "cambium"</text><why>changed in the introduction</why></rule>
<note>One term changed; one place follows.</note>"""


class SweepLLM:
    def __init__(self, reply: str = REPLY) -> None:
        self.reply, self.default, self.aliases, self.caching = reply, "m", ["m"], False
        self.seen: list[list[dict[str, Any]]] = []

    def describe(self) -> dict[str, Any]:
        return {"mock": True, "default": "m", "aliases": [{"alias": "m", "model": "test"}]}

    def completer(self, alias: str | None = None):
        def complete(messages: list[dict[str, Any]], max_tokens: int | None = None) -> str:
            self.seen.append(messages)
            return self.reply

        return complete


def setup(tmp_path: Path, llm: SweepLLM):
    c = TestClient(create_app(Settings(projects=str(tmp_path), router=None), llm=llm))  # type: ignore[arg-type]
    c.post("/projects", json={"name": "paper", "template": "article"})
    return c, ProjectStore(str(tmp_path)).get("paper")


def test_follow_ups_and_rules_become_proposals(tmp_path: Path):
    llm = SweepLLM()
    c, p = setup(tmp_path, llm)
    assert (
        c.post("/projects/paper/sweep?wait=true", json={}).json()["note"] == "nothing has changed since the last look"
    )
    assert llm.seen == []  # no model call without changes
    # the author types a change (saved, not committed) and a voice edit was rejected
    main = p.root / "main.tex"
    main.write_text(main.read_text().replace("Micro-CT gives", "Micro-CT, through the vascular cambium, gives"))
    props = p.proposals()
    props["r1"] = {
        "id": "r1",
        "created": time.time(),
        "status": "rejected",
        "decided": time.time(),
        "instruction": "use American spelling",
    }
    p.save_proposals(props)
    st = c.get("/projects/paper/sweep").json()
    assert st["changed_files"] == ["main.tex"] and st["changed_lines"] == 2
    out = c.post("/projects/paper/sweep?wait=true", json={}).json()
    assert out["follow_ups"] == 1 and out["rules"] == 1 and out["note"].startswith("One term")
    assert any("found" in d and "times" in d for d in out["dropped"]) and any("not a file" in d for d in out["dropped"])
    user = llm.seen[-1][-1]["content"]
    assert "+Micro-CT, through the vascular cambium" in user and "REJECTED: “use American spelling”" in user
    assert "=== file: main.tex ===" in user and "=== file: sections/anatomy.tex ===" in user and "refs.bib" in user
    pending = [r for r in c.get("/projects/paper/proposals").json() if r["status"] == "pending"]
    kinds = {r["kind"]: r for r in pending}
    assert set(kinds) == {"follow-up", "style-rule"}
    for r in pending:
        assert c.post(f"/projects/paper/proposals/{r['id']}/accept").status_code == 200
    assert "thin vascular cambium" in (p.root / "sections/anatomy.tex").read_text()
    style = (p.root / "proef-style.md").read_text()
    assert '## Learned from edits\n- Say "vascular cambium", not "cambium".\n' in style
    msgs = [h["message"] for h in p.history(10)]
    assert "Save point: changes looked over" in msgs and any(m.startswith("Follow-up:") for m in msgs)
    # the next look starts after this one: only the accepted follow-up and rule are new
    st = c.get("/projects/paper/sweep").json()
    assert st["changed_files"] == ["sections/anatomy.tex"] and st["accepted_since"] == 0


def test_rules_already_in_the_style_are_not_proposed_again(tmp_path: Path):
    llm = SweepLLM("<rule><text>Keep LaTeX commands, citations, labels and cross-references intact</text></rule>")
    c, p = setup(tmp_path, llm)
    f = p.root / "main.tex"
    f.write_text(f.read_text().replace("Micro-CT gives", "Micro-CT now gives"))
    assert c.post("/projects/paper/sweep?wait=true", json={}).json()["rules"] == 0


def test_automatic_look_is_due_after_enough_accepted_edits(tmp_path: Path):
    p = ProjectStore(str(tmp_path)).create("t", "article")
    ctxconfig.save(p, {"sweep": {"every": 2}})
    props = p.proposals()
    props["a"] = {"id": "a", "status": "accepted", "accepted": time.time(), "instruction": "x"}
    props["f"] = {
        "id": "f",
        "status": "accepted",
        "accepted": time.time(),
        "instruction": "y",
        "kind": "follow-up",
        "source": "look-over",
    }
    p.save_proposals(props)
    assert not sw.due(p)  # suggestions taken do not count, only spoken edits
    props["b"] = {"id": "b", "status": "accepted", "accepted": time.time(), "instruction": "z"}
    p.save_proposals(props)
    assert sw.due(p)
    ctxconfig.save(p, {"sweep": {"every": 2, "auto": False}})
    assert not sw.due(p)
    assert "sweep:" in (p.root / "proef-context.yaml").read_text()


def test_rule_learning_converges(tmp_path: Path):
    """Rules like learned or rejected ones are dropped; learning settles after looks
    whose rules were all rejected, and starts again on request."""
    reply = (
        '<rule><text>Say "vascular cambium", not "cambium"</text></rule><rule><text>Use British spelling</text></rule>'
    )
    llm = SweepLLM(reply)
    c, p = setup(tmp_path, llm)
    ctxconfig.save(p, {"sweep": {"max_rules": 2, "settle_after": 2}})
    main = p.root / "main.tex"

    def change(k: int) -> dict:
        main.write_text(main.read_text() + f"\n% change {k}\n" + f"Extra sentence {k}.\n")
        return c.post("/projects/paper/sweep?wait=true", json={"follow_ups": False}).json()

    out = change(1)
    assert out["rules"] == 2
    for r in c.get("/projects/paper/proposals").json():
        if r["kind"] == "style-rule" and r["status"] == "pending":
            c.post(f"/projects/paper/proposals/{r['id']}/reject")
    out = change(2)  # the same two rules come back: dropped as rejected; nothing new to keep
    assert out["rules"] == 0 and sum("rejected" in d for d in out["dropped"]) == 2
    assert c.get("/projects/paper/sweep").json()["learning"]["state"] == "learning"
    change(3)
    st = c.get("/projects/paper/sweep").json()["learning"]
    # rounds 2 and 3 started after rounds whose rules were all rejected or none were made
    out = change(4)
    st = c.get("/projects/paper/sweep").json()["learning"]
    assert st["state"] == "settled"
    assert out["note"] == "nothing to do: rule learning is settled"
    assert c.post("/projects/paper/sweep/learn-again").json()["state"] == "learning"


def test_learning_stops_when_full(tmp_path: Path):
    llm = SweepLLM("<rule><text>Prefer active voice in methods</text></rule>")
    c, p = setup(tmp_path, llm)
    ctxconfig.save(p, {"sweep": {"max_learned": 1}})
    main = p.root / "main.tex"
    main.write_text(main.read_text() + "\nMore.\n")
    (r,) = [
        x
        for x in c.post("/projects/paper/sweep?wait=true", json={"follow_ups": False}).json()
        and c.get("/projects/paper/proposals").json()
        if x["kind"] == "style-rule"
    ]
    c.post(f"/projects/paper/proposals/{r['id']}/accept")
    assert c.get("/projects/paper/sweep").json()["learning"] == {
        **c.get("/projects/paper/sweep").json()["learning"],
        "state": "full",
        "learned": 1,
    }
