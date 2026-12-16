"""The editor's control API. The Finch app talks to this, and to a stem
server for push-to-talk; nothing else.

Every route takes the project name; file paths are relative to the project.
A bearer token is required when one is configured (STEM_TEX_TOKEN).
"""

from __future__ import annotations

import contextlib
import json
import os
import threading
import time
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from . import agents as ag
from . import compile as tex
from . import compile_fixes as cf
from . import consistency as cs
from . import context as ctx
from . import ctxconfig, inbox, llmlog, trail
from . import digest as dg
from . import passes as pa
from . import proposals as props
from . import regions as rg
from . import repeats as rp
from . import reviews as rv
from . import rules as rl
from . import summaries as sm
from . import sweep as sw
from .llm import LLMError, MockLLM, RouterLLM
from .llm import load as load_llm
from .projects import Conflict, Project, ProjectError, ProjectStore


class Settings(BaseModel):
    projects: str = os.environ.get("STEM_TEX_PROJECTS", "~/proef-projects")
    router: str | None = os.environ.get("STEM_TEX_ROUTER")  # YAML path, or "mock"
    token: str | None = os.environ.get("STEM_TEX_TOKEN")
    stem_url: str = os.environ.get("STEM_URL", "http://127.0.0.1:8443")
    stem_token: str = os.environ.get("STEM_TOKEN", "dev")
    # the edit trail (remarks, proposals, decisions, model calls): the Tiled server stem uses
    tiled_uri: str | None = os.environ.get("PROEF_TILED_URI")
    tiled_api_key: str | None = os.environ.get("PROEF_TILED_API_KEY")
    tiled_root: str = os.environ.get("PROEF_TILED_ROOT", "proef")
    context_lines: int = 6


class NewProject(BaseModel):
    name: str
    template: str = "article"
    source: str | None = None  # a folder on this machine to copy instead of a template


class CloneProject(BaseModel):
    url: str  # https:// or ssh address of a git repository (GitHub, Overleaf's git address)
    name: str | None = None  # default: the repository's name
    main: str | None = None  # default: main.tex, else the first file with a documentclass


class PassRequest(BaseModel):
    preset: str = "consistency"  # consistency, mock_review, clarity, custom
    prompt: str = ""  # empty: the preset's own prompt
    with_pdf: bool = False  # attach the compiled PDF, so the model sees the figures
    model: str | None = None  # an alias; default passes.model, else best, else the edit model


class LeaveChange(BaseModel):
    why: str = ""


class DigestRange(BaseModel):
    since: str  # a version (commit, or a ref such as HEAD~5)
    to: str | None = None


class FinishReview(BaseModel):
    statement: str  # the author's own closing words; they go into the record
    leave_open: bool = False  # finish although changes are undecided: the author's explicit choice


class PassItem(BaseModel):
    done: bool


class Alias(BaseModel):
    alias: str = ""  # empty clears it


class RemoteUrl(BaseModel):
    url: str


class FileWrite(BaseModel):
    path: str
    text: str
    base: str | None = None


class PdfPoint(BaseModel):
    page: int
    x: float
    y: float


class SourcePoint(BaseModel):
    path: str
    line: int
    column: int = 0


class InboxItem(BaseModel):
    text: str
    title: str = ""
    origin: str = "pasted"


class PdfPlaces(BaseModel):
    points: list[dict[str, Any]]  # {id, path, line}


class FixRequest(BaseModel):
    problems: list[dict[str, Any]]  # as the compile reports them
    model: str | None = None


class SweepRequest(BaseModel):
    follow_ups: bool = True
    rules: bool = True
    model: str | None = None


class AnnotationBatch(BaseModel):
    annotations: list[dict[str, Any]]
    model: str | None = None


