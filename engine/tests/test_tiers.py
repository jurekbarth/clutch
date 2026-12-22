from __future__ import annotations

import json

import pytest

from clutch_engine.engine import SteeringRequired
from clutch_engine.errors import BlockedURLError, ClutchError
from tests.conftest import SESSION_VALUE


def save_session(engine, site, user_agent: str | None = None) -> None:
    cookie = {"name": "sid", "value": SESSION_VALUE, "domain": "127.0.0.1", "path": "/", "expires": -1,
              "httpOnly": True, "secure": False, "sameSite": "Lax"}  # fmt: skip
    engine.store.save(site.url, {"cookies": [cookie], "origins": []}, source="steering", user_agent=user_agent)


# --- Tier 1 ---


async def test_tier1_returns_markdown(engine, site, no_browser) -> None:
    text = await engine.markdown(f"{site.url}/article")
    assert "tier: http" in text and "# Hello" in text and "untrusted" in text


async def test_tier1_uses_the_saved_session_and_its_user_agent(engine, site, no_browser) -> None:
    save_session(engine, site, "Mozilla/5.0 Steered")
    text = await engine.markdown(f"{site.url}/private")
    assert "Account data" in text and "tier: http" in text
    assert site.hits[-1] == ("/private", "Mozilla/5.0 Steered")


async def test_tier1_keeps_rotated_cookies(engine, site, no_browser) -> None:
    save_session(engine, site)
    await engine.markdown(f"{site.url}/rotate")
    [cookie] = engine.store.load(site.url).state["cookies"]
    assert cookie["value"] == f"{SESSION_VALUE}-rotated" and cookie["httpOnly"] is True


async def test_tier1_does_not_save_anonymous_sessions(engine, site, no_browser) -> None:
    await engine.markdown(f"{site.url}/rotate")
    assert engine.store.list() == []


@pytest.mark.parametrize("path", ["/to-metadata", "/to-blocked-local"])
async def test_tier1_blocks_redirects_to_private_addresses(engine, site, path, no_browser) -> None:
    with pytest.raises(BlockedURLError):
        await engine.markdown(site.url + path)
    assert not any("/internal" in hit for hit, _ in site.hits)


async def test_files_are_refused(engine, site, no_browser) -> None:
    with pytest.raises(ClutchError, match="UNSUPPORTED_CONTENT"):
        await engine.markdown(f"{site.url}/file")


# --- Tier 2 ---


@pytest.mark.browser
async def test_js_shell_escalates_to_the_browser(engine, site) -> None:
    text = await engine.markdown(f"{site.url}/spa")
    assert "tier: browser" in text and "# Rendered" in text


@pytest.mark.browser
async def test_extract_retries_in_the_browser_when_nothing_matches(engine, site) -> None:
    found = await engine.elements(f"{site.url}/spa", "b.item", "css", ["data-id"])
    assert found["elements"] == [{"text": "Seven", "attributes": {"data-id": "7"}}]


@pytest.mark.browser
async def test_browser_strips_text_hidden_by_stylesheets(engine, site) -> None:
    text = await engine.markdown(f"{site.url}/hidden", force_browser=True)
    assert "# Visible" in text and "ORDER" not in text


@pytest.mark.browser
async def test_tier2_persists_and_reuses_state(engine, site) -> None:
    await engine.markdown(f"{site.url}/do-login", force_browser=True)
    state = json.loads((engine.store.root / "127.0.0.1" / "state.json").read_text())
    assert state["cookies"][0]["value"] == SESSION_VALUE
    text = await engine.markdown(f"{site.url}/private", force_browser=True)
    assert "tier: browser" in text and "Account data" in text


@pytest.mark.browser
@pytest.mark.parametrize("path", ["/to-metadata", "/to-blocked-local"])
async def test_tier2_blocks_redirects_to_private_addresses(engine, site, path) -> None:
    with pytest.raises(BlockedURLError):
        await engine.markdown(site.url + path, force_browser=True)
    assert engine.proxy.blocked_count > 0
    assert not any("/internal" in hit for hit, _ in site.hits)


@pytest.mark.browser
@pytest.mark.parametrize("path, reason", [("/private", "sign-in"), ("/challenge", "verification"), ("/status?403", "refused")])
async def test_steering_required_without_auto_steer(engine, site, human, path, reason) -> None:
    with pytest.raises(SteeringRequired, match=reason):
        await engine.markdown(site.url + path, allow_auto_steer=False)
    assert human.windows == 0


@pytest.mark.browser
async def test_rate_limits_do_not_bother_the_user(engine, site, human) -> None:
    with pytest.raises(ClutchError, match="RATE_LIMITED"):
        await engine.markdown(f"{site.url}/status?429", allow_auto_steer=True)
    assert human.windows == 0


@pytest.mark.browser
async def test_batch_isolates_failures_and_never_steers(engine, site, human) -> None:
    results = await engine.batch([f"{site.url}/article", "http://10.0.0.1/", f"{site.url}/private"], None, 5)
    assert [r["ok"] for r in results] == [True, False, False]
    assert "BLOCKED_URL" in results[1]["error"] and "STEERING_REQUIRED" in results[2]["error"]
    assert human.windows == 0


# --- Secrets ---


async def test_pages_that_echo_cookies_are_redacted(engine, site, no_browser) -> None:
    save_session(engine, site)
    for path in ("/private", "/echo"):
        text = await engine.markdown(site.url + path)
        assert SESSION_VALUE not in text and "[REDACTED]" in text
    assert SESSION_VALUE not in str(await engine.elements(f"{site.url}/private", "p", "css", None))


async def test_cookies_set_during_the_request_are_redacted(engine, site, no_browser) -> None:
    assert "fresh-cookie-value-998877" not in await engine.markdown(f"{site.url}/set-and-echo")
