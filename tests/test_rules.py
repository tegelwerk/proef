"""House-style rules over changed sections: fixes, flags, plain checks, muting."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from tegel_proef import ctxconfig
from tegel_proef import proposals as props
from tegel_proef import rules as rl
from tegel_proef.projects import ProjectStore
from tegel_proef.server import Settings, create_app

REPLY = """<fix><rule>4</rule><old>The petiole joins the leaf blade to the stem.</old><new>The petiole links blade and stem.</new><why>shorter</why></fix>
<flag><rule>2</rule><quote>A cap of sclerenchyma fibers sits outside</quote><why>check the spelling convention</why></flag>
<fix><rule>4</rule><old>not in this section at all</old><new>x</new></fix>"""


class RuleLLM:
    def __init__(self) -> None:
        self.default, self.aliases, self.caching = "m", ["m"], False
        self.seen: list[list[dict[str, Any]]] = []

    def describe(self) -> dict[str, Any]:
        return {"mock": True, "default": "m", "aliases": [{"alias": "m", "model": "t"}]}

    def completer(self, alias: str | None = None):
        def complete(messages: list[dict[str, Any]], max_tokens: int | None = None) -> str:
            self.seen.append(messages)
            return REPLY if "Anatomy" in messages[-1]["content"] else "<none/>"

        return complete


def test_plain_checks_flag_long_sentences_and_echoes(tmp_path: Path):
    p = ProjectStore(str(tmp_path)).create("t", "article")
    ctxconfig.save(p, {"rules": {"sentence_words": 12}})
    src = (
        "Annotation of petioles is slow because every annotation needs an expert who knows the tissues well enough.\n"
        "Short one. Vessels carry water. Vessels carry sugar too.\n"
        "\\begin{figure}\\caption{A very long caption that should not count as a sentence of running text at all here}\\end{figure}\n"
    )
    part = rl.Part("s", "x.tex", 0, len(src))
    flags = rl.plain_checks(src, part, ctxconfig.load(p)["rules"], rl.active(p))
    kinds = [(f["rule"], src[f["start"] : f["end"]][:20]) for f in flags]
    assert ("check:sentence-length", "Annotation of petiol") in kinds
    assert ("check:echo", "Annotation of petiol") in kinds  # "annotation" twice
    assert ("check:echo", "Vessels carry sugar ") in kinds  # "vessels" again from the sentence before
    assert not any("caption" in src[f["start"] : f["end"]] for f in flags)


def setup(tmp_path: Path, llm: RuleLLM):
    c = TestClient(create_app(Settings(projects=str(tmp_path), router=None), llm=llm))  # type: ignore[arg-type]
    c.post("/projects", json={"name": "paper", "template": "article"})
    p = ProjectStore(str(tmp_path)).get("paper")
    ctxconfig.save(p, {"rules": {"echoes": False, "sentence_words": 0}})  # the model's part alone
    return c, p


def test_rules_suggest_fixes_and_flags_on_changed_sections_only(tmp_path: Path):
    llm = RuleLLM()
    c, p = setup(tmp_path, llm)
    out = c.post("/projects/paper/rules/check?wait=true").json()
    assert out["checked"] == ["the abstract", "section 1 Introduction", "section 2 Anatomy", "section 3 Imaging"]
    assert out["fixes"] == 1 and out["flags"] == 1 and any("not found once" in d for d in out["dropped"])
    system = llm.seen[0][0]["content"]
    assert "4. Prefer short sentences and plain words." in system
    pending = {r["kind"]: r for r in c.get("/projects/paper/proposals").json() if r["status"] == "pending"}
    assert pending["rule"]["source"] == "house style" and pending["rule"]["edits"]
    assert pending["flag"]["edits"] == [] and pending["flag"]["note"] == "check the spelling convention"
    # nothing changed: nothing checked, no model call
    n = len(llm.seen)
    assert c.post("/projects/paper/rules/check?wait=true").json()["checked"] == []
    assert len(llm.seen) == n
    # a flag is looked at (kept, no commit); the fix is applied
    head = p.history(1)[0]["id"]
    assert c.post(f"/projects/paper/proposals/{pending['flag']['id']}/accept").json()["status"] == "accepted"
    assert p.history(1)[0]["id"] == head
    c.post(f"/projects/paper/proposals/{pending['rule']['id']}/accept")
    assert "The petiole links blade and stem." in (p.root / "sections/anatomy.tex").read_text()
    # accepting a suggestion does not make its section due again: the checks converge
    assert c.post("/projects/paper/rules/check?wait=true").json()["checked"] == []
    # the author's own change does
    f = p.root / "sections/anatomy.tex"
    f.write_text(f.read_text().replace("thin cambium", "thin vascular cambium"))
    assert c.post("/projects/paper/rules/check?wait=true").json()["checked"] == ["section 2 Anatomy"]


def test_dismissals_teach_and_mute_a_rule(tmp_path: Path):
    llm = RuleLLM()
    c, p = setup(tmp_path, llm)
    rid = rl.style_rules(p)[3].id  # "Prefer short sentences and plain words."
    fake = [
        {"rule_id": rid, "rule_text": "x", "source": "house style", "span": f"old {k}", "edits": [{"new": f"new {k}"}]}
        for k in range(4)
    ]
    props.count(p, fake[:3], "dismissed")
    assert not rl.muted(p, rid)
    c.post("/projects/paper/rules/check?wait=true&everything=true")
    user = llm.seen[-1][-1]["content"]
    assert "do not suggest anything like them" in user and "«old 2» → «new 2»" in user
    props.count(p, fake[3:], "dismissed")
    assert rl.muted(p, rid)  # four dismissals, none kept
    assert rid not in {r.id for r in rl.active(p)}
    rows = {r["id"]: r for r in c.get("/projects/paper/rules").json()["rules"]}
    assert rows[rid]["muted"] and rows[rid]["dismissed"] == 4
    rows = {r["id"]: r for r in c.post(f"/projects/paper/rules/{rid}/mute?muted=false").json()}
    assert not rows[rid]["muted"] and rows[rid]["muted_by_hand"] is False


def test_background_check_does_not_overwrite_proposals_made_meanwhile(tmp_path: Path):
    import threading
    import time as _time

    p = ProjectStore(str(tmp_path)).create("t", "article")

    def slow(messages: list[dict[str, Any]], max_tokens: int | None = None) -> str:
        _time.sleep(0.3)
        return "<none/>"

    t = threading.Thread(target=rl.check, args=(p, slow, "m"))
    t.start()
    _time.sleep(0.1)
    p.merge_proposals([{"id": "voice1", "created": 0, "status": "pending", "instruction": "made meanwhile"}])
    t.join()
    assert "voice1" in p.proposals()


def test_checks_pause_while_the_queue_is_full(tmp_path: Path):
    llm = RuleLLM()
    c, p = setup(tmp_path, llm)
    ctxconfig.save(p, {"rules": {"echoes": False, "sentence_words": 0}, "suggestions": {"max_open": 1}})
    out = c.post("/projects/paper/rules/check?wait=true").json()
    assert out["fixes"] + out["flags"] == 1 and "paused" in out
    out = c.post("/projects/paper/rules/check?wait=true").json()
    assert out["checked"] == [] and "full" in out["paused"]
