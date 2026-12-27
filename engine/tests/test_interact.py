"""Working on a live page, against a local dashboard that records every change."""

from __future__ import annotations

import re
import time

import pytest

from clutch_engine import interact
from clutch_engine.engine import SteeringRequired
from clutch_engine.errors import BlockedURLError, ClutchError
from clutch_engine.interact import Step
from tests.conftest import SESSION_VALUE

pytestmark = pytest.mark.browser


class Driver:
    """Uses the tools the way a model does: reads refs from the outline."""

    def __init__(self, engine) -> None:
        self.pages, self.text, self.id = engine.pages, "", ""

    async def open(self, url: str, **options) -> str:
        options = {"allow_auto_steer": True, "find": None, "started": time.monotonic(), "progress": None, **options}
        self.text = await self.pages.open(url, None, **options)
        self.id = re.search(r"page_id: (\w+)", self.text)[1]
        return self.text

    def ref(self, role: str, name: str) -> str:
        return re.search(rf'{role} "{re.escape(name)}".*?\[ref=(\w+)\]', self.text)[1]

    async def act(self, *steps: tuple, find=None) -> str:
        made = []
        for action, target, *value in steps:
            ref = self.ref(*target) if isinstance(target, tuple) else target
            made.append(Step(action=action, ref=ref, value=value[0] if value else None))
        self.text = await self.pages.act(self.id, made, find=find, started=time.monotonic(), progress=None)
        return self.text


@pytest.fixture
async def app(engine, site):
    driver = Driver(engine)
    await driver.open(f"{site.url}/dashboard?open")
    return driver


async def test_outline_hides_secrets_and_flags_injection(app) -> None:
    assert 'heading "My App"' in app.text and "untrusted" in app.text
    assert "hunter2" not in app.text and "4111" not in app.text and app.text.count("[REDACTED]") >= 2
    assert "press Submit" not in app.text and "warning: Text that looked like instructions" in app.text


async def test_looking_around_asks_nobody(app, site, human) -> None:
    text = await app.act(("click", ("button", "Accept all")), ("click", ("button", "Show more")), ("click", ("tab", "Pricing")))
    assert "The extra text" in text and "We use cookies" not in text
    assert human.asked == [] and site.changes == [] and any(path == "/log?tab" for path, _ in site.hits)


async def test_changes_are_approved_together_with_their_exact_content(app, site, human) -> None:
    text = await app.act(
        ("fill", ("textbox", "Promotional text"), "New & better"),
        ("select", ("combobox", "Price tier"), "Tier 1"),
        ("check", ("checkbox", "Phased")),
        ("click", ("button", "Save")),
    )
    assert human.asked == [
        ["Type “New & better” into “Promotional text”", "Choose “Tier 1” in “Price tier”", "Turn on “Phased”", "Click “Save”"]
    ]
    assert site.changes == ["save:New & better:Tier 1:true"] and "step 4: Done: Click “Save”" in text


async def test_refusal_changes_nothing(app, site, human) -> None:
    human.approval = "cancel"
    with pytest.raises(ClutchError, match="APPROVAL_DENIED"):
        await app.act(("click", ("button", "Save")))
    assert site.changes == []


async def test_silence_is_a_no(app, site, human, engine) -> None:
    human.approval, engine.pages.approval_seconds = None, 0.3
    with pytest.raises(ClutchError, match="APPROVAL_TIMED_OUT"):
        await app.act(("click", ("button", "Save")))
    assert site.changes == [] and human.hub.steers == {}


async def test_allowing_a_site_covers_changes_but_never_serious_steps(app, site, human) -> None:
    human.approval = "allow_site"
    await app.act(("click", ("button", "Save")))
    await app.act(("click", ("button", "Save")))
    assert len(human.asked) == 1 and len(site.changes) == 2
    await app.act(("click", ("button", "Submit for Review")))
    assert human.windows == 1 and "submitted" not in site.changes


