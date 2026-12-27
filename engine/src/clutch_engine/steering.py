"""Tier 3: hand a visible browser to the user, then take it back."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Literal

from .browser import BrowserChoice, mark_hidden, new_session, read_state, settle
from .errors import ClutchError
from .hub import Bus
from .page import Page, Tier
from .region import Region
from .security import UrlGuard, strip_control
from .store import SessionStore, State, domain_key, vault_id

log = logging.getLogger("clutch.steering")

Status = Literal["handback", "window_closed", "cancelled", "timed_out"]
Prepare = Callable[[Any], Awaitable[None]]  # sets the page up before the user takes over
DEFAULT_INSTRUCTION = "Please sign in or complete 2FA, then click Hand Back."


@dataclass
class Outcome:
    status: Status
    page: Page | None = None


class SteeringManager:
    """Runs steering sessions in the background, one window at a time.

    A session outlives the tool call that started it. If the MCP client gives up waiting, the
    user can still finish, and the next call picks up the saved session.
    """

    def __init__(
        self,
        store: SessionStore,
        guard: UrlGuard,
        bus: Bus,
        choice: BrowserChoice | None = None,
        *,
        headless: bool = False,
        max_seconds: float = 900,
        poll_seconds: float = 0.5,
        on_window: Callable[[Any], Any] | None = None,
    ):
        self.store, self.guard, self.bus = store, guard, bus
        self._choice = choice
        self._headless = headless  # tests only
        self._on_window = on_window  # tests only: plays the part of the user
        self.max_seconds, self.poll_seconds = max_seconds, poll_seconds
        self._active: dict[str, asyncio.Task[Outcome]] = {}
        self._window = asyncio.Lock()

    async def steer(
        self, url: str, instruction: str, wait_seconds: float, *, return_to_url: bool, region: Region | None = None,
        vault_domain: str | None = None, prepare: Prepare | None = None,
    ) -> Outcome | None:
        """Returns None if the user is still busy when `wait_seconds` runs out."""
        key = vault_id(vault_domain or url, region.profile if region else "")
        task = self._active.get(key)
        if task is None:
            task = asyncio.create_task(self._run(url, strip_control(instruction)[:600], return_to_url, region, vault_domain, prepare))
            self._active[key] = task
            task.add_done_callback(lambda done: self._finished(key, done))
        done, _ = await asyncio.wait({task}, timeout=max(1.0, wait_seconds))
        return task.result() if done else None

    def _finished(self, key: str, task: asyncio.Task[Outcome]) -> None:
        self._active.pop(key, None)
        if not task.cancelled() and task.exception():
            log.warning("Steering failed: %s", type(task.exception()).__name__)

    async def close(self) -> None:
        tasks = list(self._active.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(
        self, url: str, instruction: str, return_to_url: bool, region: Region | None,
        vault_domain: str | None, prepare: Prepare | None,
    ) -> Outcome:
        domain, profile = vault_domain or domain_key(url), region.profile if region else ""
        async with self._window:
            steer_id = uuid.uuid4().hex
            choice = self._choice or BrowserChoice.detect()
            saved = self.store.load(domain, profile)
            state = saved.state if saved else {"cookies": region.initial_cookies(url), "origins": []} if region else None
            log.info("Steering started for %s", domain)
            await self.bus.start(steer_id, domain_key(url), instruction)
            try:
                # No guard proxy here. The user is driving, and company sign-in pages often live
                # on private addresses. The final page is checked before anything is returned.
                browser = new_session(choice, headless=self._headless, region=region, timeout=30_000)
                async with browser:
                    outcome = await self._drive(browser.context, url, domain, profile, steer_id, state, return_to_url, prepare)
            except ClutchError:
                raise
            except Exception as error:
                log.warning("Steering window failed: %s", type(error).__name__)
                raise ClutchError(f"The steering window failed ({type(error).__name__}).", "STEERING_FAILED") from None
            finally:
                await self.bus.end(steer_id)
            log.info("Steering finished for %s: %s", domain, outcome.status)
            return outcome

    async def _drive(
        self, context: Any, url: str, domain: str, profile: str, steer_id: str, state: State | None, return_to_url: bool, prepare: Prepare | None
    ) -> Outcome:
        context_closed = asyncio.Event()
        context.on("close", lambda *_: context_closed.set())
        if state:
            await context.set_storage_state(state)
        page = context.pages[0] if context.pages else await context.new_page()
        with suppress(Exception):
            await page.goto(url, wait_until="domcontentloaded")
        with suppress(Exception):
            await page.bring_to_front()
        user_agent = None
        with suppress(Exception):
            user_agent = await page.evaluate("navigator.userAgent")
        if prepare:
            with suppress(Exception):
                await prepare(page)
        if self._on_window:
            await self._on_window(page)

        snapshot: State | None = None
        deadline, next_snapshot = time.monotonic() + self.max_seconds, 0.0
        while True:
            if context_closed.is_set() or not context.pages:
                status: Status = "window_closed"
                break
            answer = await self.bus.poll(steer_id)
            if answer == "cancel":
                return Outcome("cancelled")
            if answer == "handback":
                status = "handback"
                break
            if time.monotonic() > deadline:
                return Outcome("timed_out")
            if time.monotonic() > next_snapshot:
                snapshot = await _light_snapshot(context) or snapshot
                next_snapshot = time.monotonic() + 2
            await asyncio.sleep(self.poll_seconds)

        result: Page | None = None
        if status == "handback":
            page = _current_page(context, domain)
            if page is not None:
                if return_to_url and _strip_fragment(page.url) != _strip_fragment(url):
                    with suppress(Exception):
                        await page.goto(url, wait_until="domcontentloaded")
                await settle(page)
                await mark_hidden(page)
                with suppress(Exception):
                    result = Page(page.url, 200, await page.content(), Tier.STEERED)

        final_state = snapshot
        if not context_closed.is_set():
            with suppress(Exception):
                final_state = await read_state(context)
        if final_state:
            user_agent = None if self._headless else user_agent
            self.store.save(domain, final_state, profile=profile, source="steering", user_agent=user_agent)
        if result is not None:
            await self.guard.check(result.url)
        return Outcome(status, result)


def _strip_fragment(url: str) -> str:
    return url.split("#", 1)[0].rstrip("/")


def _current_page(context: Any, domain: str) -> Any | None:
    """The newest tab on the target site, else the newest web page. Sign-in often opens extra tabs."""
    pages = [p for p in context.pages if p.url.startswith("http")]
    on_site = [p for p in pages if domain_key(p.url) == domain]
    return (on_site or pages or [None])[-1]


async def _light_snapshot(context: Any) -> State | None:
    """Cookies plus localStorage of the open tabs, in case the browser is quit without warning.

    A full storage_state() opens helper tabs, which would flicker in front of the user.
    """
    try:
        cookies = await asyncio.wait_for(context.cookies(), 3)
        origins: dict[str, Any] = {}
        for page in context.pages:
            if page.url.startswith("http"):
                with suppress(Exception):
                    origin, items = await asyncio.wait_for(
                        page.evaluate("[location.origin, Object.entries(localStorage).map(([name, value]) => ({name, value}))]"), 3
                    )
                    if items:
                        origins[origin] = {"origin": origin, "localStorage": items}
        return {"cookies": cookies, "origins": list(origins.values())}
    except Exception:
        return None
