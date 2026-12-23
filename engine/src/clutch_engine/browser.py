"""Tier 2 (headless) and the browser setup shared with Tier 3 (visible)."""

from __future__ import annotations

import json
import logging
import os
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .errors import BlockedURLError, BrowserMissingError, FetchError
from .extract import HIDDEN_ATTR, MARK_HIDDEN_JS
from .page import Page, Tier, Verdict, classify
from .proxy import GuardProxy
from .region import Region
from .store import Session, State

if TYPE_CHECKING:
    from scrapling.fetchers import AsyncStealthySession

log = logging.getLogger("clutch.browser")

CHROME_PATHS = (
    Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
)
INSTALL_HINT = "Clutch needs Google Chrome. Install it from https://www.google.com/chrome/ and try again."


@dataclass(frozen=True)
class BrowserChoice:
    """Google Chrome when installed, else the Chromium build that Patchright manages."""

    real_chrome: bool
    executable: str | None

    @classmethod
    def detect(cls) -> BrowserChoice:
        for path in CHROME_PATHS:
            if os.access(path, os.X_OK):
                return cls(True, str(path))
        if _managed_chromium_installed():
            return cls(False, None)
        raise BrowserMissingError(INSTALL_HINT)


def _managed_chromium_installed() -> bool:
    import patchright

    # Playwright looks inside the app bundle when frozen, where no browser is shipped.
    cache = os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path.home() / "Library/Caches/ms-playwright"))
    try:
        manifest = json.loads((Path(patchright.__file__).parent / "driver/package/browsers.json").read_text())
        revision = next(b["revision"] for b in manifest["browsers"] if b["name"] == "chromium")
    except (OSError, ValueError, KeyError, StopIteration):
        return False
    return (Path(cache) / f"chromium-{revision}" / "INSTALLATION_COMPLETE").exists()


def new_session(choice: BrowserChoice, *, headless: bool, user_agent: str | None = None, region: Region | None = None, **kwargs: Any) -> AsyncStealthySession:
    """A Scrapling stealth session on a fresh temporary profile.

    State travels through state.json and never through a shared profile folder, so a headless
    and a visible browser can never fight over Chromium's SingletonLock.
    """
    from scrapling.fetchers import AsyncStealthySession

    # Scrapling accepts invalid certificates and grants geolocation to every site. Neither is
    # acceptable while carrying someone's signed-in session.
    context: dict[str, Any] = {"ignore_https_errors": False, "permissions": []}
    if headless:
        context["accept_downloads"] = False
    else:
        # Let the window behave like a normal one instead of a fixed 1920x1080 canvas.
        unset = ("viewport", "screen", "device_scale_factor", "is_mobile", "has_touch", "color_scheme")
        context.update({"no_viewport": True, **dict.fromkeys(unset)})
    if region:
        context.update(region.context_options())
        kwargs.update(region.session_options())
    session = AsyncStealthySession(
        headless=headless,
        real_chrome=choice.real_chrome,
        useragent=user_agent,
        retries=1,
        additional_args=context,
        **kwargs,
    )
    if choice.executable:
        session._browser_options.pop("channel", None)
        session._browser_options["executable_path"] = choice.executable
    return session


async def read_state(context: Any) -> State:
    try:
        return await context.storage_state(indexed_db=True)
    except Exception:
        return await context.storage_state()


async def settle(page: Any, *, load_ms: int = 10_000, idle_ms: int = 3_000) -> None:
    """Wait for the page to finish rendering, without failing on pages that never go quiet."""
    for state, timeout in (("load", load_ms), ("networkidle", idle_ms)):
        with suppress(Exception):
            await page.wait_for_load_state(state, timeout=timeout)


async def mark_hidden(page: Any) -> None:
    with suppress(Exception):
        await page.evaluate(MARK_HIDDEN_JS, HIDDEN_ATTR)


class HeadlessBrowser:
    def __init__(self, proxy: GuardProxy, choice: BrowserChoice | None = None):
        self.proxy = proxy
        self._choice = choice

    @property
    def choice(self) -> BrowserChoice:
        return self._choice or BrowserChoice.detect()

    async def fetch(self, url: str, session: Session | None, region: Region | None = None) -> tuple[Page, State]:
        """Load a page and return it with the resulting storage state. The browser is fully
        closed before this returns."""

        async def after_navigation(page: Any) -> None:
            await settle(page)
            if region and region.is_unlocalized(Page(page.url, 200, await page.content(), Tier.BROWSER)):
                if await region.localize(page):
                    await page.goto(url, wait_until="domcontentloaded")
                    await settle(page)
            # Some checks clear by themselves within seconds. Clutch waits, but never solves a
            # captcha: that is the user's call to make.
            for _ in range(8):
                html = await page.content()
                if classify(Page(page.url, 200, html, Tier.BROWSER), url) is not Verdict.CHALLENGE:
                    break
                await page.wait_for_timeout(1000)
            await mark_hidden(page)

        blocked_before = self.proxy.blocked_count
        browser = new_session(
            self.choice,
            headless=True,
            user_agent=session.user_agent if session else None,
            region=region,
            proxy=await self.proxy.url(),
            block_ads=True,
            pierce_shadow=True,
            timeout=30_000,
            page_action=after_navigation,
        )
        try:
            async with browser:
                if session:
                    await browser.context.set_storage_state(session.state)
                response = await browser.fetch(url)
                state = await read_state(browser.context)
        except Exception as error:
            if self.proxy.blocked_count > blocked_before:
                raise BlockedURLError("The page led to a local or private network address.") from None
            log.warning("Headless fetch failed: %s", type(error).__name__)
            raise FetchError(f"The browser could not load the page ({type(error).__name__}).") from None

        # The proxy already refused the connection. This names the reason for the caller.
        await self.proxy.guard.check(str(response.url))
        headers = {str(k).lower(): str(v) for k, v in response.headers.items()}
        text = response.body.decode(response.encoding or "utf-8", "replace")
        return Page(str(response.url), response.status, text, Tier.BROWSER, headers.get("content-type", ""), headers), state
