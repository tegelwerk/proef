"""AGENTS.md: the rules proef writes for outside LLM sessions."""

from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi.testclient import TestClient
from test_rollback import EditLLM

from tegel_proef.projects import ProjectStore
from tegel_proef.server import Settings, create_app


def _app(tmp_path: Path) -> tuple[TestClient, Path]:
    c = TestClient(create_app(Settings(projects=str(tmp_path / "projects"), router=None), llm=EditLLM()))  # type: ignore[arg-type]
    c.post("/projects", json={"name": "paper", "template": "article"})
    return c, tmp_path / "projects" / "paper"


def test_rules_are_written_committed_and_kept_current(tmp_path: Path):
    c, root = _app(tmp_path)
    assert c.get("/projects/paper/agents").json() == {
        "present": False,
        "current": False,
        "version": None,
        "ours": False,
    }
    r = c.post("/projects/paper/agents").json()
    assert r["present"] and r["current"] and r["changed"] == ["AGENTS.md", "CLAUDE.md"] and r["commit"]
    text = (root / "AGENTS.md").read_text()
    for must in ("review/<YYYY-MM-DD-HHMM>-<topic>", "Never commit to `main`", "transcript.md", "receipts.jsonl",
                 "Proef-Finding: F1", "Main file: `main.tex`", "main.tex:142", "meta.json", "base_commit"):  # fmt: skip
        assert must in text, must
    assert "AGENTS.md" in (root / "CLAUDE.md").read_text()
    pid = ProjectStore(tmp_path / "projects").get("paper").paper_id
    assert pid and f"Paper id: `{pid}`" in text
    log = subprocess.run(
        ["git", "log", "-1", "--name-only", "--format=%s"], cwd=root, capture_output=True, text=True
    ).stdout
    assert "Rules for LLM sessions" in log and "AGENTS.md" in log
    # again: nothing to change, no commit
    again = c.post("/projects/paper/agents").json()
    assert again["changed"] == [] and again["commit"] is None


def test_the_authors_own_text_and_claude_md_are_kept(tmp_path: Path):
    c, root = _app(tmp_path)
    (root / "AGENTS.md").write_text("# My notes\n\nUse British spelling.\n")
    (root / "CLAUDE.md").write_text("my own claude rules\n")
    r = c.post("/projects/paper/agents").json()
    assert r["changed"] == ["AGENTS.md"]
    text = (root / "AGENTS.md").read_text()
    assert text.startswith("# My notes\n\nUse British spelling.") and "proef:agents v4 begin" in text
    assert (root / "CLAUDE.md").read_text() == "my own claude rules\n"
    # the main file changes: the rules follow, the author's text stays
    p = ProjectStore(tmp_path / "projects").get("paper")
    meta = (root / ".proef/project.json").read_text().replace('"main.tex"', '"paper/main.tex"')
    (root / ".proef/project.json").write_text(meta)
    assert c.get("/projects/paper/agents").json()["current"] is False
    c.post("/projects/paper/agents")
    text = (root / "AGENTS.md").read_text()
    assert "Main file: `paper/main.tex`" in text and text.count("proef:agents v4 begin") == 1
    assert text.startswith("# My notes") and p.main == "paper/main.tex"
