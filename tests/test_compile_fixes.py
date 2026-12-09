"""Compile problems: parsed with their files, fixed one by one, resolved by the next compile."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from glossy_tex.projects import ProjectStore
from glossy_tex.server import Settings, create_app

pytestmark = pytest.mark.skipif(not shutil.which("pdflatex"), reason="needs TeX")


class FixLLM:
    def __init__(self) -> None:
        self.default, self.aliases, self.caching = "m", ["m"], False
        self.seen: list[str] = []

    def describe(self) -> dict[str, Any]:
        return {"mock": True, "default": "m", "aliases": [{"alias": "m", "model": "t"}]}

    def completer(self, alias: str | None = None):
        def complete(messages: list[dict[str, Any]], max_tokens: int | None = None) -> str:
            user = messages[-1]["content"]
            self.seen.append(user)
            if "Undefined control sequence" in user:
                return "<edit><old>\\undefinedmacro{} </old><new></new></edit><note>removed an unknown command</note>"
            if "esua" in user:
                return "<edit><old>esua</old><new>esau</new></edit><note>a typo in the key</note>"
            return "<note>install the package</note>"

        return complete


def test_pick_problems_fix_them_and_compile_again(tmp_path: Path):
    llm = FixLLM()
    c = TestClient(create_app(Settings(projects=str(tmp_path), router=None), llm=llm))  # type: ignore[arg-type]
    c.post("/projects", json={"name": "paper", "template": "article"})
    p = ProjectStore(str(tmp_path)).get("paper")
    a = p.root / "sections/anatomy.tex"
    a.write_text(
        a.read_text()
        .replace("The petiole joins", "\\undefinedmacro{} The petiole joins")
        .replace("tyloses.", "tyloses~\\cite{esua}.")
    )
    out = c.post("/projects/paper/compile").json()
    err = next(e for e in out["errors"] if "Undefined control sequence" in e["message"])
    assert err["file"] == "sections/anatomy.tex" and err["line"] == 2 and err["id"]
    cite = next(w for w in out["warnings"] if w.get("key") == "esua")
    assert cite["key_kind"] == "citation"
    made = c.post("/projects/paper/compile-fixes", json={"problems": [err, cite]}).json()["proposals"]
    assert [m["kind"] for m in made] == ["compile-fix", "compile-fix"] and all(m["status"] == "pending" for m in made)
    assert "Existing keys that look close: esau" in llm.seen[1]  # the near key is offered
    assert made[1]["file"] == "sections/anatomy.tex"  # placed where the key is used
    for m in made:
        assert c.post(f"/projects/paper/proposals/{m['id']}/accept").status_code == 200
    text = a.read_text()
    assert "\\undefinedmacro" not in text and "\\cite{esau}" in text
    again = c.post("/projects/paper/compile").json()
    assert not any("Undefined control" in e["message"] for e in again["errors"])
    assert not any(w.get("key") == "esua" for w in again["warnings"])


def test_a_fix_outside_the_sources_is_a_note_and_gone_problems_resolve(tmp_path: Path):
    llm = FixLLM()
    c = TestClient(create_app(Settings(projects=str(tmp_path), router=None), llm=llm))  # type: ignore[arg-type]
    c.post("/projects", json={"name": "paper", "template": "article"})
    p = ProjectStore(str(tmp_path)).get("paper")
    problem = {"id": "x1", "kind": "error", "file": None, "line": None, "message": "File `foo.sty' not found."}
    (rec,) = c.post("/projects/paper/compile-fixes", json={"problems": [problem]}).json()["proposals"]
    assert rec["status"] == "note" and "no place in your sources" in rec["note"]
    c.post("/projects/paper/compile")  # x1 is not among the problems any more
    assert p.proposals()[rec["id"]]["status"] == "resolved"
