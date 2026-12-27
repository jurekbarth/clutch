"""The meeting point between engine processes and the menu bar app.

Each MCP client starts its own `clutch-mcp` over stdio, while the app runs one `clutch-mcp serve`.
That server hosts the hub. Engines announce steering requests to it, the app shows them, and the
engines poll for the answer.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from .paths import ipc_file

log = logging.getLogger("clutch.hub")

SteerState = Literal["pending", "handback", "cancel", "allow", "allow_site"]
Kind = Literal["steer", "approve"]
_ANSWERS: dict[str, set[str]] = {"steer": {"handback", "cancel"}, "approve": {"allow", "allow_site", "cancel"}}
_STEER_TTL = 30  # an engine that stopped polling is gone
_ACTIVITY_TTL = 180


@dataclass
class Steer:
    """Something the user has to answer: a browser window to finish, or changes to approve."""

    id: str
    domain: str
    instruction: str
    kind: Kind = "steer"
    steps: list[str] = field(default_factory=list)
    state: SteerState = "pending"
    started_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)


class Hub:
    def __init__(self) -> None:
        self.steers: dict[str, Steer] = {}
        self.activity: dict[int, tuple[int, float]] = {}

    def _prune(self) -> None:
        now = time.time()
        self.steers = {k: s for k, s in self.steers.items() if now - s.last_seen < _STEER_TTL}
        self.activity = {k: v for k, v in self.activity.items() if v[0] > 0 and now - v[1] < _ACTIVITY_TTL}

    def start(self, steer_id: str, domain: str, instruction: str, kind: Kind = "steer", steps: list[str] | None = None) -> Steer:
        steer = self.steers.get(steer_id) or Steer(steer_id, domain, instruction, kind, steps or [])
        self.steers[steer_id] = steer
        steer.last_seen = time.time()
        return steer

    def poll(self, steer_id: str) -> SteerState | None:
        steer = self.steers.get(steer_id)
        if steer is None:
            return None
        steer.last_seen = time.time()
        return steer.state

    def complete(self, steer_id: str, action: SteerState) -> bool:
        steer = self.steers.get(steer_id)
        if steer is None or steer.state != "pending" or action not in _ANSWERS[steer.kind]:
            return False
        steer.state = action
        return True

    def end(self, steer_id: str) -> None:
        self.steers.pop(steer_id, None)

    def set_activity(self, pid: int, count: int) -> None:
        self.activity[pid] = (count, time.time())

    def status(self) -> dict[str, Any]:
        self._prune()
        pending = sorted((s for s in self.steers.values() if s.state == "pending"), key=lambda s: s.started_at)
        state = "Manual Steering" if self.steers else "Fetching" if self.activity else "Cruising"
        return {"state": state, "steers": [asdict(s) for s in pending]}


class Bus(Protocol):
    """How the steering code talks to the hub, in-process or over localhost."""

    async def start(self, steer_id: str, domain: str, instruction: str, kind: Kind = "steer", steps: list[str] | None = None) -> None: ...
    async def poll(self, steer_id: str) -> SteerState | None: ...
    async def end(self, steer_id: str) -> None: ...
    async def activity(self, count: int) -> None: ...


class LocalBus:
    def __init__(self, hub: Hub):
        self.hub = hub

    async def start(self, steer_id: str, domain: str, instruction: str, kind: Kind = "steer", steps: list[str] | None = None) -> None:
        self.hub.start(steer_id, domain, instruction, kind, steps)

    async def poll(self, steer_id: str) -> SteerState | None:
        return self.hub.poll(steer_id)

    async def end(self, steer_id: str) -> None:
        self.hub.end(steer_id)

    async def activity(self, count: int) -> None:
        self.hub.set_activity(os.getpid(), count)


class RemoteBus:
    """Talks to the app's hub. Every failure is tolerated: without the app, closing the browser
    window still completes a steering session."""

    _opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def __init__(self) -> None:
        self._launched = False
        self._info: dict[str, dict[str, Any]] = {}

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any] | None:
        try:
            endpoint = json.loads(ipc_file().read_text("utf-8"))
            request = urllib.request.Request(
                f"http://127.0.0.1:{int(endpoint['port'])}{path}",
                method=method,
                data=json.dumps(body).encode() if body is not None else None,
                headers={"Authorization": f"Bearer {endpoint['token']}", "Content-Type": "application/json"},
            )
            with self._opener.open(request, timeout=2) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            return {"missing": True} if error.code == 404 else None
        except (OSError, ValueError, KeyError):
            return None

    async def start(self, steer_id: str, domain: str, instruction: str, kind: Kind = "steer", steps: list[str] | None = None) -> None:
        body = {"id": steer_id, "domain": domain, "instruction": instruction, "kind": kind, "steps": steps or []}
        self._info[steer_id] = body
        if await asyncio.to_thread(self._call, "POST", "/ipc/steer-start", body) is None and not self._launched:
            self._launched = True
            await asyncio.to_thread(launch_app)

    async def poll(self, steer_id: str) -> SteerState | None:
        result = await asyncio.to_thread(self._call, "GET", f"/ipc/steer/{steer_id}")
        if result is None:
            return None
        if result.get("missing"):  # the app started or restarted after us
            await asyncio.to_thread(self._call, "POST", "/ipc/steer-start", self._info.get(steer_id))
            return "pending"
        return result.get("state")

    async def end(self, steer_id: str) -> None:
        self._info.pop(steer_id, None)
        await asyncio.to_thread(self._call, "POST", "/ipc/steer-end", {"id": steer_id})

    async def activity(self, count: int) -> None:
        await asyncio.to_thread(self._call, "POST", "/ipc/activity", {"pid": os.getpid(), "count": count})


def launch_app() -> None:
    """Open Clutch.app in the background when this engine was started from inside it."""
    launcher = os.environ.get("CLUTCH_LAUNCHER", "")
    bundle = next((p for p in Path(launcher).parents if p.suffix == ".app"), None) if launcher else None
    if bundle:
        subprocess.run(["/usr/bin/open", "-g", str(bundle)], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
