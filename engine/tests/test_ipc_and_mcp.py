from __future__ import annotations

import asyncio
import json
import os
import stat
import subprocess
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client import Client
from mcp.client.stdio import stdio_client

from clutch_engine import http_app
from clutch_engine.engine import Engine
from clutch_engine.hub import Hub, LocalBus, RemoteBus
from clutch_engine.paths import ipc_file, logs_dir
from clutch_engine.server import build_server
from tests.conftest import SESSION_VALUE

TOOLS = {"open_page", "act_on_page", "fetch_markdown", "extract_elements", "batch_fetch", "request_human_steering", "manage_sessions"}


@pytest.fixture
async def server():
    """The real `serve` process, as the app starts it."""
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "clutch_engine", "serve", "--port", "0", "--parent-pid", str(os.getpid()),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    for _ in range(200):
        if ipc_file().exists():
            break
        await asyncio.sleep(0.05)
    yield json.loads(ipc_file().read_text())
    process.terminate()
    await asyncio.wait_for(process.wait(), 10)
    assert not ipc_file().exists()


async def http(server, method: str, path: str, body=None, **headers: str) -> tuple[int, dict]:
    def call():
        import urllib.error
        import urllib.request

        merged = {"Authorization": f"Bearer {server['token']}", "Content-Type": "application/json", **headers}
        request = urllib.request.Request(
            f"http://127.0.0.1:{server['port']}{path}", method=method, headers=merged,
            data=json.dumps(body).encode() if body is not None else None,
        )  # fmt: skip
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, {}

    return await asyncio.to_thread(call)


async def test_ipc_steering_round_trip(server) -> None:
    assert stat.S_IMODE(ipc_file().stat().st_mode) == 0o600
    bus = RemoteBus()
    await bus.start("abc123", "example.com", "Sign in\nplease‮")
    status = (await http(server, "GET", "/ipc/status"))[1]
    assert status["state"] == "Manual Steering"
    assert (status["steers"][0]["domain"], status["steers"][0]["instruction"]) == ("example.com", "Sign in please")
    assert await bus.poll("abc123") == "pending"
    assert (await http(server, "POST", "/ipc/steer-complete", {"id": "abc123", "action": "handback"}))[0] == 200
    assert (await http(server, "POST", "/ipc/steer-complete", {"id": "abc123", "action": "cancel"}))[0] == 404
    assert await bus.poll("abc123") == "handback"
    await bus.end("abc123")
    await bus.activity(1)
    assert (await http(server, "GET", "/ipc/status"))[1]["state"] == "Fetching"
    await bus.activity(0)
    assert (await http(server, "GET", "/ipc/status"))[1]["state"] == "Cruising"


async def test_ipc_approval_round_trip(server) -> None:
    bus = RemoteBus()
    await bus.start("a1", "example.com", "", kind="approve", steps=["Click “Save”", "Type “x\ny”"])
    [request] = (await http(server, "GET", "/ipc/status"))[1]["steers"]
    assert (request["kind"], request["steps"]) == ("approve", ["Click “Save”", "Type “x y”"])
    # An approval cannot be answered as if it were a steering window, and the other way round.
    assert (await http(server, "POST", "/ipc/steer-complete", {"id": "a1", "action": "handback"}))[0] == 404
    assert (await http(server, "POST", "/ipc/steer-complete", {"id": "a1", "action": "allow_site"}))[0] == 200
    assert await bus.poll("a1") == "allow_site"
    await bus.start("s1", "example.com", "hi")
    assert (await http(server, "POST", "/ipc/steer-complete", {"id": "s1", "action": "allow"}))[0] == 404


async def test_steering_reregisters_after_an_app_restart(server) -> None:
    bus = RemoteBus()
    bus._info["abc"] = {"id": "abc", "domain": "example.com", "instruction": "hi"}  # announced to a hub that no longer exists
    assert await bus.poll("abc") == "pending"
    assert (await http(server, "GET", "/ipc/status"))[1]["steers"][0]["id"] == "abc"


@pytest.mark.parametrize("path", ["/ipc/status", "/mcp", "/ipc/sessions"])
@pytest.mark.parametrize(
    "headers, code",
    [({"Authorization": "Bearer nope"}, 401), ({"Host": "evil.com"}, 421), ({"Origin": "https://evil.com"}, 403)],
)
async def test_local_server_rejects_strangers(server, path, headers, code) -> None:
    assert (await http(server, "GET", path, **headers))[0] == code


async def test_malformed_ipc(server) -> None:
    for path, body in (("/ipc/steer-start", {}), ("/ipc/steer-complete", {"id": "x", "action": "pending"}), ("/ipc/activity", [1])):
        assert (await http(server, "POST", path, body))[0] == 400


