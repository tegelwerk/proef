"""``proef up``: the whole editor from one command, for an installed proefwerk.

Starts a Tiled server (stem's sessions and transcripts, and proef's edit trail),
the stem voice server, and then the editor API with the dashboard, all behind one
address (site.py). Ctrl-C stops everything. Logs go to <data>/logs.

The defaults match start_all.sh (the development script in the repository), so
both use the same data, the same projects and the same ports for Tiled and stem.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROUTERS = Path(__file__).parent / "routers"
NAMED = {"cborg": "router.cborg.yaml", "cborg-free": "router.cborg-free.yaml", "example": "router.example.yaml"}


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--host", default="127.0.0.1", help="address to serve on (default 127.0.0.1: this machine only)")
    p.add_argument("--port", type=int, default=5180, help="the one port to open in the browser (default 5180)")
    p.add_argument("--projects", default=os.environ.get("STEM_TEX_PROJECTS", "~/proef-projects"))
    p.add_argument("--data", default="~/stem-data", help="Tiled data and logs (default ~/stem-data)")
    p.add_argument(
        "--router",
        help="model router: cborg, cborg-free, example, mock, or a YAML file "
        "(default: PROEF_ROUTER, else ./router.yaml, else cborg when a CBorg key is set, else mock)",
    )
    p.add_argument("--mock-speech", action="store_true", help="no speech model: type remarks under Settings")
    p.add_argument("--model", help="Whisper model for stem (default: the backend's)")
    p.add_argument("--no-tiled", action="store_true", help="keep stem sessions in memory and the trail in .proef/ only")
    p.add_argument("--tiled-port", type=int, default=8000)
    p.add_argument("--stem-port", type=int, default=8443)
    p.add_argument("--token", help="require this bearer token for the editor API (for --host other than localhost)")
    p.add_argument("--no-browser", action="store_true")


def say(msg: str) -> None:
    print(f"\033[1m{msg}\033[0m", flush=True)


def fail(msg: str) -> int:
    print(f"proef up: {msg}", file=sys.stderr, flush=True)
    return 1


def _busy(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _exe(name: str) -> str | None:
    """A command from this Python's environment first, then PATH."""
    here = Path(sys.executable).parent / name
    return str(here) if here.exists() else shutil.which(name)


def _router(arg: str | None) -> tuple[str | None, str]:
    """(router YAML path or None for mock, how it was chosen)."""
    choice = arg or os.environ.get("PROEF_ROUTER")
    if not choice and Path("router.yaml").is_file():
        choice = "router.yaml"
    if not choice:
        if os.environ.get("CBORG_API_KEY") or Path("~/.cborg_api_key").expanduser().is_file():
            choice = "cborg"
        else:
            return None, "mock (no model keys found: pass --router, see `proef up --help`)"
    if choice == "mock":
        return None, "mock"
    if choice in NAMED:
        return str(ROUTERS / NAMED[choice]), choice
    if not Path(choice).expanduser().is_file():
        raise SystemExit(fail(f"router file not found: {choice} (or use one of {', '.join(NAMED)}, mock)"))
    return str(Path(choice).expanduser().resolve()), choice


def _cborg_key(router: str) -> str | None:
    """CBorg routers read CBORG_API_KEY; take it from ~/.cborg_api_key when it is not set."""
    if "CBORG_API_KEY" not in Path(router).read_text() or os.environ.get("CBORG_API_KEY"):
        return None
    f = Path("~/.cborg_api_key").expanduser()
    if not f.is_file():
        return "the router uses CBORG_API_KEY: export it, or put the key in ~/.cborg_api_key (chmod 600)"
    os.environ["CBORG_API_KEY"] = f.read_text().strip()
    return None


class Services:
    def __init__(self, logs: Path):
        self.logs = logs
        self.procs: list[tuple[str, subprocess.Popen[bytes]]] = []

    def start(self, name: str, cmd: list[str], env: dict[str, str] | None = None) -> Path:
        log = self.logs / f"{name}.log"
        fh = open(log, "wb")  # noqa: SIM115 - kept open for the life of the process
        p = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT, env={**os.environ, **(env or {})},
                             start_new_session=True)  # fmt: skip
        self.procs.append((name, p))
        print(f"  {name}: pid {p.pid} (log: {log})", flush=True)
        return log

    def wait(self, name: str, url: str, seconds: int, log: Path) -> None:
        import httpx

        p = self.procs[-1][1]
        print(f"  waiting for {name} ", end="", flush=True)
        for i in range(seconds):
            with contextlib.suppress(httpx.HTTPError):
                if httpx.get(url, timeout=2).status_code < 500:
                    print(f" up ({i}s)", flush=True)
                    return
            if p.poll() is not None:
                print(flush=True)
                tail = log.read_text(errors="replace").splitlines()[-25:]
                raise SystemExit(fail(f"{name} stopped during start-up; last lines of {log}:\n" + "\n".join(tail)))
            print("." if i % 10 else f"{i}s", end="", flush=True)
            time.sleep(1)
        raise SystemExit(fail(f"{name} did not answer at {url} within {seconds} s; see {log}"))

    def stop(self) -> None:
        for _, p in reversed(self.procs):
            with contextlib.suppress(ProcessLookupError):
                os.killpg(p.pid, signal.SIGTERM)
        end = time.time() + 5
        for _, p in self.procs:
            with contextlib.suppress(subprocess.TimeoutExpired):
                p.wait(max(0.1, end - time.time()))
            if p.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(p.pid, signal.SIGKILL)


