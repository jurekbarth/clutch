"""Tier 3 with a real browser. The user is played by `Human`, so nothing here can hang."""

from __future__ import annotations

import asyncio
import json
import time

import pytest

from clutch_engine import browser as browser_module
from clutch_engine import steering as steering_module
from clutch_engine.browser import BrowserChoice
from clutch_engine.errors import BlockedURLError, BrowserMissingError, ClutchError
from tests.conftest import SESSION_VALUE

pytestmark = pytest.mark.browser


async def test_handoff_unlocks_the_requested_page(engine, site, human) -> None:
    human.visit = f"{site.url}/do-login"
    text = await engine.markdown(f"{site.url}/private", allow_auto_steer=True)
    # The user ended on the welcome page. The caller still gets the page it asked for.
    assert "tier: steered" in text and "Account data" in text and SESSION_VALUE not in text

    state = json.loads((engine.store.root / "127.0.0.1" / "state.json").read_text())
    assert state["cookies"][0]["value"] == SESSION_VALUE
    assert human.hub.status() == {"state": "Cruising", "steers": []}

    # The next request needs neither a person nor a browser.
    assert "tier: http" in await engine.markdown(f"{site.url}/other-private", allow_auto_steer=True)
    assert human.windows == 1


async def test_headless_browser_is_closed_before_the_window_opens(engine, site, human, monkeypatch) -> None:
    events: list[str] = []
    original = browser_module.HeadlessBrowser.fetch

    async def fetch(self, *args):
        events.append("headless open")
        try:
            return await original(self, *args)
        finally:
            events.append("headless closed")

    make = steering_module.new_session
    monkeypatch.setattr(browser_module.HeadlessBrowser, "fetch", fetch)
    monkeypatch.setattr(steering_module, "new_session", lambda *a, **k: (events.append("window"), make(*a, **k))[1])
    human.visit = f"{site.url}/do-login"
    await engine.markdown(f"{site.url}/private", allow_auto_steer=True)
    assert events == ["headless open", "headless closed", "window"]


async def test_request_steering_returns_the_page_the_user_left_open(engine, site, human) -> None:
    human.visit = f"{site.url}/article"
    result = await engine.steer(f"{site.url}/login", "Pick an article")
    assert result.page.url.endswith("/article")


async def test_closing_the_window_counts_as_done(engine, site, human) -> None:
    human.visit, human.close_window = f"{site.url}/do-login", True
    text = await engine.markdown(f"{site.url}/private", allow_auto_steer=True)
    assert "Account data" in text


async def test_cancel(engine, site, human) -> None:
    human.action = "cancel"
    with pytest.raises(ClutchError, match="STEERING_CANCELLED"):
        await engine.markdown(f"{site.url}/private", allow_auto_steer=True)
    assert engine.store.list() == []


async def test_handing_back_too_early_is_reported_once(engine, site, human) -> None:
    with pytest.raises(ClutchError, match="STEERING_INCOMPLETE"):
        await engine.markdown(f"{site.url}/private", allow_auto_steer=True)
    assert human.windows == 1


async def test_abandoned_window_times_out(engine, site, human) -> None:
    human.action, engine.steering.max_seconds = None, 0.3
    with pytest.raises(ClutchError, match="STEERING_TIMED_OUT"):
        await engine.steer(f"{site.url}/login", "x")
    assert human.hub.steers == {}


async def test_the_window_survives_an_impatient_client(engine, site, human) -> None:
    human.action, human.visit = None, f"{site.url}/do-login"
    with pytest.raises(ClutchError, match="STEERING_PENDING"):
        await engine.steer(f"{site.url}/private", "x", started=time.monotonic() - 1000)
    while not human.windows:
        await asyncio.sleep(0.05)
    [steer] = human.hub.status()["steers"]
    human.hub.complete(steer["id"], "handback")
    result = await engine.steer(f"{site.url}/private", "x")  # joins the open window
    assert human.windows == 1 and result.page.tier.value == "steered"
    assert engine.store.load(site.url) is not None


async def test_a_steered_page_on_a_private_address_is_not_returned(engine, site, human) -> None:
    human.visit = f"{site.url.replace('127.0.0.1', 'localhost')}/internal"
    with pytest.raises(BlockedURLError):
        await engine.steer(f"{site.url}/login", "x")


async def test_missing_chrome_is_explained(engine, site, monkeypatch) -> None:
    engine.steering._choice = None
    monkeypatch.setattr(browser_module, "CHROME_PATHS", ())
    monkeypatch.setattr(browser_module, "_managed_chromium_installed", lambda: False)
    with pytest.raises(BrowserMissingError, match="google.com/chrome"):
        await engine.steer(f"{site.url}/login", "x")


def test_real_chrome_is_preferred(tmp_path, monkeypatch) -> None:
    chrome = tmp_path / "Google Chrome"
    chrome.touch(0o755)
    monkeypatch.setattr(browser_module, "CHROME_PATHS", (tmp_path / "missing", chrome))
    assert BrowserChoice.detect() == BrowserChoice(True, str(chrome))


@pytest.mark.parametrize("headless", [True, False])
def test_browser_options(headless) -> None:
    session = browser_module.new_session(BrowserChoice(True, "/bin/echo"), headless=headless)
    assert session._browser_options["headless"] is headless
    assert session._browser_options["executable_path"] == "/bin/echo"
    assert session._context_options["ignore_https_errors"] is False
    assert session._context_options["permissions"] == []
