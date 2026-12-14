"""One address for everything the browser needs: the dashboard, the editor API and stem.

    /            the built dashboard (any unknown path gets index.html: it routes in the browser)
    /api/...     the editor's control API (server.py)
    /stem/...    passed on to the stem server, HTTP and the WebSocket result stream

This is what ``proef up`` serves. In development the Vite server plays this part
(dashboard/vite.config.ts), with the same three prefixes.
"""

from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import FileResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from .server import Settings, create_app

WEB = Path(__file__).parent / "web"
# hop-by-hop headers stay with each connection; the rest is passed on as it came
HOP = {"connection", "keep-alive", "transfer-encoding", "upgrade", "proxy-connection", "te", "trailer", "host"}


def dashboard_built(web: Path = WEB) -> bool:
    return (web / "index.html").is_file()


def create_site(settings: Settings, stem_url: str, web: Path = WEB, llm: Any = None) -> FastAPI:
    import httpx

    stem_url = stem_url.rstrip("/")
    client = httpx.AsyncClient(base_url=stem_url, timeout=httpx.Timeout(None, connect=10), verify=False)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI):  # type: ignore[no-untyped-def]
        yield
        await client.aclose()

    site = FastAPI(title="proef", lifespan=lifespan)
    site.mount("/api", create_app(settings, llm=llm))

    @site.api_route("/stem/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
    async def stem_http(path: str, request: Request) -> Response:
        headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP}
        req = client.build_request(
            request.method, f"/{path}", params=request.query_params, headers=headers, content=await request.body()
        )
        try:
            r = await client.send(req, stream=True)
        except httpx.HTTPError as e:
            return Response(f"stem is not reachable at {stem_url}: {e}", status_code=502)
        out = {k: v for k, v in r.headers.items() if k.lower() not in HOP}
        done = BackgroundTask(r.aclose)
        return StreamingResponse(r.aiter_raw(), status_code=r.status_code, headers=out, background=done)

    @site.websocket("/stem/{path:path}")
    async def stem_ws(ws: WebSocket, path: str) -> None:
        import websockets

        target = stem_url.replace("https://", "wss://", 1).replace("http://", "ws://", 1) + f"/{path}"
        if ws.url.query:
            target += f"?{ws.url.query}"
        try:
            up = await websockets.connect(target, max_size=None, open_timeout=10)
        except Exception as e:  # refused (bad token: stem closes with 4401) or not running
            code = getattr(getattr(e, "rcvd", None), "code", None) or 1011
            await ws.close(code=code if 3000 <= code < 5000 else 1011)
            return
        await ws.accept()

        async def down() -> None:  # stem -> browser
            async for msg in up:
                if isinstance(msg, bytes):
                    await ws.send_bytes(msg)
                else:
                    await ws.send_text(msg)

        async def upstream() -> None:  # browser -> stem
            while True:
                m = await ws.receive()
                if m["type"] == "websocket.disconnect":
                    return
                if m.get("text") is not None:
                    await up.send(m["text"])
                elif m.get("bytes") is not None:
                    await up.send(m["bytes"])

        tasks = [asyncio.create_task(down()), asyncio.create_task(upstream())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            with contextlib.suppress(Exception):
                await up.close()
            with contextlib.suppress(Exception):
                await ws.close()

    root = web.resolve()

    @site.get("/{path:path}", include_in_schema=False)
    def dashboard(path: str) -> Response:
        if not dashboard_built(web):
            return Response(
                "The dashboard is not built. In a clone of tegelwerk/proef: cd dashboard && npm run build:package",
                status_code=503,
            )
        f = (root / path).resolve()
        if path and root in f.parents and f.is_file():
            return FileResponse(f)
        return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})

    return site