def run(args: argparse.Namespace) -> int:
    import uvicorn

    from . import compile as tex
    from .server import Settings
    from .site import create_site, dashboard_built

    if not dashboard_built():
        return fail(
            "this proef has no built dashboard (an editable install from a clone?). "
            "Run `npm run build:package` in dashboard/, or use ./start_all.sh in the clone."
        )
    router, how = _router(args.router)
    if router:
        problem = _cborg_key(router)
        if problem:
            return fail(problem)
        try:
            import litellm  # noqa: F401
        except ImportError:
            return fail('the model router needs litellm: pip install "proefwerk[mac]" (or [linux])')
    if not args.mock_speech:  # stem would quietly fall back to typed remarks
        from .cli import _speech_check

        engine = _speech_check()[0]
        if "missing" in engine:
            return fail(engine.split("missing: ", 1)[1] + " -- or run with --mock-speech to type remarks")
    data = Path(args.data).expanduser()
    logs = data / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    tiled_on = not args.no_tiled
    ports = ((tiled_on, args.tiled_port, "Tiled"), (True, args.stem_port, "stem"), (True, args.port, "proef"))
    for on, port, what in ports:
        if on and _busy(port):
            return fail(f"port {port} ({what}) is in use: stop what runs there, or pass another port")
    missing = [t for t, found in tex.tools().items() if not found]
    if missing:
        print(f"  note: not found: {', '.join(missing)} (install MacTeX, or TeX Live, to compile papers)", flush=True)

    svc = Services(logs)
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        say("Starting")
        key = None
        stem_env = {"STEM_TOKENS": os.environ.get("STEM_TOKENS", "dev:dev-user")}
        stem_cmd = [_exe("stem") or "stem", "serve", "--host", "127.0.0.1", "--port", str(args.stem_port)]
        if tiled_on:
            tiled = _exe("tiled")
            if not tiled:
                return fail('Tiled is not installed: pip install "proefwerk[mac]" (or run with --no-tiled)')
            td = data / "tiled"
            (td / "data").mkdir(parents=True, exist_ok=True)
            kf = td / ".api_key"
            if not kf.exists():  # made once, readable by this user only; start_all.sh uses the same file
                with contextlib.suppress(FileExistsError):
                    fd = os.open(kf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(fd, "w") as f:
                        f.write(secrets.token_hex(16))
            key = kf.read_text().strip()
            init = [] if (td / "catalog.db").exists() else ["--init"]
            cmd = [tiled, "serve", "catalog", str(td / "catalog.db"), *init, "--write", str(td / "data"),
                   "--api-key", key, "--host", "127.0.0.1", "--port", str(args.tiled_port)]  # fmt: skip
            log = svc.start("tiled", cmd)
            svc.wait("Tiled", f"http://127.0.0.1:{args.tiled_port}/api/v1/", 60, log)
            stem_cmd += ["--tiled-uri", f"http://127.0.0.1:{args.tiled_port}"]
            stem_env["STEM_TILED_API_KEY"] = key
        else:
            stem_cmd += ["--memory"]
        stem_cmd += ["--mock"] if args.mock_speech else []
        stem_cmd += ["--model", args.model] if args.model else []
        log = svc.start("stem", stem_cmd, stem_env)
        if not args.mock_speech:
            print("  (stem loads the speech model first; the first time this includes a download)", flush=True)
        svc.wait("stem", f"http://127.0.0.1:{args.stem_port}/health", 900, log)

        st = Settings(
            projects=args.projects,
            router=router or "mock",
            token=args.token,
            stem_url=f"http://127.0.0.1:{args.stem_port}",
            tiled_uri=f"http://127.0.0.1:{args.tiled_port}" if tiled_on else None,
            tiled_api_key=key,
        )
        site = create_site(st, st.stem_url)
        shown = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
        url = f"http://{shown}:{args.port}/"
        say(f"proef is up: {url}")
        print(f"  projects  {Path(args.projects).expanduser()}", flush=True)
        print(f"  models    {how}", flush=True)
        print(f"  speech    {'mock (type remarks under Settings)' if args.mock_speech else 'stem, local Whisper'}")
        print(f"  trail     {'Tiled, data in ' + str(data / 'tiled') if tiled_on else 'this machine only'}")
        print(f"  logs      {logs}\n  Ctrl-C stops everything.", flush=True)
        if not args.no_browser:
            threading.Timer(1.5, lambda: webbrowser.open(url)).start()
        uvicorn.run(site, host=args.host, port=args.port, log_level="warning")
    except KeyboardInterrupt:
        pass
    finally:
        print(flush=True)
        say("Stopping")
        svc.stop()
    return 0