async def test_streamable_http(server) -> None:
    import httpx2
    from mcp.client.streamable_http import streamable_http_client

    client = httpx2.AsyncClient(headers={"Authorization": f"Bearer {server['token']}"})
    async with client, streamable_http_client(f"http://127.0.0.1:{server['port']}/mcp", http_client=client) as streams:
        async with ClientSession(streams[0], streams[1]) as session:
            await session.initialize()
            assert {tool.name for tool in (await session.list_tools()).tools} == TOOLS


async def test_stdio_server_blocks_ssrf_and_keeps_stdout_clean() -> None:
    parameters = StdioServerParameters(command=sys.executable, args=["-m", "clutch_engine"], env=dict(os.environ))
    async with stdio_client(parameters) as streams, ClientSession(*streams) as session:
        info = await session.initialize()
        assert info.server_info.name == "clutch"
        assert {tool.name for tool in (await session.list_tools()).tools} == TOOLS
        for url in ("http://169.254.169.254/", "file:///etc/passwd", "http://localhost:1"):
            result = await session.call_tool("fetch_markdown", {"url": url})
            assert result.is_error and "BLOCKED_URL" in result.content[0].text
        result = await session.call_tool("manage_sessions", {})
        assert json.loads(result.content[0].text) == {"sessions": []}
    assert (logs_dir() / "clutch-mcp-stdio.log").exists()


async def test_tool_contracts() -> None:
    async with Client(build_server(Engine(LocalBus(Hub())))) as client:
        listed = (await client.list_tools()).tools
    assert {t.name for t in listed if t.annotations.read_only_hint} == {"fetch_markdown", "extract_elements", "batch_fetch", "open_page"}
    assert {t.name for t in listed if t.annotations.destructive_hint} == {"manage_sessions", "act_on_page"}
    tools = {tool.name: tool.input_schema for tool in listed}
    defaults = {name: {k: v["default"] for k, v in t["properties"].items() if "default" in v} for name, t in tools.items()}
    regional = {name for name in defaults if {"country", "language"} <= defaults[name].keys()}
    assert regional == {"open_page", "fetch_markdown", "extract_elements", "batch_fetch", "request_human_steering"}
    for name in regional:
        assert defaults[name].pop("country") is None and defaults[name].pop("language") is None
    assert defaults == {
        "open_page": {"find": None, "allow_auto_steer": True},
        "act_on_page": {"find": None},
        "fetch_markdown": {"css_selector": None, "force_browser": False, "allow_auto_steer": True},
        "extract_elements": {"selector_type": "css", "attributes": None},
        "batch_fetch": {"css_selector": None, "max_concurrency": 5},
        "request_human_steering": {"instruction_for_user": "Please sign in or complete 2FA, then click Hand Back."},
        "manage_sessions": {"action": "list", "domain": None},
    }


@pytest.mark.browser
async def test_tools_end_to_end_without_leaking_secrets(engine, site, human, caplog) -> None:
    human.visit = f"{site.url}/do-login"
    async with Client(build_server(engine)) as client:

        async def call(tool: str, **arguments) -> str:
            return str((await client.call_tool(tool, arguments)).model_dump())

        required = await call("fetch_markdown", url=f"{site.url}/private", allow_auto_steer=False)
        steered = await call("fetch_markdown", url=f"{site.url}/private")
        outputs = [
            required, steered,
            await call("extract_elements", url=f"{site.url}/private", selector="p"),
            await call("batch_fetch", urls=[f"{site.url}/private", f"{site.url}/echo"]),
            await call("manage_sessions"),
        ]  # fmt: skip
        assert "STEERING_REQUIRED" in required and "Account data" in steered
        assert "DOMAIN_REQUIRED" in await call("manage_sessions", action="clear")
        assert "127.0.0.1" in await call("manage_sessions", action="clear", domain="127.0.0.1")
    assert engine.store.list() == []
    assert not any(SESSION_VALUE in text for text in (*outputs, caplog.text))


async def test_unexpected_errors_do_not_expose_details(monkeypatch) -> None:
    engine = Engine(LocalBus(Hub()))

    async def explode(*_, **__):
        raise RuntimeError("https://x.com/?token=topsecret")

    monkeypatch.setattr(engine, "markdown", explode)
    async with Client(build_server(engine)) as client:
        result = await client.call_tool("fetch_markdown", {"url": "https://x.com"})
    assert result.is_error and "topsecret" not in str(result) and "INTERNAL_ERROR" in str(result)


def test_token_is_stable() -> None:
    assert http_app.load_token() == http_app.load_token()


async def test_stdio_server_exits_on_sigterm() -> None:
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "clutch_engine", stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    while not (logs_dir() / "clutch-mcp-stdio.log").exists():
        await asyncio.sleep(0.05)
    await asyncio.sleep(1.5)
    process.terminate()
    await asyncio.wait_for(process.wait(), 10)
