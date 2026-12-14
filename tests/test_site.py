"""proef up's single address: the dashboard, /api and /stem behind one port."""

from __future__ import annotations

import socket
from pathlib import Path

from fastapi.testclient import TestClient
from test_rollback import EditLLM

from tegel_proef.server import Settings
from tegel_proef.site import create_site


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _site(tmp_path: Path, web: Path) -> TestClient:
    st = Settings(projects=str(tmp_path / "projects"), router=None)
    return TestClient(create_site(st, f"http://127.0.0.1:{_free_port()}", web=web, llm=EditLLM()))


def _web(tmp_path: Path) -> Path:
    web = tmp_path / "web"
    (web / "assets").mkdir(parents=True)
    (web / "index.html").write_text("<title>proef</title>")
    (web / "assets" / "app.js").write_text("console.log(1)")
    return web


def test_dashboard_files_and_browser_routes(tmp_path: Path):
    c = _site(tmp_path, _web(tmp_path))
    assert c.get("/").text == "<title>proef</title>"
    assert c.get("/write").text == "<title>proef</title>"  # the dashboard routes in the browser
    assert c.get("/assets/app.js").text == "console.log(1)"
    assert c.get("/../../etc/passwd").text == "<title>proef</title>"  # nothing outside the dashboard


def test_api_is_under_api(tmp_path: Path):
    c = _site(tmp_path, _web(tmp_path))
    assert c.get("/api/health").json() == {"status": "ok"}
    assert c.post("/api/projects", json={"name": "paper", "template": "article"}).status_code == 200
    assert [p["name"] for p in c.get("/api/projects").json()] == ["paper"]


def test_stem_down_is_a_clear_502(tmp_path: Path):
    c = _site(tmp_path, _web(tmp_path))
    r = c.get("/stem/health")
    assert r.status_code == 502 and "stem is not reachable" in r.text


def test_unbuilt_dashboard_says_how_to_build_it(tmp_path: Path):
    c = _site(tmp_path, tmp_path / "nothing")
    r = c.get("/")
    assert r.status_code == 503 and "build:package" in r.text
    assert c.get("/api/health").status_code == 200


def test_a_project_can_have_a_short_name(tmp_path: Path):
    c = _site(tmp_path, _web(tmp_path))
    c.post("/api/projects", json={"name": "design_summary", "template": "article"})
    assert c.get("/api/projects/design_summary").json()["alias"] == ""
    assert c.put("/api/projects/design_summary/alias", json={"alias": "  JAC   geometry "}).json() == {
        "alias": "JAC geometry"
    }
    assert c.get("/api/projects/design_summary").json()["alias"] == "JAC geometry"
    assert c.get("/api/projects").json()[0]["alias"] == "JAC geometry"
    assert c.put("/api/projects/design_summary/alias", json={"alias": "x" * 33}).status_code == 400
    assert c.put("/api/projects/design_summary/alias", json={"alias": ""}).json() == {"alias": ""}
    assert c.get("/api/projects/design_summary").json()["alias"] == ""
