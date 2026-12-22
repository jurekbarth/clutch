"""Add Clutch to MCP client configs, and remove it, without touching anything else in them."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import MutableMapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import ClutchError

SERVER_NAME = "clutch"


@dataclass(frozen=True)
class Client:
    id: str
    name: str
    path: Path
    marker: Path  # its existence means the client is probably installed
    servers_key: str = "mcpServers"


def known_clients(home: Path | None = None) -> list[Client]:
    home = home or Path.home()
    claude = home / "Library/Application Support/Claude"
    return [
        Client("claude", "Claude Desktop", claude / "claude_desktop_config.json", claude),
        Client("claude-code", "Claude Code", home / ".claude.json", home / ".claude"),
        Client("codex", "Codex", home / ".codex/config.toml", home / ".codex", "mcp_servers"),
        Client("cursor", "Cursor", home / ".cursor/mcp.json", home / ".cursor"),
        Client("antigravity", "Antigravity", home / ".gemini/config/mcp_config.json", home / ".gemini"),
    ]


def _find(client_id: str, home: Path | None) -> Client:
    for client in known_clients(home):
        if client.id == client_id:
            return client
    raise ClutchError(f"Unknown client {client_id!r}.", "UNKNOWN_CLIENT")


def launch_command() -> str:
    """The absolute path clients should run. GUI apps do not inherit a shell PATH."""
    command = os.environ.get("CLUTCH_LAUNCHER")
    if not command:
        sibling = Path(sys.executable).parent / "clutch-mcp"
        command = str(sibling) if sibling.exists() else shutil.which("clutch-mcp")
    if not command:
        raise ClutchError("Could not find the clutch-mcp command.", "NOT_INSTALLED")
    if command.startswith("/Volumes/") or "/AppTranslocation/" in command:
        raise ClutchError("Move Clutch to your Applications folder first, then open it from there.", "MOVE_TO_APPLICATIONS")
    return command


def server_entry(client_id: str, command: str) -> dict[str, Any]:
    entry: dict[str, Any] = {"command": command, "args": []}
    if client_id.startswith("antigravity"):
        # Steering can take minutes. Antigravity documents `timeoutSeconds` (default 180).
        # `timeout` in milliseconds is kept for builds and forks that read that key.
        entry.update({"timeoutSeconds": 300, "timeout": 300_000})
    elif client_id == "codex":
        # Codex gives a tool 60 s by default, and a server 10 s to start.
        entry.update({"startup_timeout_sec": 30, "tool_timeout_sec": 300})
    elif client_id == "claude-code":
        entry = {"type": "stdio", **entry}  # its default limits are long enough
    return entry


def _read(path: Path, key: str = "mcpServers") -> MutableMapping[str, Any]:
    """Parse a JSON or TOML config. TOML keeps its comments and layout when written back."""
    import tomlkit

    is_toml = path.suffix == ".toml"
    try:
        text = path.read_text("utf-8")
    except FileNotFoundError:
        text = ""
    except (OSError, UnicodeDecodeError):
        raise ClutchError(f"Could not read {path}.", "CONFIG_UNREADABLE") from None
    if not text.strip():
        return tomlkit.document() if is_toml else {}
    try:
        config: Any = tomlkit.parse(text) if is_toml else json.loads(text)
    except ValueError:  # tomlkit's errors are ValueErrors too
        config = None
    if not isinstance(config, MutableMapping) or not isinstance(config.get(key, {}), MutableMapping):
        raise ClutchError(f"{path} is not a valid MCP config, so Clutch left it unchanged.", "CONFIG_INVALID")
    return config


def _write(path: Path, config: MutableMapping[str, Any]) -> None:
    import tomlkit

    text = tomlkit.dumps(config) if path.suffix == ".toml" else json.dumps(config, indent=2, ensure_ascii=False) + "\n"
    path = path.resolve()  # keep dotfile symlinks intact
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = 0o600
    if path.exists():
        mode = path.stat().st_mode & 0o777
        shutil.copy2(path, path.with_name(path.name + ".clutch-backup"))
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def install_at(path: Path, entry: dict[str, Any], key: str = "mcpServers") -> None:
    import tomlkit

    config = _read(path, key)
    if key not in config:
        config[key] = tomlkit.table(is_super_table=True) if path.suffix == ".toml" else {}
    servers = config[key]
    current = servers.get(SERVER_NAME)
    if isinstance(current, MutableMapping) and "command" in current:
        # Keep what the user added, such as tool approvals or environment variables.
        if all(current.get(name) == value for name, value in entry.items()):
            return
        current.update(entry)
    else:
        servers[SERVER_NAME] = entry
    _write(path, config)


def remove_at(path: Path, key: str = "mcpServers") -> None:
    config = _read(path, key)
    if SERVER_NAME in config.get(key, {}):
        del config[key][SERVER_NAME]
        _write(path, config)


def _claude_cli(home: Path) -> Path | None:
    """Claude Code's command. The app has no shell PATH, so look where its installers put it."""
    folders = [home / ".local/bin", home / ".claude/local", Path("/opt/homebrew/bin"), Path("/usr/local/bin"),
               home / ".bun/bin", home / ".npm-global/bin", home / ".volta/bin"]  # fmt: skip
    return next((f / "claude" for f in folders if os.access(f / "claude", os.X_OK)), None)


