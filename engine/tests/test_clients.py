from __future__ import annotations

import json
import stat
import tomllib

import pytest

from clutch_engine import clients
from clutch_engine.errors import ClutchError


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CLUTCH_LAUNCHER", "/Applications/Clutch.app/Contents/MacOS/clutch-mcp")
    monkeypatch.setattr(clients, "_claude_cli", lambda _: None)  # never run the real one
    return tmp_path


def path_of(client_id, home):
    return next(c.path for c in clients.known_clients(home) if c.id == client_id)


@pytest.mark.parametrize("client_id", ["claude", "claude-code", "cursor", "antigravity"])
def test_install_and_remove_preserve_everything_else(client_id, home) -> None:
    path = path_of(client_id, home)
    path.parent.mkdir(parents=True, exist_ok=True)
    original = {"theme": "dünkel", "mcpServers": {"other": {"command": "x", "env": {"KEY": "v"}}}, "nested": {"a": [1]}}
    path.write_text(json.dumps(original, ensure_ascii=False))
    path.chmod(0o640)

    clients.install(client_id, home)
    clients.install(client_id, home)
    config = json.loads(path.read_text())
    assert config["mcpServers"].pop("clutch")["command"].endswith("/clutch-mcp")
    assert config == original and list(config) == list(original)
    assert "dünkel" in path.read_text() and stat.S_IMODE(path.stat().st_mode) == 0o640
    assert json.loads(path.with_name(path.name + ".clutch-backup").read_text()) == original

    clients.remove(client_id, home)
    assert json.loads(path.read_text()) == original


def test_creates_a_missing_config(home) -> None:
    clients.install("antigravity", home)
    entry = json.loads(path_of("antigravity", home).read_text())["mcpServers"]["clutch"]
    assert entry["timeout"] == 300000 and entry["timeoutSeconds"] == 300


@pytest.mark.parametrize("content", ["{broken", "[]", '{"mcpServers": []}', '{"a": 1, // comment\n}'])
def test_invalid_configs_are_left_alone(content, home) -> None:
    path = path_of("cursor", home)
    path.parent.mkdir()
    path.write_text(content)
    for action in (clients.install, clients.remove):
        with pytest.raises(ClutchError, match="CONFIG_INVALID"):
            action("cursor", home)
    assert path.read_text() == content
    assert "error" in next(c for c in clients.status(home) if c["id"] == "cursor")


def test_removing_from_nothing_creates_nothing(home) -> None:
    clients.remove("cursor", home)
    assert not path_of("cursor", home).exists()


def test_symlinked_configs_stay_symlinks(home) -> None:
    real = home / "dotfiles.json"
    real.write_text('{"mcpServers": {}}')
    link = path_of("cursor", home)
    link.parent.mkdir()
    link.symlink_to(real)
    clients.install("cursor", home)
    assert link.is_symlink() and "clutch" in real.read_text()


@pytest.mark.parametrize("location", ["/Volumes/Clutch/Clutch.app/x", "/private/var/AppTranslocation/1/d/Clutch.app/x"])
def test_refuses_to_wire_a_path_that_will_disappear(location, home, monkeypatch) -> None:
    monkeypatch.setenv("CLUTCH_LAUNCHER", location)
    with pytest.raises(ClutchError, match="MOVE_TO_APPLICATIONS"):
        clients.install("cursor", home)


def test_status(home) -> None:
    (home / ".cursor").mkdir()
    assert [(c["id"], c["detected"], c["enabled"]) for c in clients.status(home)] == [
        ("claude", False, False), ("claude-code", False, False), ("codex", False, False), ("cursor", True, False), ("antigravity", False, False),
    ]  # fmt: skip


def test_status_flags_an_entry_from_a_moved_app(home, monkeypatch) -> None:
    clients.install("cursor", home)
    stale = lambda: next(c for c in clients.status(home) if c["id"] == "cursor")["stale"]  # noqa: E731
    assert not stale()
    monkeypatch.setenv("CLUTCH_LAUNCHER", "/Users/me/Applications/Clutch.app/Contents/MacOS/clutch-mcp")
    assert stale()


CODEX = """# my settings
model = "x"

[mcp_servers.other]
command = "a"  # keep

[mcp_servers.other.env]
KEY = "v"

[projects."/x"]
trust_level = "trusted"
"""


def test_codex_keeps_comments_and_layout(home) -> None:
    path = path_of("codex", home)
    path.parent.mkdir()
    path.write_text(CODEX)
    clients.install("codex", home)
    entry = tomllib.loads(path.read_text())["mcp_servers"]["clutch"]
    assert entry["command"].endswith("/clutch-mcp") and entry["tool_timeout_sec"] == 300
    without = [line for line in CODEX.splitlines() if line]
    assert [line for line in path.read_text().splitlines() if line in without] == without
    clients.remove("codex", home)
    assert path.read_text().split() == CODEX.split()


def test_codex_config_from_scratch(home) -> None:
    clients.install("codex", home)
    assert "[mcp_servers.clutch]" in path_of("codex", home).read_text()


def test_codex_invalid_toml_is_left_alone(home) -> None:
    path = path_of("codex", home)
    path.parent.mkdir()
    path.write_text("model = \n[")
    with pytest.raises(ClutchError, match="CONFIG_INVALID"):
        clients.install("codex", home)
    assert path.read_text() == "model = \n["


def test_repair_keeps_settings_the_user_added(home) -> None:
    path = path_of("codex", home)
    path.parent.mkdir()
    path.write_text('[mcp_servers.clutch]\ncommand = "/old"\n\n[mcp_servers.clutch.tools.fetch_markdown]\napproval_mode = "approve"\n')
    clients.install("codex", home)
    entry = tomllib.loads(path.read_text())["mcp_servers"]["clutch"]
    assert entry["command"] != "/old" and entry["tools"]["fetch_markdown"]["approval_mode"] == "approve"


def test_claude_code_is_changed_through_its_cli(home, monkeypatch) -> None:
    cli = home / "claude"
    cli.write_text(f'#!/bin/sh\necho "$HOME $*" >> "{home}/calls"\n')
    cli.chmod(0o755)
    monkeypatch.setattr(clients, "_claude_cli", lambda _: cli)
    clients.remove("claude-code", home)  # nothing there, nothing to run
    clients.install("claude-code", home)
    [call] = (home / "calls").read_text().splitlines()
    assert call.startswith(f"{home} mcp add-json --scope user clutch {{") and not path_of("claude-code", home).exists()

    path_of("claude-code", home).write_text('{"mcpServers": {"clutch": {"command": "/old", "env": {"A": "b"}}}}')
    clients.install("claude-code", home)
    remove, add = (home / "calls").read_text().splitlines()[1:]
    assert remove.endswith("mcp remove --scope user clutch") and '"A": "b"' in add and "/old" not in add

    cli.write_text("#!/bin/sh\nexit 1\n")
    with pytest.raises(ClutchError, match="CLIENT_REFUSED"):
        clients.remove("claude-code", home)
