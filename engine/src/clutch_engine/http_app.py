"""`clutch-mcp serve`: Streamable HTTP at /mcp and the menu bar app's IPC at /ipc/*."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import os
import secrets
import signal
import socket
from typing import Any, Iterator

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from . import __version__, clients
from .engine import Engine
from .errors import ClutchError
from .hub import Hub, LocalBus
from .paths import ensure_private_dir, ipc_file, support_dir, token_file, write_private
from .security import strip_control
from .server import build_server

log = logging.getLogger("clutch.http")

DEFAULT_PORT = 47821


def load_token() -> str:
    """One stable token, so HTTP client configs keep working across restarts."""
    ensure_private_dir(support_dir())
    try:
        token = token_file().read_text("utf-8").strip()
        if len(token) >= 32:
            return token
    except OSError:
        pass
    token = secrets.token_urlsafe(32)
    write_private(token_file(), token)
    return token


class LocalOnly:
    """Require the bearer token on every request.

    Binding to 127.0.0.1 keeps other machines out, but not websites in the user's own browser,
    sandboxed apps or other accounts on the Mac, and this port can read signed-in pages.
    """

    def __init__(self, app: ASGIApp, token: str, port: int):
        self.app = app
        self.expected = f"Bearer {token}".encode()
        self.hosts = {f"127.0.0.1:{port}".encode(), f"localhost:{port}".encode()}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            problem = None
            if headers.get(b"host", b"").lower() not in self.hosts:
                problem = Response("Invalid host", 421)
            elif headers.get(b"origin", b"").lower().startswith((b"http:", b"https:", b"null")):
                problem = Response("Browser requests are not allowed", 403)
            elif not hmac.compare_digest(headers.get(b"authorization", b""), self.expected):
                problem = Response("Unauthorized", 401)
            if problem is not None:
                await problem(scope, receive, send)
                return
        elif scope["type"] == "websocket":
            return
        await self.app(scope, receive, send)


def build_app(engine: Engine, hub: Hub, token: str, port: int) -> ASGIApp:
    mcp = build_server(engine)

    def route(path: str, method: str) -> Any:
        def decorate(handler: Any) -> Any:
            async def wrapped(request: Request) -> Response:
                try:
                    body = json.loads(await request.body() or b"{}") if method == "POST" else {}
                    if not isinstance(body, dict):
                        raise ValueError
                    return JSONResponse(await handler(request, body))
                except ClutchError as error:
                    status = 404 if error.code == "NOT_FOUND" else 400
                    return JSONResponse({"error": str(error)}, status)
                except (KeyError, ValueError, TypeError):
                    return JSONResponse({"error": "BAD_REQUEST: The request is malformed."}, 400)

            mcp.custom_route(path, methods=[method], name=f"{method} {path}")(wrapped)
            return handler

        return decorate

    @route("/ipc/status", "GET")
    async def status(_: Request, __: dict[str, Any]) -> dict[str, Any]:
        return {**hub.status(), "version": __version__, "port": port, "pid": os.getpid()}

    @route("/ipc/steer-start", "POST")
    async def steer_start(_: Request, body: dict[str, Any]) -> dict[str, Any]:
        steer_id = str(body["id"])
        if not steer_id.isalnum() or len(steer_id) > 64:
            raise ValueError
        kind, steps = body.get("kind", "steer"), body.get("steps", [])
        if kind not in ("steer", "approve") or not isinstance(steps, list):
            raise ValueError
        steer = hub.start(
            steer_id,
            strip_control(str(body["domain"]))[:253],
            strip_control(str(body["instruction"]))[:600],
            kind,
            [strip_control(str(step))[:12_000] for step in steps[:30]],
        )
        return {"state": steer.state}

    @route("/ipc/steer/{steer_id}", "GET")
    async def steer_poll(request: Request, _: dict[str, Any]) -> dict[str, Any]:
        state = hub.poll(request.path_params["steer_id"])
        if state is None:
            raise ClutchError("No such steering session.", "NOT_FOUND")
        return {"state": state}

    @route("/ipc/steer-complete", "POST")
    async def steer_complete(_: Request, body: dict[str, Any]) -> dict[str, Any]:
        action = body.get("action", "handback")
        if action not in ("handback", "cancel", "allow", "allow_site"):
            raise ValueError
        if not hub.complete(str(body["id"]), action):
            raise ClutchError("No such steering session.", "NOT_FOUND")
        return {"ok": True}

    @route("/ipc/steer-end", "POST")
    async def steer_end(_: Request, body: dict[str, Any]) -> dict[str, Any]:
        hub.end(str(body["id"]))
        return {"ok": True}

    @route("/ipc/activity", "POST")
    async def activity(_: Request, body: dict[str, Any]) -> dict[str, Any]:
        hub.set_activity(int(body["pid"]), int(body["count"]))
        return {"ok": True}

    @route("/ipc/sessions", "GET")
    async def sessions(_: Request, __: dict[str, Any]) -> dict[str, Any]:
        return {"sessions": engine.store.list()}

    @route("/ipc/sessions/clear", "POST")
    async def clear_session(_: Request, body: dict[str, Any]) -> dict[str, Any]:
        domain = str(body["domain"])
        return {"cleared": engine.store.clear(None if domain == "all" else domain)}

    @route("/ipc/clients", "GET")
    async def list_clients(_: Request, __: dict[str, Any]) -> dict[str, Any]:
        return {"clients": clients.status()}

    @route("/ipc/clients", "POST")
    async def set_client(_: Request, body: dict[str, Any]) -> dict[str, Any]:
        # In a thread, because Claude Code is changed by running its CLI.
        await asyncio.to_thread(clients.install if body["enabled"] else clients.remove, str(body["id"]))
        return {"clients": clients.status()}

    app: Starlette = mcp.streamable_http_app(streamable_http_path="/mcp")
    return LocalOnly(app, token, port)


class _Server(uvicorn.Server):
    """uvicorn re-raises SIGTERM once it stops, which would skip closing steering windows."""

    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        loop = asyncio.get_running_loop()
        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(signum, self.handle_exit, signum, None)
        yield


def _bind(port: int) -> socket.socket:
    for candidate in (port, 0):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", candidate))
            return sock
        except OSError:
            sock.close()
    raise ClutchError("No local port is available.", "PORT_UNAVAILABLE")


async def serve(port: int = DEFAULT_PORT, parent_pid: int | None = None) -> None:
    sock = _bind(port)
    port = sock.getsockname()[1]
    token = load_token()
    hub = Hub()
    engine = Engine(LocalBus(hub))
    config = uvicorn.Config(build_app(engine, hub, token, port), log_config=None, access_log=False, timeout_graceful_shutdown=3)
    server = _Server(config)

    async def watch_parent() -> None:
        while parent_pid:
            await asyncio.sleep(1)
            try:
                os.kill(parent_pid, 0)
            except OSError:
                server.should_exit = True
                return

    watcher = asyncio.create_task(watch_parent())
    write_private(ipc_file(), json.dumps({"port": port, "token": token, "pid": os.getpid()}))
    log.info("Listening on 127.0.0.1:%s", port)
    try:
        await server.serve(sockets=[sock])
    finally:
        watcher.cancel()
        await engine.close()
        try:
            if json.loads(ipc_file().read_text("utf-8")).get("pid") == os.getpid():
                ipc_file().unlink()
        except (OSError, ValueError):
            pass
