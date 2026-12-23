from __future__ import annotations

from dataclasses import replace

import pytest

from clutch_engine import region as region_module
from clutch_engine.engine import SteeringRequired
from clutch_engine.errors import ClutchError
from clutch_engine.region import COUNTRIES, Region
from clutch_engine.store import SessionStore, vault_id

STATE = {"cookies": [{"name": "a", "value": "b", "domain": "example.com", "path": "/", "expires": -1}], "origins": []}
JP = Region.parse("JP", None)


def test_parse() -> None:
    assert Region.parse(None, None) is None and Region.parse("", "") is None
    assert Region.parse("uk", None).code == "GB"
    assert Region.parse("GB", None).accept_language == "en-GB,en;q=0.9"
    assert Region.parse("CH", "fr-CH").accept_language == "fr-CH,fr;q=0.9,en;q=0.8"
    assert Region.parse(None, "fr").session_options() == {"locale": "fr"}
    for bad in (("XX", None), ("GB", "en; q=1"), (None, "x\r\ny")):
        with pytest.raises(ClutchError):
            Region.parse(*bad)


def test_every_country_is_usable() -> None:
    from zoneinfo import ZoneInfo

    for code, country in COUNTRIES.items():
        ZoneInfo(country.timezone)
        assert country.language.endswith(f"-{code}")


def test_profiles_are_distinct_and_safe_folder_names() -> None:
    views = [("GB", None), ("GB", "fr"), (None, "fr"), ("FR", None)]
    ids = [vault_id("https://www.example.com/x", Region.parse(*view).profile) for view in views]
    assert ids == ["example.com@gb", "example.com@gb_fr", "example.com@_fr", "example.com@fr"]
    assert all(vault_id(i) == i for i in ids)
    with pytest.raises(ClutchError):
        vault_id("../x@../../y")


def test_regional_sessions_are_separate() -> None:
    store = SessionStore()
    store.save("example.com", STATE, source="steering")
    store.save("example.com", STATE, profile="gb", source="browser")
    store.save("example.com", STATE, profile="us", source="browser")
    assert [(s["id"], s["domain"], s["view"]) for s in store.list()] == [
        ("example.com", "example.com", None), ("example.com@gb", "example.com", "GB"), ("example.com@us", "example.com", "US"),
    ]  # fmt: skip
    assert store.clear("example.com@gb") == ["example.com@gb"]
    assert store.clear("www.example.com") == ["example.com", "example.com@us"]


async def test_tier1_sends_the_language(engine, site, no_browser) -> None:
    text = await engine.markdown(f"{site.url}/language", region=JP)
    assert "ja-JP,ja;q=0.9,en;q=0.8" in text and "view: Japan, ja-JP" in text
    assert "ja-JP" not in await engine.markdown(f"{site.url}/language")


@pytest.mark.browser
async def test_browser_reports_the_country(engine, site) -> None:
    found = await engine.elements(f"{site.url}/place", "h1", "css", [], JP)
    assert found["elements"][0]["text"] == "ja-JP -540 Asia/Tokyo 35.7"
    assert "location denied" in await engine.markdown(f"{site.url}/place", force_browser=True)


@pytest.fixture
def shop(monkeypatch, site):
    """Pretend that the local shop is Japan's Amazon, with a single postcode box."""
    country = replace(COUNTRIES["JP"], amazon="127.0.0.1", postcode="100-0001")
    monkeypatch.setitem(region_module.COUNTRIES, "JP", country)
    cookies = Region.initial_cookies
    host_only = lambda self, url: [{**c, "domain": "127.0.0.1", "secure": False} for c in cookies(self, url)]  # noqa: E731
    monkeypatch.setattr(Region, "initial_cookies", host_only)
    return f"{site.url}/shop"


@pytest.mark.browser
async def test_shop_is_localized_once_and_the_normal_view_is_untouched(engine, shop) -> None:
    japan = Region.parse("JP", None)
    first = await engine.markdown(shop, region=japan)
    assert "tier: browser" in first and "Tokyo 100-0001" in first and "JPY 10" in first and "warning:" not in first
    second = await engine.markdown(shop, region=japan)
    assert "tier: http" in second and "Tokyo 100-0001" in second
    normal = await engine.markdown(shop)
    assert "Germany" in normal and "EUR 10" in normal


@pytest.mark.browser
async def test_a_shop_that_cannot_be_localized_says_so(engine, shop, monkeypatch) -> None:
    async def fail(*_) -> bool:
        return False

    monkeypatch.setattr(Region, "localize", fail)
    assert "warning: Amazon still shows another delivery address" in await engine.markdown(shop, region=Region.parse("JP", None))


@pytest.mark.browser
async def test_steering_stays_in_the_regional_view(engine, site, human) -> None:
    with pytest.raises(SteeringRequired, match='country="JP"'):
        await engine.markdown(f"{site.url}/private", region=JP)
    human.visit = f"{site.url}/do-login"
    text = await engine.markdown(f"{site.url}/private", region=JP, allow_auto_steer=True)
    assert "Account data" in text
    assert [s["id"] for s in engine.store.list()] == ["127.0.0.1@jp"]
