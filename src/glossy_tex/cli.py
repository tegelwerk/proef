"""glossy-tex: the editor's control API (the Finch app proxies /api to it)."""

from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="glossy-tex", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the control API")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8020)
    s.add_argument("--projects", help="folder holding the projects (default ~/glossy-tex-projects)")
    s.add_argument("--router", help="LiteLLM router YAML, or 'mock' (default: mock)")
    s.add_argument("--token", help="require this bearer token")
    s.add_argument("--glossy-url", help="GLOSSY server for push-to-talk (default http://127.0.0.1:8443)")
    c = sub.add_parser("check", help="check TeX tools and the router config")
    c.add_argument("--router")
    b = sub.add_parser("bench", help="score each router alias on a fixed set of edit tasks")
    b.add_argument("--router", required=True, help="LiteLLM router YAML")
    b.add_argument("--aliases", help="comma-separated aliases (default: all)")
    b.add_argument("--repeats", type=int, default=1, help="run every task this many times")
    b.add_argument("--out", help="write all rows as JSON")
    args = ap.parse_args(argv)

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
    if args.glossy_url:
        st.glossy_url = args.glossy_url
    try:
        app = create_app(st)
    except LLMError as e:
        print(f"router: {e}", file=sys.stderr)
        return 2
    print(f"projects in {st.projects}; models: {'mock' if not st.router or st.router == 'mock' else st.router}")
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