def create_app(settings: Settings | None = None, llm: MockLLM | RouterLLM | None = None) -> FastAPI:
    settings = settings or Settings()
    store = ProjectStore(settings.projects)
    model = llm or load_llm(settings.router)
    app = FastAPI(title="proef editor")
    if settings.tiled_uri:
        trail.configure(trail.Trail(settings.tiled_uri, settings.tiled_api_key, settings.tiled_root))
        for row in store.all():  # whatever was written while Tiled was away
            trail.sync_project(store.root / row["name"])
    else:
        trail.configure(None)

    def auth(request: Request) -> None:
        if settings.token and request.headers.get("authorization") != f"Bearer {settings.token}":
            raise HTTPException(401, "bad or missing bearer token")

    def project(name: str) -> Project:
        try:
            return store.get(name)
        except ProjectError as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/config", dependencies=[Depends(auth)])
    def config() -> dict[str, Any]:
        return {
            "projects": str(store.root),
            "templates": store.templates(),
            "tex": tex.tools(),
            "llm": model.describe(),
            "stem": {"url": settings.stem_url, "token": settings.stem_token},
            "trail": trail.status(),
        }

    @app.get("/projects", dependencies=[Depends(auth)])
    def projects() -> list[dict[str, Any]]:
        return store.all()

    @app.post("/projects", dependencies=[Depends(auth)])
    def new_project(body: NewProject) -> dict[str, Any]:
        try:
            p = store.create(body.name, body.template, body.source)
        except ProjectError as e:
            raise HTTPException(400, str(e)) from e
        return {"name": p.name, "main": p.main}

    @app.get("/projects/{name}", dependencies=[Depends(auth)])
    def get_project(name: str) -> dict[str, Any]:
        p = project(name)
        return {
            "name": p.name, "alias": p.alias, "main": p.main, "files": p.files(),
            "pdf": p.pdf.exists(), "history": p.history(10),
        }  # fmt: skip

    @app.put("/projects/{name}/alias", dependencies=[Depends(auth)])
    def set_alias(name: str, body: Alias) -> dict[str, Any]:
        try:
            return {"alias": project(name).set_alias(body.alias)}
        except ProjectError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/projects/{name}/file", dependencies=[Depends(auth)])
    def read_file(name: str, path: str) -> dict[str, Any]:
        try:
            text, version = project(name).read(path)
        except ProjectError as e:
            raise HTTPException(404, str(e)) from e
        return {"path": path, "text": text, "version": version}

    @app.put("/projects/{name}/file", dependencies=[Depends(auth)])
    def write_file(name: str, body: FileWrite) -> dict[str, Any]:
        try:
            version = project(name).write(body.path, body.text, body.base)
        except ProjectError as e:
            raise HTTPException(400, str(e)) from e
        except Conflict as e:
            raise HTTPException(409, str(e)) from e
        return {"path": body.path, "version": version}

    @app.get("/projects/{name}/asset", dependencies=[Depends(auth)])
    def asset(name: str, path: str) -> FileResponse:
        try:
            return FileResponse(project(name).path(path))
        except ProjectError as e:
            raise HTTPException(404, str(e)) from e

    def summarizer(p: Any) -> Any:
        """The model that writes summaries: proef-context.yaml summaries.model if the
        router has that alias, else the router's choice (summary_alias, fast, default)."""
        f = getattr(model, "summary_completer", None)
        if f is None:
            return None
        want = ctxconfig.load(p)["summaries"]["model"]
        if want and want in getattr(model, "aliases", []) and f() is not None:
            return llmlog.wrap(p, model.completer(want), want)
        return llmlog.wrap(p, f(), "summary")

    def refresh_summaries(p: Any) -> None:
        """Summaries catch up in the background when a section changed."""
        if sm.needs_refresh(p):
            sm.refresh_later(p, summarizer(p))

    def rules_model(p: Any) -> tuple[Any, str]:
        """rules.model, else the paper's edit model, else the default; none for the mock."""
        if isinstance(model, MockLLM):
            return None, ""
        cfg = ctxconfig.load(p)
        for a in (cfg["rules"]["model"], cfg["model"]["edits"]):
            if a and a in getattr(model, "aliases", []):
                return llmlog.wrap(p, model.completer(a), a), a
        return llmlog.wrap(p, model.completer(None), None), getattr(model, "default", "")

    @app.post("/projects/{name}/compile", dependencies=[Depends(auth)])
    def compile_(name: str) -> dict[str, Any]:
        p = project(name)
        out = tex.compile_project(p)
        out["time"] = time.time()
        with contextlib.suppress(OSError):  # kept, so a reload still shows the problems
            (p.root / ".proef" / "last-compile.json").write_text(json.dumps(out))
        refresh_summaries(p)
        if "errors" in out:  # fixes for problems that are gone are resolved
            out["fixes_resolved"] = cf.stale(p, out["errors"] + out.get("warnings", []))
        if ctxconfig.load(p)["consistency"]["plain"]:
            out["consistency"] = cs.run_plain(p)  # cheap: no model
        # automatic only with a real router (or the mock, which runs the plain checks alone)
        if isinstance(model, (RouterLLM, MockLLM)) and ctxconfig.load(p)["rules"]["auto"] and rl.pending_parts(p):
            rl.check_later(p, *rules_model(p))  # house style on the sections that changed
        return {**out, "suggesting": rl.running(p) or bool(out.get("consistency", {}).get("flags"))}

    _consistency_running: dict[str, bool] = {}

    def consistency_model(p: Any) -> tuple[Any, str]:
        if isinstance(model, MockLLM):
            return None, ""
        cfg = ctxconfig.load(p)
        for a in (cfg["consistency"]["model"], cfg["model"]["edits"]):
            if a and a in getattr(model, "aliases", []):
                return llmlog.wrap(p, model.completer(a), a), a
        return llmlog.wrap(p, model.completer(None), None), getattr(model, "default", "")

    def _last_consistency(p: Any) -> Any:
        f = p.root / ".proef" / "consistency-last.json"
        return json.loads(f.read_text()) if f.exists() else None

    def _run_consistency(p: Any) -> dict[str, Any]:
        _consistency_running[p.name] = True
        try:
            out = {"plain": cs.run_plain(p), **cs.run_model(p, *consistency_model(p))}
            (p.root / ".proef" / "consistency-last.json").write_text(json.dumps(out))
            return out
        finally:
            _consistency_running[p.name] = False

    @app.get("/projects/{name}/consistency", dependencies=[Depends(auth)])
    def consistency_state(name: str) -> dict[str, Any]:
        p = project(name)
        return {"running": _consistency_running.get(p.name, False), "last": _last_consistency(p)}

    @app.post("/projects/{name}/consistency/check", dependencies=[Depends(auth)])
    def consistency_check(name: str, wait: bool = False) -> dict[str, Any]:
        """Numbers and claims with the model, plus the plain checks."""
        p = project(name)
        if _consistency_running.get(p.name):
            return {"running": True}
        if wait:
            return _run_consistency(p)
        _consistency_running[p.name] = True
        threading.Thread(target=_run_consistency, args=(p,), daemon=True).start()
        return {"running": True}

    @app.get("/projects/{name}/compile/last", dependencies=[Depends(auth)])
    def last_compile(name: str) -> dict[str, Any]:
        """The last compile's result, and whether a source changed after it."""
        p = project(name)
        f = p.root / ".proef" / "last-compile.json"
        if not f.exists():
            return {"none": True}
        out = json.loads(f.read_text())
        t = float(out.get("time") or 0)
        changed = [
            str(x.relative_to(p.root))
            for x in p.root.rglob("*")
            if x.suffix in (".tex", ".bib", ".sty", ".cls")
            and not any(part.startswith(".") for part in x.relative_to(p.root).parts)
            and x.stat().st_mtime > t
        ]
        return {**out, "stale": bool(changed), "changed": sorted(changed)[:20]}

    @app.get("/projects/{name}/rules", dependencies=[Depends(auth)])
    def rules_overview(name: str) -> dict[str, Any]:
        p = project(name)
        return {
            "rules": rl.overview(p),
            "changed": [x.label for x in rl.pending_parts(p)],
            "running": rl.running(p),
            "last": rl.last(p),
        }

    @app.post("/projects/{name}/rules/check", dependencies=[Depends(auth)])
    def rules_check(name: str, wait: bool = False, everything: bool = False) -> dict[str, Any]:
        p = project(name)
        complete, alias = rules_model(p)
        if wait:
            return rl.check(p, complete, alias, only_changed=not everything)
        rl.check_later(p, complete, alias, only_changed=not everything)
        return {"running": True}

    @app.post("/projects/{name}/rules/{rid}/mute", dependencies=[Depends(auth)])
    def rules_mute(name: str, rid: str, muted: str = "true") -> list[dict[str, Any]]:
        """muted=true, false, or auto (follow the rule's record)."""
        p = project(name)
        rl.set_muted(p, rid, None if muted == "auto" else muted == "true")
        return rl.overview(p)

    @app.get("/projects/{name}/context-config", dependencies=[Depends(auth)])
    def context_config(name: str) -> dict[str, Any]:
        p = project(name)
        return {
            "file": ctxconfig.CONFIG_FILE,
            "exists": (p.root / ctxconfig.CONFIG_FILE).exists(),
            "config": ctxconfig.load(p),
            "defaults": ctxconfig.DEFAULTS,
            "ranges": {f"{g}.{k}": list(r) for (g, k), r in ctxconfig.RANGES.items()},
            "aliases": list(getattr(model, "aliases", [])),
            "problems": ctxconfig.problems(p),
        }

    @app.put("/projects/{name}/context-config", dependencies=[Depends(auth)])
    def save_context_config(name: str, body: dict[str, Any]) -> dict[str, Any]:
        p = project(name)
        cfg = ctxconfig.save(p, body.get("config", body))
        refresh_summaries(p)
        return {"config": cfg, "problems": ctxconfig.problems(p)}

    def sweep_model(p: Any, asked: str | None = None) -> tuple[Any, str]:
        """This request's alias, else sweep.model, else the paper's edit model, else the default."""
        aliases = getattr(model, "aliases", [])
        cfg = ctxconfig.load(p)
        for a in (asked, cfg["sweep"]["model"], cfg["model"]["edits"]):
            if a and a in aliases:
                return llmlog.wrap(p, model.completer(a), a), a
        return llmlog.wrap(p, model.completer(None), None), getattr(model, "default", "")

    def start_sweep(p: Any, body: SweepRequest | None = None, wait: bool = False) -> dict[str, Any]:
        cfg = ctxconfig.load(p)["sweep"]
        b = body or SweepRequest(follow_ups=cfg["follow_ups"], rules=cfg["rules"])
        complete, alias = sweep_model(p, b.model)
        paper = ctx.paper_context(p, cache=getattr(model, "caching", False))
        if wait:
            return sw.run(p, complete, alias, paper, follow_ups=b.follow_ups, rules=b.rules)
        sw.run_later(p, complete, alias, paper, follow_ups=b.follow_ups, rules=b.rules)
        return sw.status(p)

    def repeat_model(p: Any) -> tuple[Any, str]:
        """The check for repeated changes: repeats.model, else fast, else the paper's edit model."""
        cfg = ctxconfig.load(p)
        if not cfg["repeats"]["check_with_model"] or isinstance(model, MockLLM):
            return None, ""  # the places are still suggested, unchecked
        aliases = getattr(model, "aliases", [])
        for a in (cfg["repeats"]["model"], "fast", cfg["model"]["edits"]):
            if a and a in aliases:
                return llmlog.wrap(p, model.completer(a), a), a
        return llmlog.wrap(p, model.completer(None), None), getattr(model, "default", "")

    # ---- whole-paper passes (Review -> Full-paper passes) ------------------------------

    def pass_model(p: Any, asked: str | None = None) -> tuple[Any, str]:
        aliases = getattr(model, "aliases", [])
        cfg = ctxconfig.load(p)
        limit, retries = float(cfg["passes"]["timeout_s"]), int(cfg["passes"]["retries"])

        def made(a: str | None) -> Any:
            try:
                return model.completer(a, timeout=limit, retries=retries)
            except TypeError:  # a stand-in without per-call limits (tests)
                return model.completer(a)

        for a in (asked, cfg["passes"]["model"], "best", cfg["model"]["edits"]):
            if a and a in aliases:
                return llmlog.wrap(p, made(a), a), a
        return llmlog.wrap(p, made(None), None), getattr(model, "default", "")

    @app.get("/projects/{name}/passes", dependencies=[Depends(auth)])
    def passes_list(name: str) -> dict[str, Any]:
        p = project(name)
        return {
            "presets": [{"key": k, **v} for k, v in pa.PRESETS.items()],
            "running": pa.running(p),
            "pdf": p.pdf.exists(),
            "models": list(getattr(model, "aliases", [])),
            "timeout_s": ctxconfig.load(p)["passes"]["timeout_s"],
            "passes": pa.all_passes(p),
        }

    @app.post("/projects/{name}/passes", dependencies=[Depends(auth)])
    def passes_start(name: str, body: PassRequest, wait: bool = False) -> dict[str, Any]:
        p = project(name)
        complete, alias = pass_model(p, body.model)
        try:
            return pa.start(p, complete, alias, body.preset, body.prompt, body.with_pdf, wait=wait)
        except pa.PassError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/projects/{name}/passes/{pid}/items/{n}/fix", dependencies=[Depends(auth)])
    def passes_fix(name: str, pid: str, n: int, model_alias: str | None = None) -> dict[str, Any]:
        """One action item to a proposed edit, in its own model call (Review -> Suggestions)."""
        p = project(name)
        paper_alias = ctxconfig.load(p)["model"]["edits"]
        aliases = getattr(model, "aliases", [])
        alias = model_alias if model_alias in aliases else (paper_alias if paper_alias in aliases else None)
        complete = llmlog.wrap(p, model.completer(alias), alias)
        paper = ctx.paper_context(p, cache=getattr(model, "caching", False))
        route = llmlog.wrap(p, model.completer("fast"), "fast") if "fast" in aliases and alias != "fast" else None
        lines = ctxconfig.load(p)["source_window"]["lines"]

        def propose(anns: list[dict[str, Any]]) -> list[dict[str, Any]]:
            return list(props.propose_all(p, anns, complete, alias or model.default, lines, paper, route))

        try:
            out = pa.fix(p, pid, n, propose)
        except pa.PassError as e:
            raise HTTPException(400, str(e)) from e
        refresh_summaries(p)
        return out

    @app.get("/projects/{name}/passes/{pid}", dependencies=[Depends(auth)])
    def passes_get(name: str, pid: str) -> dict[str, Any]:
        try:
            return pa.get(project(name), pid)
        except pa.PassError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/projects/{name}/passes/{pid}/cancel", dependencies=[Depends(auth)])
    def passes_cancel(name: str, pid: str) -> dict[str, Any]:
        try:
            return pa.cancel(project(name), pid)
        except pa.PassError as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/projects/{name}/passes/{pid}/report.md", dependencies=[Depends(auth)])
    def passes_markdown(name: str, pid: str) -> Response:
        try:
            r = pa.get(project(name), pid)
        except pa.PassError as e:
            raise HTTPException(404, str(e)) from e
        fname = f"{name}-{r['preset']}-{time.strftime('%Y%m%d-%H%M', time.localtime(r['created']))}.md"
        return Response(
            r["report"], media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{fname}"'},
        )  # fmt: skip

    @app.put("/projects/{name}/passes/{pid}/items/{n}", dependencies=[Depends(auth)])
    def passes_mark(name: str, pid: str, n: int, body: PassItem) -> dict[str, Any]:
        try:
            return pa.mark(project(name), pid, n, body.done)
        except pa.PassError as e:
            raise HTTPException(404, str(e)) from e

    @app.delete("/projects/{name}/passes/{pid}", dependencies=[Depends(auth)])
    def passes_delete(name: str, pid: str) -> dict[str, Any]:
        try:
            pa.delete(project(name), pid)
        except pa.PassError as e:
            raise HTTPException(404, str(e)) from e
        return {"deleted": pid}

    @app.get("/projects/{name}/suggestions", dependencies=[Depends(auth)])
    def suggestions(name: str) -> dict[str, Any]:
        p = project(name)
        busy = rp.running(p) or rl.running(p) or sw.status(p)["running"] or _consistency_running.get(p.name, False)
        return {"running": busy, "stats": props.stats(p)}

    @app.post("/projects/{name}/groups/{group}/accept", dependencies=[Depends(auth)])
    def accept_group(name: str, group: str, confirm_numbers: bool = False) -> dict[str, Any]:
        p = project(name)
        try:
            out = props.accept_group(p, group, confirm_numbers)
        except KeyError as e:
            raise HTTPException(404, f"no pending suggestions in {group}") from e
        except Conflict as e:
            raise HTTPException(409, str(e)) from e
        refresh_summaries(p)
        return out

    @app.post("/projects/{name}/groups/{group}/reject", dependencies=[Depends(auth)])
    def reject_group(name: str, group: str) -> dict[str, Any]:
        return props.reject_group(project(name), group)

    @app.get("/projects/{name}/sweep", dependencies=[Depends(auth)])
    def sweep_status(name: str) -> dict[str, Any]:
        return sw.status(project(name))

    @app.get("/projects/{name}/llm-log", dependencies=[Depends(auth)])
    def llm_log(name: str, limit: int = 100, purpose: str | None = None) -> dict[str, Any]:
        """The newest model calls first, in brief; GET .../llm-log/{id} for one in full."""
        p = project(name)
        rows = [llmlog.summary(e) for e in reversed(llmlog.entries(p))]
        purposes = sorted({r["purpose"] for r in rows if r["purpose"]})
        if purpose:
            rows = [r for r in rows if r["purpose"] == purpose]
        return {"calls": rows[:limit], "total": len(rows), "purposes": purposes, "config": ctxconfig.load(p)["llm_log"]}

    @app.get("/projects/{name}/llm-log/{cid}", dependencies=[Depends(auth)])
    def llm_log_entry(name: str, cid: str) -> dict[str, Any]:
        for e in llmlog.entries(project(name)):
            if e.get("id") == cid:
                return e
        raise HTTPException(404, f"no logged call {cid}")

    @app.delete("/projects/{name}/llm-log", dependencies=[Depends(auth)])
    def llm_log_clear(name: str) -> dict[str, str]:
        llmlog.clear(project(name))
        return {"cleared": name}

    @app.post("/projects/{name}/compile-fixes", dependencies=[Depends(auth)])
    def compile_fixes(name: str, body: FixRequest) -> dict[str, Any]:
        """A fix (or a note) for each compile problem the author picked."""
        p = project(name)
        paper_alias = ctxconfig.load(p)["model"]["edits"]
        alias = body.model or (paper_alias if paper_alias in getattr(model, "aliases", []) else None)
        try:
            complete = llmlog.wrap(p, model.completer(alias), alias)
        except LLMError as e:
            raise HTTPException(400, str(e)) from e
        paper = ctx.paper_context(p, cache=getattr(model, "caching", False))
        made = cf.propose(p, body.problems[:30], complete, alias or model.default, paper)
        return {"proposals": made}

    @app.post("/projects/{name}/sweep/learn-again", dependencies=[Depends(auth)])
    def sweep_learn_again(name: str) -> dict[str, Any]:
        """Start learning house-style rules again after it settled."""
        return sw.learn_again(project(name))

    @app.post("/projects/{name}/sweep", dependencies=[Depends(auth)])
    def sweep_run(name: str, body: SweepRequest, wait: bool = False) -> dict[str, Any]:
        """Look over recent changes: follow-ups and house-style rules, as proposals in Review."""
        return start_sweep(project(name), body, wait)

    @app.get("/projects/{name}/summaries", dependencies=[Depends(auth)])
    def summaries_state(name: str) -> dict[str, Any]:
        return sm.state(project(name))

    @app.post("/projects/{name}/summaries/refresh", dependencies=[Depends(auth)])
    def summaries_refresh(name: str, wait: bool = False) -> dict[str, Any]:
        p = project(name)
        complete = summarizer(p)
        if complete is None:
            raise HTTPException(400, "the mock model writes no summaries: start with --router")
        if wait:
            return sm.refresh(p, complete)
        sm.refresh_later(p, complete)
        return sm.state(p)

    @app.get("/projects/{name}/pdf", dependencies=[Depends(auth)])
    def pdf(name: str) -> FileResponse:
        p = project(name)
        if not p.pdf.exists():
            raise HTTPException(404, "not compiled yet")
        return FileResponse(p.pdf, media_type="application/pdf", headers={"Cache-Control": "no-store"})

    @app.post("/projects/{name}/synctex/edit", dependencies=[Depends(auth)])
    def synctex_edit(name: str, body: PdfPoint) -> list[dict[str, Any]]:
        return tex.pdf_to_source(project(name), body.page, body.x, body.y)

    @app.post("/projects/{name}/synctex/view", dependencies=[Depends(auth)])
    def synctex_view(name: str, body: SourcePoint) -> list[dict[str, Any]]:
        try:
            return tex.source_to_pdf(project(name), body.path, body.line, body.column)
        except ProjectError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/projects/{name}/synctex/view-many", dependencies=[Depends(auth)])
    def synctex_view_many(name: str, body: PdfPlaces) -> dict[str, Any]:
        """The first PDF box of many source places at once (margin markers)."""
        p = project(name)
        out: dict[str, Any] = {}
        for pt in body.points[:200]:
            try:
                boxes = tex.source_to_pdf(p, str(pt["path"]), int(pt.get("line") or 1), 0)
            except (ProjectError, KeyError, ValueError):
                boxes = []
            out[str(pt.get("id"))] = boxes[0] if boxes else None
        return out

    @app.post("/projects/{name}/annotations", dependencies=[Depends(auth)])
    def annotations(name: str, body: AnnotationBatch) -> dict[str, Any]:
        p = project(name)
        # this browser's choice, else the paper's (proef-context.yaml model.edits), else the router's default
        paper_alias = ctxconfig.load(p)["model"]["edits"]
        if paper_alias not in getattr(model, "aliases", []):
            paper_alias = ""
        alias = body.model or paper_alias or None
        try:
            complete = llmlog.wrap(p, model.completer(alias), alias)
        except LLMError as e:
            raise HTTPException(400, str(e)) from e
        paper = ctx.paper_context(p, cache=getattr(model, "caching", False))
        # routing a remark that names no place is a small call: a "fast" alias if there is one
        aliases = getattr(model, "aliases", [])
        route = llmlog.wrap(p, model.completer("fast"), "fast") if "fast" in aliases and alias != "fast" else None
        lines = ctxconfig.load(p)["source_window"]["lines"]
        made = props.propose_all(p, body.annotations, complete, alias or model.default, lines, paper, route)
        refresh_summaries(p)
        return {"proposals": made}

    @app.get("/projects/{name}/inbox", dependencies=[Depends(auth)])
    def inbox_list(name: str) -> list[dict[str, Any]]:
        return inbox.items(project(name))

    @app.post("/projects/{name}/inbox", dependencies=[Depends(auth)])
    def inbox_add(name: str, body: InboxItem) -> dict[str, Any]:
        try:
            return inbox.add(project(name), body.text, body.title, body.origin)
        except inbox.InboxError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/projects/{name}/inbox/{item}", dependencies=[Depends(auth)])
    def inbox_get(name: str, item: str) -> dict[str, Any]:
        try:
            row, text = inbox.get(project(name), item)
        except inbox.InboxError as e:
            raise HTTPException(404, str(e)) from e
        return {**row, "text": text}

    @app.delete("/projects/{name}/inbox/{item}", dependencies=[Depends(auth)])
    def inbox_delete(name: str, item: str) -> dict[str, str]:
        try:
            inbox.delete(project(name), item)
        except inbox.InboxError as e:
            raise HTTPException(404, str(e)) from e
        return {"deleted": item}

    @app.get("/projects/{name}/outline", dependencies=[Depends(auth)])
    def outline(name: str) -> list[dict[str, Any]]:
        """The parts of the paper a remark can name, with their place in the sources."""
        paper = rg.Paper(project(name))
        rows = []
        for key, reg in paper.outline():
            src = paper.text[reg.file]
            rows.append(
                {
                    "key": key,
                    "label": reg.label,
                    "file": reg.file,
                    "start": reg.start,
                    "end": reg.end,
                    "line_start": src.count("\n", 0, reg.start) + 1,
                    "line_end": src.count("\n", 0, reg.end) + 1,
                    "words": len(src[reg.start : reg.end].split()),
                }
            )
        return rows

    @app.get("/projects/{name}/context", dependencies=[Depends(auth)])
    def context(name: str) -> dict[str, Any]:
        """What the model is told about this paper besides the edit window."""
        p = project(name)
        c = ctx.paper_context(p, cache=getattr(model, "caching", False))
        return {
            "style_file": ctx.STYLE_FILE if (p.root / ctx.STYLE_FILE).exists() else None,
            "style": c.style,
            "paper": c.paper,
            "map": ctx.paper_map(p),
            "decisions": c.decisions,
            "summaries": sm.state(p),
            "prompt_caching": c.cache,
            "characters": len(c.style) + len(c.paper) + len(c.decisions),
        }

    @app.get("/projects/{name}/proposals", dependencies=[Depends(auth)])
    def list_proposals(name: str) -> list[dict[str, Any]]:
        recs = sorted(project(name).proposals().values(), key=lambda r: -r["created"])
        return [props.with_numbers(r) for r in recs]

    @app.post("/projects/{name}/proposals/{pid}/accept", dependencies=[Depends(auth)])
    def accept(name: str, pid: str, confirm_numbers: bool = False) -> dict[str, Any]:
        try:
            p = project(name)
            out = props.accept(p, pid, confirm_numbers)
            refresh_summaries(p)
            suggesting = False
            if out.get("kind") not in props.SUGGESTED:
                # the same change elsewhere: suggestions appear in Review shortly
                check, alias = repeat_model(p)
                suggesting = rp.suggest_later(p, out, check, alias)
            if sw.due(p):  # every so many accepted edits, look over them
                start_sweep(p)
            return {**out, "suggesting": suggesting}
        except KeyError as e:
            raise HTTPException(404, f"no proposal {pid}") from e
        except Conflict as e:
            raise HTTPException(409, str(e)) from e

    @app.post("/projects/{name}/proposals/{pid}/reject", dependencies=[Depends(auth)])
    def reject(name: str, pid: str) -> dict[str, Any]:
        try:
            return props.reject(project(name), pid)
        except KeyError as e:
            raise HTTPException(404, f"no proposal {pid}") from e

    @app.post("/projects/{name}/commit", dependencies=[Depends(auth)])
    def commit(name: str, message: str = "Save point") -> dict[str, Any]:
        return {"commit": project(name).commit(message)}

    @app.get("/projects/{name}/versions/{cid}", dependencies=[Depends(auth)])
    def version(name: str, cid: str) -> dict[str, Any]:
        try:
            return project(name).show(cid)
        except ProjectError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/projects/{name}/versions/{cid}/undo", dependencies=[Depends(auth)])
    def version_undo(name: str, cid: str) -> dict[str, Any]:
        """Undo one version's change, keeping everything since."""
        p = project(name)
        try:
            full = p._commit_id(cid)
            head = p.undo(cid)
        except ProjectError as e:
            raise HTTPException(400, str(e)) from e
        except Conflict as e:
            raise HTTPException(409, str(e)) from e
        undone = props.mark_undone(p, [full])
        refresh_summaries(p)
        return {"commit": head, "undone": [r["id"] for r in undone]}

    @app.post("/projects/{name}/versions/{cid}/restore", dependencies=[Depends(auth)])
    def version_restore(name: str, cid: str) -> dict[str, Any]:
        """The whole paper as it was at a version (a new commit, itself undoable)."""
        p = project(name)
        try:
            head, later = p.restore(cid)
        except ProjectError as e:
            raise HTTPException(400, str(e)) from e
        undone = props.mark_undone(p, later)
        refresh_summaries(p)
        return {"commit": head, "rolled_back": len(later), "undone": [r["id"] for r in undone]}

    @app.post("/projects/{name}/proposals/{pid}/undo", dependencies=[Depends(auth)])
    def proposal_undo(name: str, pid: str) -> dict[str, Any]:
        """Undo an accepted edit: its commit is reversed, everything since stays."""
        p = project(name)
        rec = p.proposals().get(pid)
        if not rec or rec.get("status") != "accepted" or not rec.get("commit"):
            raise HTTPException(400, "only an accepted edit with a commit can be undone")
        return version_undo(name, rec["commit"])

    # ---- GitHub (any git remote) ---------------------------------------------------

    @app.post("/projects/clone", dependencies=[Depends(auth)])
    def clone_project(body: CloneProject) -> dict[str, Any]:
        try:
            p = store.clone(body.url, body.name, body.main)
        except ProjectError as e:
            raise HTTPException(400, str(e)) from e
        return {"name": p.name, "main": p.main}

    @app.get("/projects/{name}/remote", dependencies=[Depends(auth)])
    def remote(name: str, fetch: bool = False) -> dict[str, Any]:
        return project(name).remote(fetch)

    @app.put("/projects/{name}/remote", dependencies=[Depends(auth)])
    def set_remote(name: str, body: RemoteUrl) -> dict[str, Any]:
        try:
            return project(name).set_remote(body.url)
        except ProjectError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/projects/{name}/push", dependencies=[Depends(auth)])
    def push(name: str) -> dict[str, Any]:
        try:
            return project(name).push()
        except ProjectError as e:
            raise HTTPException(400, str(e)) from e
        except Conflict as e:
            raise HTTPException(409, str(e)) from e

    @app.post("/projects/{name}/pull", dependencies=[Depends(auth)])
    def pull(name: str) -> dict[str, Any]:
        p = project(name)
        try:
            out = p.pull()
        except ProjectError as e:
            raise HTTPException(400, str(e)) from e
        except Conflict as e:
            raise HTTPException(409, str(e)) from e
        if out.get("pulled"):
            refresh_summaries(p)
        return out

    # ---- changes on main: digests of what arrived from elsewhere -------------------------

    def _git_head(p: Any) -> str:
        return str(rv._out(p, "rev-parse", "HEAD").strip())

    def digest_call(fn: Any, *args: Any) -> dict[str, Any]:
        try:
            return dict(fn(*args))
        except ProjectError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/projects/{name}/digests", dependencies=[Depends(auth)])
    def digests_list(name: str) -> dict[str, Any]:
        p = project(name)
        rows = dg.listing(p)
        return {"digests": rows, "unread": sum(1 for r in rows if not r["read"])}

    @app.post("/projects/{name}/digests", dependencies=[Depends(auth)])
    def digests_make(name: str, body: DigestRange) -> dict[str, Any]:
        """A digest of the commits between two versions (to omitted: the paper now)."""
        p = project(name)
        try:
            old = p._commit_id(body.since)
            new = p._commit_id(body.to) if body.to else _git_head(p)
        except ProjectError as e:
            raise HTTPException(404, str(e)) from e
        d = dg.make(p, old, new, "asked")
        if d is None:
            raise HTTPException(400, "no commits between those versions")
        return d

    @app.get("/projects/{name}/digests/{did}", dependencies=[Depends(auth)])
    def digests_get(name: str, did: str) -> dict[str, Any]:
        return digest_call(dg.get, project(name), did)

    @app.get("/projects/{name}/digests/{did}/image", dependencies=[Depends(auth)])
    def digests_image(name: str, did: str, sha: str, path: str, side: str = "after") -> Response:
        try:
            data, kind = dg.image(project(name), did, sha, path, "before" if side == "before" else "after")
        except ProjectError as e:
            raise HTTPException(404, str(e)) from e
        return Response(data, media_type=kind, headers={"Cache-Control": "private, max-age=3600"})

    @app.post("/projects/{name}/digests/{did}/read", dependencies=[Depends(auth)])
    def digests_read(name: str, did: str, read: bool = True) -> dict[str, Any]:
        p = project(name)
        return digest_call(dg.mark_read, p, did, rv._who(p), read)

    @app.post("/projects/{name}/digests/{did}/summary", dependencies=[Depends(auth)])
    def digests_summary(name: str, did: str) -> dict[str, Any]:
        """A model's plain-words summary of the digest (the pass model: best, unless set)."""
        p = project(name)
        complete, _alias = pass_model(p, "frontier")  # a diff summary: a quick model is enough
        try:
            return dict(dg.summarise(p, did, complete))
        except ProjectError as e:
            raise HTTPException(400, str(e)) from e
        except Exception as e:  # noqa: BLE001 - the model call failed: say so
            raise HTTPException(502, f"the summary failed: {type(e).__name__}: {str(e)[:300]}") from e

    # ---- incoming reviews: review/* branches from outside sessions -------------------------

    def review_call(fn: Any, *args: Any) -> dict[str, Any]:
        try:
            return dict(fn(*args))
        except ProjectError as e:
            raise HTTPException(400, str(e)) from e
        except Conflict as e:
            raise HTTPException(409, str(e)) from e

    @app.get("/projects/{name}/reviews", dependencies=[Depends(auth)])
    def reviews_list(name: str, fetch: bool = False) -> dict[str, Any]:
        p = project(name)
        err = rv.fetch(p) if fetch else None
        return {"fetch_error": err, "reviews": rv.listing(p)}

    @app.get("/projects/{name}/reviews/{rid}", dependencies=[Depends(auth)])
    def reviews_get(name: str, rid: str) -> dict[str, Any]:
        return review_call(rv.get, project(name), rid)

    @app.post("/projects/{name}/reviews/{rid}/changes/{sha}/take", dependencies=[Depends(auth)])
    def reviews_take(
        name: str, rid: str, sha: str, confirm_numbers: bool = False, with_earlier: bool = False
    ) -> dict[str, Any]:
        """Take one change; with_earlier: together with the earlier changes it builds on."""
        p = project(name)
        out = review_call(rv.accept, p, rid, sha, confirm_numbers, with_earlier)
        refresh_summaries(p)
        return out

    @app.post("/projects/{name}/reviews/{rid}/changes/{sha}/leave", dependencies=[Depends(auth)])
    def reviews_leave(name: str, rid: str, sha: str, body: LeaveChange) -> dict[str, Any]:
        return review_call(rv.reject, project(name), rid, sha, body.why)

    @app.post("/projects/{name}/reviews/{rid}/changes/{sha}/undecide", dependencies=[Depends(auth)])
    def reviews_undecide(name: str, rid: str, sha: str) -> dict[str, Any]:
        return review_call(rv.undecide, project(name), rid, sha)

    @app.post("/projects/{name}/reviews/{rid}/finish", dependencies=[Depends(auth)])
    def reviews_finish(name: str, rid: str, body: FinishReview) -> dict[str, Any]:
        p = project(name)
        out = review_call(rv.finish, p, rid, body.statement, body.leave_open)
        refresh_summaries(p)
        return out

    @app.post("/projects/{name}/reviews/{rid}/changes/{sha}/already", dependencies=[Depends(auth)])
    def reviews_already(name: str, rid: str, sha: str) -> dict[str, Any]:
        """Record a change the paper already has (or that a later change it has overwrote)."""
        return review_call(rv.already, project(name), rid, sha)

    @app.post("/projects/{name}/reviews/{rid}/take-remaining", dependencies=[Depends(auth)])
    def reviews_take_remaining(name: str, rid: str, confirm_numbers: bool = False) -> dict[str, Any]:
        """Take every open change in branch order, stopping at the first that does not
        apply or changes numbers not yet confirmed."""
        p = project(name)
        out = review_call(rv.take_remaining, p, rid, confirm_numbers)
        refresh_summaries(p)
        return out

    @app.post("/projects/{name}/reviews/{rid}/reopen", dependencies=[Depends(auth)])
    def reviews_reopen(name: str, rid: str) -> dict[str, Any]:
        return review_call(rv.reopen, project(name), rid)

    @app.post("/projects/{name}/reviews/{rid}/follow-up", dependencies=[Depends(auth)])
    def reviews_follow_up(name: str, rid: str) -> dict[str, Any]:
        """A new review branch that offers only the changes not taken."""
        return review_call(rv.follow_up, project(name), rid)

    @app.get("/projects/{name}/reviews/{rid}/changes/{sha}/image", dependencies=[Depends(auth)])
    def reviews_image(name: str, rid: str, sha: str, path: str, side: str = "after") -> Response:
        """An image a review change touches, before or after the change."""
        try:
            data, kind = rv.blob(project(name), rid, sha, path, "before" if side == "before" else "after")
        except ProjectError as e:
            raise HTTPException(404, str(e)) from e
        return Response(data, media_type=kind, headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/projects/{name}/numbers", dependencies=[Depends(auth)])
    def numbers_compare(name: str, old: str = "HEAD", new: str | None = None) -> dict[str, Any]:
        """The number ledger: every number in the LaTeX sources at two versions
        (new omitted: the files as they are now), compared."""
        p = project(name)
        try:
            for ref in (old, new):
                if ref is not None:
                    p._commit_id(ref)
        except ProjectError as e:
            raise HTTPException(404, str(e)) from e
        return rv.number_ledger(p, old, new)

    # ---- provenance: the whole history as one record ---------------------------------------

    @app.get("/projects/{name}/provenance.zip", dependencies=[Depends(auth)])
    def provenance_zip(name: str) -> FileResponse:
        """The provenance record (RO-Crate around a pygrits graph) as a zip to download."""
        import shutil as _sh

        from .provenance import export

        p = project(name)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        out = p.build / f"provenance-{stamp}"
        export(p, out, settings.tiled_uri, settings.tiled_api_key)
        z = _sh.make_archive(str(out), "zip", root_dir=out)
        return FileResponse(z, media_type="application/zip", filename=f"{name}-provenance-{stamp}.zip")

    # ---- AGENTS.md: rules for outside LLM sessions ----------------------------------------

    @app.get("/projects/{name}/agents", dependencies=[Depends(auth)])
    def agents_state(name: str) -> dict[str, Any]:
        return ag.status(project(name))

    @app.post("/projects/{name}/agents", dependencies=[Depends(auth)])
    def agents_write(name: str) -> dict[str, Any]:
        """Add or update the rules in AGENTS.md (and a CLAUDE.md pointer), as a commit."""
        return ag.write(project(name))

    @app.get("/projects/{name}/history", dependencies=[Depends(auth)])
    def history(name: str) -> list[dict[str, Any]]:
        return project(name).history(50)

    return app