def _run_claude(cli: Path, home: Path, *args: str) -> None:
    env = {**os.environ, "HOME": str(home), "PATH": f"{cli.parent}:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"}
    try:
        result = subprocess.run([str(cli), "mcp", *args], env=env, cwd=home, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
        succeeded = result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        succeeded = False
    if not succeeded:
        raise ClutchError("Claude Code did not accept the change. Update Claude Code and try again.", "CLIENT_REFUSED")


def install(client_id: str, home: Path | None = None) -> None:
    client = _find(client_id, home)
    entry = server_entry(client.id, launch_command())
    home = home or Path.home()
    # Running sessions rewrite ~/.claude.json all the time, so let Claude Code edit it when possible.
    if client.id == "claude-code" and (cli := _claude_cli(home)):
        current = _read(client.path).get("mcpServers", {}).get(SERVER_NAME)
        if isinstance(current, dict):
            if "command" in current:
                entry = {**current, **entry}
            if current == entry:
                return
            _run_claude(cli, home, "remove", "--scope", "user", SERVER_NAME)
        _run_claude(cli, home, "add-json", "--scope", "user", SERVER_NAME, json.dumps(entry))
        return
    install_at(client.path, entry, client.servers_key)


def remove(client_id: str, home: Path | None = None) -> None:
    client = _find(client_id, home)
    home = home or Path.home()
    if client.id == "claude-code" and (cli := _claude_cli(home)):
        if SERVER_NAME in _read(client.path).get("mcpServers", {}):
            _run_claude(cli, home, "remove", "--scope", "user", SERVER_NAME)
        return
    remove_at(client.path, client.servers_key)


def install_workspace(workspace: Path) -> Path:
    """Wire the Antigravity config that belongs to one workspace."""
    path = workspace / ".agents/mcp_config.json"
    install_at(path, server_entry("antigravity", launch_command()))
    return path


def status(home: Path | None = None) -> list[dict[str, Any]]:
    try:
        expected = launch_command()
    except ClutchError:
        expected = None
    result = []
    for client in known_clients(home):
        item: dict[str, Any] = {"id": client.id, "name": client.name, "detected": client.marker.is_dir(), "enabled": False}
        try:
            entry = _read(client.path, client.servers_key).get(client.servers_key, {}).get(SERVER_NAME)
            item["enabled"] = entry is not None
            command = entry.get("command") if isinstance(entry, MutableMapping) else None
            # True after the app was moved: the client would start a missing or older copy.
            item["stale"] = bool(command and expected and command != expected)
        except ClutchError as error:
            item["error"] = str(error)
        result.append(item)
    return result
