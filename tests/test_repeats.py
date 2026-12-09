"""Repeated changes: after an accepted edit, the same change elsewhere."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from glossy_tex import repeats as rp
from glossy_tex.projects import ProjectStore
from glossy_tex.regions import Paper
from glossy_tex.server import Settings, create_app


def test_substitutions_are_word_level():
    pairs = rp.substitutions("the collateral fibers of the xylem", "the collateral fibres of the xylem")
    assert [(x.old, x.new) for x in pairs] == [("fibers", "fibres")]
    pairs = rp.substitutions(r"species \vv{} here", r"species \species{} here")
    assert [(x.old, x.new) for x in pairs] == [(r"\vv", r"\species")]
    assert rp.substitutions("a, b", "a; b") == []  # punctuation alone is not searched for
    assert rp.substitutions("one two", "one two three") == []  # an insertion is not a substitution


def test_find_skips_comments_keys_partial_words_and_done_places(tmp_path: Path):
    p = ProjectStore(str(tmp_path)).create("t", "article")
    f = p.root / "sections/anatomy.tex"
    f.write_text(
        "Phloem here. % phloem in a comment\n"
        "See \\ref{fig:phloem} and the phloems and vascular phloem.\n"
        "Then phloem again.\n"
    )
    hits = rp.find(Paper(p), rp.Pair("phloem", "vascular phloem"))
    got = [(rel, f.read_text()[i:j], b) for rel, i, j, b in hits if rel == "sections/anatomy.tex"]
    # the capitalised form, the plain one at the end; not the comment, the label key, "phloems",
    # or the place already changed
    assert got == [
        ("sections/anatomy.tex", "Phloem", "Vascular phloem"),
        ("sections/anatomy.tex", "phloem", "vascular phloem"),
    ]


class CheckLLM:
    """Proposes one edit on request; checks repeats by keeping place 1 only."""

    def __init__(self) -> None:
        self.default, self.aliases, self.caching = "m", ["m", "fast"], False
        self.checks: list[str] = []

    def describe(self) -> dict[str, Any]:
        return {"mock": True, "default": "m", "aliases": [{"alias": "m", "model": "t"}]}

    def completer(self, alias: str | None = None):
        def complete(messages: list[dict[str, Any]], max_tokens: int | None = None) -> str:
            if messages[0]["content"] == rp.CHECK_SYSTEM:
                self.checks.append(messages[-1]["content"])
                return "<keep>1</keep>"
            return "<edit><old>A phloem cap</old><new>A sieve tissue cap</new></edit>"

        return complete


def wait(c: TestClient) -> None:
    for _ in range(50):
        if not c.get("/projects/paper/suggestions").json()["running"]:
            return
        time.sleep(0.05)


def test_accepting_an_edit_suggests_its_repeats_checked_and_grouped(tmp_path: Path):
    llm = CheckLLM()
    c = TestClient(create_app(Settings(projects=str(tmp_path), router=None), llm=llm))  # type: ignore[arg-type]
    c.post("/projects", json={"name": "paper", "template": "article"})
    p = ProjectStore(str(tmp_path)).get("paper")
    f = p.root / "sections/anatomy.tex"
    f.write_text("A phloem cap.\n\nThe phloem toward the outside.\n\nMore phloem inside.\n")
    p.commit("three phloems")
    a = f.read_text().index("phloem")
    t = {"glossy:kind": "source", "source": "sections/anatomy.tex", "selector": [
        {"type": "TextPositionSelector", "start": a, "end": a + 6}, {"type": "TextQuoteSelector", "exact": "phloem"}]}  # fmt: skip
    ann = {"id": "urn:glossy:u1:0", "type": "Annotation", "body": {"type": "TextualBody", "value": "call it sieve tissue"},
           "target": [t], "glossy:utterance": {"id": "u1", "text": "call it sieve tissue"}}  # fmt: skip
    (prop,) = c.post("/projects/paper/annotations", json={"annotations": [ann]}).json()["proposals"]
    out = c.post(f"/projects/paper/proposals/{prop['id']}/accept").json()
    assert out["suggesting"] is True
    wait(c)
    reps = [r for r in c.get("/projects/paper/proposals").json() if r.get("kind") == "repeat"]
    # the template's main.tex mentions phloem too; the check kept place 1 only
    assert len(reps) == 1 and reps[0]["confidence"] == "high" and reps[0]["source"] == "repeated change"
    assert "«phloem» → «sieve tissue»" in llm.checks[0] and "⟦phloem⟧" in llm.checks[0]
    g = reps[0]["group"]
    r = c.post(f"/projects/paper/groups/{g}/accept").json()
    assert r["accepted"] == 1
    stats = c.get("/projects/paper/suggestions").json()["stats"]
    assert stats["repeated change"]["accepted"] == 1


def test_unchecked_repeats_batch_accept_in_one_commit(tmp_path: Path):
    p = ProjectStore(str(tmp_path)).create("t", "article")
    f = p.root / "sections/anatomy.tex"
    f.write_text("The fibers here.\n\nFibers there, and fibers again.\n")
    accepted = {"id": "a1", "instruction": "British spelling", "edits": [{"old": "The fibers", "new": "The fibres"}]}
    made = rp.suggest(p, accepted)  # no model: unchecked
    assert {r["confidence"] for r in made} == {"medium"} and len(made) == 3
    from glossy_tex import proposals as props

    out = props.accept_group(p, made[0]["group"])
    assert out["accepted"] == 3 and out["left"] == 0
    assert f.read_text() == "The fibres here.\n\nFibres there, and fibres again.\n"
    assert p.history(1)[0]["message"] == "Repeated change: «fibers» → «fibres» (3 places)"
    # dismissing counts against the source
    f.write_text(f.read_text() + "\nfibers\n")
    more = rp.suggest(p, accepted)
    props.reject_group(p, more[0]["group"])
    assert props.stats(p)["repeated change"] == {"accepted": 3, "dismissed": 1}
