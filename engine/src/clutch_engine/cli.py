"""`clutch-mcp`: an MCP server over stdio by default, with a few subcommands."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import sys
from pathlib import Path

from . import __version__


async def _stdio() -> None:
    from .engine import Engine
    from .hub import RemoteBus
    from .server import build_server

    engine = Engine(RemoteBus())
    stopping: list[asyncio.Task[None]] = []

    async def stop() -> None:
        # Clients stop a server with SIGTERM. Close any open window, then leave directly: the
        # SDK reads stdin on a thread that cannot be cancelled, so a normal exit would hang.
        try:
            await asyncio.wait_for(engine.close(), 5)
        finally:
            os._exit(0)

    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, lambda: stopping.append(asyncio.create_task(stop())))
    try:
        await build_server(engine).run_stdio_async()
    finally:
        await engine.close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="clutch-mcp", description="Clutch MCP server. Runs over stdio by default.")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("stdio", help="serve MCP over stdio (default)")
    serve = commands.add_parser("serve", help="serve MCP over HTTP and the menu bar app's IPC")
    serve.add_argument("--port", type=int, default=None)
    serve.add_argument("--parent-pid", type=int, default=None, help="exit when this process does")
    clients = commands.add_parser("clients", help="manage MCP client configs")
    clients.add_argument("action", choices=["list", "install", "remove", "wire-workspace"])
    clients.add_argument("target", nargs="?", help="client id, or a folder for wire-workspace")
    args = parser.parse_args()

    from . import logs
    from .errors import ClutchError

    logs.configure({"serve": "http", "clients": "cli"}.get(args.command, "stdio"))
    try:
        if args.command == "clients":
            _clients(args.action, args.target)
            return
        import scrapling.core.utils  # noqa: F401  creates the logger that quiet_scrapling() takes over

        logs.quiet_scrapling()
        if args.command == "serve":
            from .http_app import DEFAULT_PORT
            from .http_app import serve as run

            asyncio.run(run(args.port if args.port is not None else DEFAULT_PORT, args.parent_pid))
        else:
            asyncio.run(_stdio())
    except KeyboardInterrupt:
        pass
    except ClutchError as error:
        sys.exit(str(error))


def _clients(action: str, target: str | None) -> None:
    from . import clients

    if action == "list":
        print(json.dumps(clients.status(), indent=2))
    elif action == "wire-workspace":
        print(clients.install_workspace(Path(target or ".").resolve()))
    elif not target:
        sys.exit("Pass a client id: " + ", ".join(client.id for client in clients.known_clients()))
    else:
        (clients.install if action == "install" else clients.remove)(target)


if __name__ == "__main__":
    main()
