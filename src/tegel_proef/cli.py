"""proef: the editor's control API (the Finch app proxies /api to it)."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def _latex(args: argparse.Namespace) -> int:
    import json as _json

    from . import latex as lx

    tex_dir = Path(args.tex_dir)
    pdf = Path(args.pdf) if args.pdf else None
    if args.action == "locate":
        point = (args.x, args.y) if args.x is not None and args.y is not None else None
        sp = lx.locate(tex_dir, args.quote, pdf=pdf, page=args.page, point=point)
        if not sp:
            print("not found")
            return 1
        print(f"{sp.file}:{sp.line_start}-{sp.line_end}  [{sp.method} {sp.score}]")
        print(sp.text)
        return 0
    anns = _json.loads(Path(args.annotations).read_text())
    anns = anns if isinstance(anns, list) else [anns]
    reqs = lx.requests_from_annotations(anns)
    complete = None
    if args.action == "edit":
        if args.mock:
            complete = lambda m: '{"edits": [], "note": "mock: no edit"}'  # noqa: E731
        else:
            if not args.model:
                print("give --model (a LiteLLM model name) or --mock")
                return 2
            complete = lx.litellm_complete(args.model)
    results: list[dict[str, object]] = []
    pending: dict[str, str] = {}
    for r in reqs:
        sp = lx.locate_request(tex_dir, r, pdf, read=lambda f: pending.get(f) or Path(f).read_text())
        if not sp:
            what = r.quote[:60] if r.quote else f"{r.kind} {r.figure or ''} on p{r.page}"
            print(f"-- not found in the source: {what!r}")
            continue
        where = f"{Path(sp.file).name}:{sp.line_start}-{sp.line_end} [{sp.method} {sp.score}]"
        print(f"-- {r.instruction!r}\n   {where} {sp.text[:70]!r}")
        if complete is None:
            results.append({"request": r.instruction, "span": vars(sp)})
            continue
        src = pending.get(sp.file) or Path(sp.file).read_text()
        p = lx.propose(src, sp, r.instruction, complete, kind=r.kind, utterance=r.utterance)
        if p.error:
            print(f"   not applied: {p.error}")
        elif p.diff:
            print(p.diff)
            pending[sp.file] = p.new_source
        if p.note:
            print(f"   note: {p.note}")
        results.append(lx.as_dict(p))
    if args.out:
        Path(args.out).write_text(_json.dumps(results, indent=1, default=str))
    if args.action == "edit" and args.apply:
        for f, new in pending.items():
            Path(f).write_text(new)
            print(f"wrote {f}")
    elif args.action == "edit" and pending:
        print("(review the diffs; rerun with --apply to write them)")
    return 0


def _speech_check() -> list[str]:
    """What stem needs to hear you: a speech engine for this machine, and ffmpeg."""
    import importlib.util
    import platform
    import shutil

    mac = platform.system() == "Darwin" and platform.machine() == "arm64"
    want, extra = ("mlx_whisper", "mac") if mac else ("faster_whisper", "linux")
    have = [m for m in ("mlx_whisper", "faster_whisper") if importlib.util.find_spec(m)]
    if want in have:
        engine = f"speech    {want.replace('_', '-')} found"
    elif have:
        engine = (
            f"speech    {have[0].replace('_', '-')} found (on this machine {want.replace('_', '-')} is the usual one)"
        )
    else:
        engine = f'speech    missing: pip install "proefwerk[{extra}]" (in a clone: pip install -e ".[{extra}]")'
    ff = (
        "ffmpeg    found"
        if shutil.which("ffmpeg")
        else "ffmpeg    missing: brew install ffmpeg (or conda install -c conda-forge ffmpeg)"
    )
    return [engine, ff]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="proef", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the control API")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8020)
    s.add_argument("--projects", help="folder holding the projects (default ~/proef-projects)")
    s.add_argument("--router", help="LiteLLM router YAML, or 'mock' (default: mock)")
    s.add_argument("--token", help="require this bearer token")
    s.add_argument("--stem-url", help="stem server for push-to-talk (default http://127.0.0.1:8443)")
    s.add_argument("--tiled-uri", help="Tiled server for the edit trail (the one stem uses); default: none")
    s.add_argument("--tiled-api-key", help="API key for that Tiled server")
    u = sub.add_parser("up", help="start everything (Tiled, stem, the editor and dashboard) behind one address")
    from .up import add_arguments

    add_arguments(u)
    pv = sub.add_parser("provenance", help="the paper's whole history as one provenance record (RO-Crate + pygrits)")
    pv.add_argument("project", help="the project's folder name (under --projects)")
    pv.add_argument("--projects", default=os.environ.get("STEM_TEX_PROJECTS", "~/proef-projects"))
    pv.add_argument("--out", help="folder to write (default: <project>/.build/provenance-<date>)")
    pv.add_argument(
        "--tiled-uri", default=os.environ.get("PROEF_TILED_URI"), help="also read the edit trail from Tiled"
    )
    pv.add_argument("--tiled-api-key", default=os.environ.get("PROEF_TILED_API_KEY"))
    c = sub.add_parser("check", help="check TeX tools, the router config, the speech engine and ffmpeg")
    c.add_argument("--router")
    b = sub.add_parser("bench", help="score each router alias on a fixed set of edit tasks")
    b.add_argument("--router", required=True, help="LiteLLM router YAML")
    b.add_argument("--aliases", help="comma-separated aliases (default: all)")
    b.add_argument("--repeats", type=int, default=1, help="run every task this many times")
    b.add_argument("--out", help="write all rows as JSON")
    lt = sub.add_parser("latex", help="map PDF annotations to LaTeX source; propose LLM edits")
    lt.add_argument("action", choices=["locate", "spans", "edit"])
    lt.add_argument("tex_dir", help="folder with the .tex sources")
    lt.add_argument("--pdf", help="compiled PDF (built with -synctex=1)")
    lt.add_argument("--annotations", help="Web Annotation JSON exported by stem's pdf toy (spans, edit)")
    lt.add_argument("--quote", default="", help="text to find (locate)")
    lt.add_argument("--page", type=int)
    lt.add_argument("--x", type=float, help="PDF points from the left (locate)")
    lt.add_argument("--y", type=float, help="PDF points from the top (locate)")
    lt.add_argument("--model", help="LiteLLM model name (edit)")
    lt.add_argument("--mock", action="store_true", help="no LLM: show spans and an empty proposal")
    lt.add_argument("--apply", action="store_true", help="write the proposed edits")
    lt.add_argument("--out", help="write results as JSON")

    args = ap.parse_args(argv)

    if args.cmd == "latex":
        return _latex(args)
    if args.cmd == "provenance":
        import time as _time

        from .projects import ProjectStore
        from .provenance import export

        proj = ProjectStore(Path(args.projects).expanduser()).get(args.project)
        dest = Path(args.out).expanduser() if args.out else proj.build / f"provenance-{_time.strftime('%Y%m%d-%H%M%S')}"
        res = export(proj, dest, args.tiled_uri, args.tiled_api_key)
        print(f"wrote {res['out']}: {res['commits']} versions, {res['nodes']} graph nodes, {res['gaps']} gaps")
        print(f"  paper {res['paper_id']} at {str(res['head'])[:12]}")
        print(f"  {res['validation']}")
        print(f"  {res['tiled']}")
        return 0
    if args.cmd == "up":
        from .up import run

        return run(args)

    from . import compile as tex
    from .llm import LLMError
    from .llm import load as load_llm

    if args.cmd == "bench":
        import json

        from . import bench
        from .llm import RouterLLM

        r = RouterLLM.from_file(args.router)
        aliases = args.aliases.split(",") if args.aliases else r.aliases
        models: dict[str, str] = {}
        for row in r.describe()["aliases"]:
            models.setdefault(row["alias"], row["model"])
        print(f"{len(bench.TASKS)} tasks x {args.repeats} on the article template\n")
        print(f"{'alias':12s} {'model':42s} {'valid':>6s} {'right':>6s} {'intact':>7s} {'median s':>9s}")
        out = {}
        for a in aliases:
            rows = bench.run(r.completer(a), args.repeats)
            sm = bench.summarise(rows)
            out[a] = {"model": models.get(a), "summary": sm, "rows": rows}
            med = f"{sm['median_s']:.1f}" if sm["median_s"] is not None else "-"
            scores = f"{sm['valid']:6.0%} {sm['right']:6.0%} {sm['intact']:7.0%} {med:>9s}"
            print(f"{a:12s} {str(models.get(a))[:42]:42s} {scores}")
            for f in sm["failed"][:6]:
                print(f"{'':14s}- {f[:110]}")
        if args.out:
            with open(args.out, "w") as fh:
                json.dump(out, fh, indent=1, default=str)
        return 0

    if args.cmd == "check":
        ok = True
        for tool, found in tex.tools().items():
            print(f"  {tool:9s} {'found' if found else 'missing'}")
        ok &= tex.tools()["pdflatex"]
        try:
            d = load_llm(args.router).describe()
            print(
                f"  models    default {d['default']}: "
                + ", ".join(f"{r['alias']} -> {r['model']}" for r in d["aliases"])
            )
        except (LLMError, OSError) as e:
            print(f"  router    {e}")
            ok = False
        for line in _speech_check():
            print(f"  {line}")
        return 0 if ok else 1

    import uvicorn

    from .server import Settings, create_app

    st = Settings()
    if args.projects:
        st.projects = args.projects
    if args.router:
        st.router = args.router
    if args.token:
        st.token = args.token
    if args.stem_url:
        st.stem_url = args.stem_url
    if args.tiled_uri:
        st.tiled_uri = args.tiled_uri
    if args.tiled_api_key:
        st.tiled_api_key = args.tiled_api_key
    try:
        app = create_app(st)
    except LLMError as e:
        print(f"router: {e}", file=sys.stderr)
        return 2
    print(f"projects in {st.projects}; models: {'mock' if not st.router or st.router == 'mock' else st.router}")
    print(f"edit trail: {st.tiled_uri + ' (Tiled)' if st.tiled_uri else 'this machine only (no --tiled-uri)'}")
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
