"""Rolling back: undo one change, undo an accepted edit, restore the paper to a version."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from glossy_tex.projects import ProjectStore
from glossy_tex.server import Settings, create_app


class EditLLM:
    def __init__(self) -> None:
        self.default, self.aliases, self.caching = "m", ["m"], False

    def describe(self) -> dict[str, Any]:
        return {"mock": True, "default": "m", "aliases": [{"alias": "m", "model": "t"}]}

    def completer(self, alias: str | None = None):
        def complete(messages: list[dict[str, Any]], max_tokens: int | None = None) -> str:
            user = messages[-1]["content"]
            if "first" in user.split("\n", 1)[0]:
                return "<edit><old>thin cambium</old><new>thin vascular cambium</new></edit>"
            return "<edit><old>tyloses</old><new>tyloses (gums)</new></edit>"

        return complete


def remark(text: str, rel: str, src: str, quote: str, uid: str) -> dict[str, Any]:
    a = src.index(quote)
    t = {"glossy:kind": "source", "source": rel, "selector": [
        {"type": "TextPositionSelector", "start": a, "end": a + len(quote)}, {"type": "TextQuoteSelector", "exact": quote}]}  # fmt: skip
    return {"id": f"urn:glossy:{uid}:0", "type": "Annotation", "body": {"type": "TextualBody", "value": text},
            "target": [t], "glossy:utterance": {"id": uid, "text": text}}  # fmt: skip


def setup(tmp_path: Path):
    c = TestClient(create_app(Settings(projects=str(tmp_path), router=None), llm=EditLLM()))  # type: ignore[arg-type]
    c.post("/projects", json={"name": "paper", "template": "article"})
    p = ProjectStore(str(tmp_path)).get("paper")
    f = p.root / "sections/anatomy.tex"

    def edit(text: str, quote: str, uid: str) -> dict[str, Any]:
        (prop,) = c.post(
            "/projects/paper/annotations",
            json={"annotations": [remark(text, "sections/anatomy.tex", f.read_text(), quote, uid)]},
        ).json()["proposals"]
        return c.post(f"/projects/paper/proposals/{prop['id']}/accept").json()

    return c, p, f, edit


def test_undo_an_earlier_edit_keeps_the_later_one(tmp_path: Path):
    c, p, f, edit = setup(tmp_path)
    first = edit("first: say vascular cambium", "thin cambium", "u1")
    edit("second: gloss tyloses", "tyloses", "u2")
    assert "vascular cambium" in f.read_text() and "tyloses (gums)" in f.read_text()
    out = c.post(f"/projects/paper/proposals/{first['id']}/undo").json()
    text = f.read_text()
    assert "thin cambium" in text and "thin vascular cambium" not in text and "tyloses (gums)" in text
    assert out["undone"] == [first["id"]]
    assert p.proposals()[first["id"]]["status"] == "undone"
    assert p.history(1)[0]["message"].startswith("Undo: Voice edit")
    # an undo is itself a version, and can be undone
    c.post(f"/projects/paper/versions/{out['commit']}/undo")
    assert "vascular cambium" in f.read_text()
    assert p.history(1)[0]["message"].startswith("Redo: Voice edit")


def test_undo_that_clashes_with_later_changes_changes_nothing(tmp_path: Path):
    c, p, f, edit = setup(tmp_path)
    first = edit("first: say vascular cambium", "thin cambium", "u1")
    f.write_text(
        f.read_text().replace("thin vascular cambium", "thin vascular cambium layer")
    )  # the author types over it
    before = f.read_text()
    r = c.post(f"/projects/paper/proposals/{first['id']}/undo")
    assert r.status_code == 409 and "later changes touch the same lines" in r.json()["detail"]
    assert f.read_text() == before  # left as it was (the typing kept, in a save point)
    assert p.history(1)[0]["message"] == "Save point before undo"


def test_restore_the_paper_to_a_version_and_show_a_version(tmp_path: Path):
    c, p, f, edit = setup(tmp_path)
    start = p.history(1)[0]["id"]
    original = f.read_text()
    a = edit("first: say vascular cambium", "thin cambium", "u1")
    b = edit("second: gloss tyloses", "tyloses", "u2")
    (p.root / "sections/extra.tex").write_text("new file\n")
    shown = c.get(f"/projects/paper/versions/{b['commit']}").json()
    assert shown["files"][0]["path"] == "sections/anatomy.tex" and "+" in shown["diff"] and shown["undoable"]
    out = c.post(f"/projects/paper/versions/{start}/restore").json()
    assert f.read_text() == original and not (p.root / "sections/extra.tex").exists()
    assert out["rolled_back"] >= 2 and set(out["undone"]) == {a["id"], b["id"]}
    assert p.history(1)[0]["message"].startswith(f"Restore to {start}")
    # the restore is a version too: undo it and the edits are back
    c.post(f"/projects/paper/versions/{out['commit']}/undo")
    assert "tyloses (gums)" in f.read_text() and (p.root / "sections/extra.tex").exists()
    assert c.get("/projects/paper/versions/zzz").status_code == 404