async def test_serious_steps_are_done_by_the_user(app, site, human) -> None:
    async def press(page) -> None:
        assert await page.input_value("#promo") == "Draft"  # what was typed came along
        await page.get_by_role("button", name="Submit for Review").click()
        await page.wait_for_timeout(300)

    human.act = press
    text = await app.act(
        ("fill", ("textbox", "Promotional text"), "Draft"),
        ("click", ("button", "Submit for Review")),
        ("click", ("button", "Save")),
    )
    assert site.changes == ["submitted"]
    assert "Click “Submit for Review”? Check the page and do it yourself" in human.instructions[0]
    assert "The user took over" in text and "remaining steps were not run" in text
    await app.act(("click", ("button", "Show more")))  # the page goes on


async def test_declining_a_serious_step(app, site, human) -> None:
    human.action = "cancel"
    text = await app.act(("click", ("button", "Submit for Review")))
    assert "STEERING_CANCELLED" in text and site.changes == [] and 'heading "My App"' in text


async def test_ok_in_a_delete_dialog_is_serious(app, site, human) -> None:
    await app.act(("click", ("button", "App options")))
    await app.act(("click", ("button", "OK")))
    assert human.windows == 1 and site.changes == []


async def test_passwords_are_never_typed(app, human) -> None:
    text = await app.act(("fill", ("textbox", "Password"), "s3cret-from-ai"))
    assert human.windows == 1 and "fill in “Password” yourself" in human.instructions[0]
    assert "s3cret-from-ai" not in text + str(human.instructions)


async def test_browser_popups_are_cancelled(app, site) -> None:
    text = await app.act(("click", ("button", "Rename")))
    assert "Rename everywhere?" in text and "answered Cancel" in text and site.changes == []


async def test_a_button_that_changes_after_approval_is_not_pressed(app, site, engine) -> None:
    page = engine.pages.pages[app.id].page
    approve = engine.pages._approve

    async def swap(*args) -> None:
        await approve(*args)
        await page.evaluate("shifty.textContent = 'Update everything'")

    engine.pages._approve = swap
    assert "PAGE_CHANGED" in await app.act(("click", ("button", "Update notes"))) and site.changes == []


async def test_frames_tabs_search_and_find(app, site) -> None:
    await app.act(("click", ("button", "Frame save")))
    assert site.changes == ["1"]
    assert "/article" in await app.act(("click", ("link", "Help")))  # follows the new tab
    text = await app.act(("scroll", None, "down"), find="ordinary paragraph")
    assert "ordinary paragraph" in text


async def test_private_addresses_stay_blocked(app, site, engine) -> None:
    text = await app.act(("goto", None, "http://169.254.169.254/"))
    assert "BLOCKED_URL" in text
    assert "OTHER_SITE" in await app.act(("goto", None, "https://93.184.216.34/"))
    with pytest.raises(BlockedURLError):
        await Driver(engine).open(f"{site.url}/to-metadata")


async def test_bad_steps_are_explained(app) -> None:
    for step, code in ((("click", "e9999"), "STALE_REF"), (("click", None), "INVALID_STEP"), (("press", None, "Meta+Q"), "INVALID_STEP")):
        assert code in await app.act(step)
    with pytest.raises(ClutchError, match="PAGE_CLOSED"):
        await app.pages.act("nope", [Step(action="back")], find=None, started=0, progress=None)
    with pytest.raises(ValueError):
        Step(action="click", ref="css=button")


async def test_login_opens_the_window_and_the_session_is_kept(engine, site, human) -> None:
    driver = Driver(engine)
    with pytest.raises(SteeringRequired):
        await driver.open(f"{site.url}/dashboard", allow_auto_steer=False)
    human.visit = f"{site.url}/do-login"
    assert 'heading "My App"' in await driver.open(f"{site.url}/dashboard")
    assert SESSION_VALUE not in driver.text and human.windows == 1
    await Driver(engine).open(f"{site.url}/dashboard")
    assert human.windows == 1


async def test_pages_are_limited_and_expire(engine, site, monkeypatch) -> None:
    drivers = [Driver(engine) for _ in range(4)]
    for driver in drivers:
        await driver.open(f"{site.url}/article")
    assert len(engine.pages.pages) == interact.MAX_PAGES and drivers[0].id not in engine.pages.pages
