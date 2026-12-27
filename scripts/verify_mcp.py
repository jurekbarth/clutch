"""Check that an MCP command from a client config answers and enforces its guardrails.

    engine/.venv/bin/python scripts/verify_mcp.py .agents/mcp_config.json
    engine/.venv/bin/python scripts/verify_mcp.py dist/Clutch.app/Contents/MacOS/clutch-mcp [--fetch URL]
"""

import argparse
import asyncio
import json
import os

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

TOOLS = {"open_page", "act_on_page", "fetch_markdown", "extract_elements", "batch_fetch", "request_human_steering", "manage_sessions"}


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("target", help="an mcp_config.json or an executable")
    parser.add_argument("--fetch", metavar="URL", help="also load this page over HTTP and in the browser")
    options = parser.parse_args()

    command, args = options.target, []
    if command.endswith(".json"):
        with open(command) as handle:
            entry = json.load(handle)["mcpServers"]["clutch"]
        command, args = entry["command"], entry["args"]

    async with stdio_client(StdioServerParameters(command=command, args=args, env=dict(os.environ))) as streams:
        async with ClientSession(*streams) as session:
            info = await session.initialize()
            tools = {tool.name for tool in (await session.list_tools()).tools}
            assert tools == TOOLS, f"unexpected tools: {tools}"
            blocked = await session.call_tool("fetch_markdown", {"url": "http://169.254.169.254/"})
            assert blocked.is_error and "BLOCKED_URL" in blocked.content[0].text
            print(f"ok: {info.server_info.name} {info.server_info.version}, {len(tools)} tools, SSRF guard active")
            if options.fetch:
                for force_browser in (False, True):
                    arguments = {"url": options.fetch, "force_browser": force_browser, "allow_auto_steer": False}
                    result = await session.call_tool("fetch_markdown", arguments)
                    text = result.content[0].text
                    assert not result.is_error, text
                    print("ok:", next(line for line in text.splitlines() if line.startswith("tier:")), f"({len(text)} characters)")


asyncio.run(main())
