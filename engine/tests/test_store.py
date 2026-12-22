from __future__ import annotations

import json
import stat
import time

import pytest

from clutch_engine.errors import ClutchError
from clutch_engine.store import SessionStore, domain_key

STATE = {"cookies": [{"name": "sid", "value": "secret-value-123456", "domain": ".example.com", "path": "/", "expires": -1}], "origins": []}


@pytest.mark.parametrize(
    "value, key",
    [
        ("https://app.example.co.uk/x", "example.co.uk"), ("Example.com", "example.com"), ("https://foo.github.io", "foo.github.io"),
        ("http://127.0.0.1:80", "127.0.0.1"), ("https://münchen.de", "xn--mnchen-3ya.de"),
    ],
)  # fmt: skip
def test_domain_key(value: str, key: str) -> None:
    assert domain_key(value) == key


@pytest.mark.parametrize("value", ["", "..", "../..", "/", ".", "https://"])
def test_domain_key_rejects_paths(value: str) -> None:
    with pytest.raises(ClutchError):
        domain_key(value)


def test_traversal_stays_in_the_vault(tmp_path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    store = SessionStore(tmp_path / "vault")
    for attempt in ("../outside", "x/../../outside", "%2e%2e/outside"):
        try:
            store.clear(attempt)
        except ClutchError:
            pass
    assert outside.is_dir()


def test_save_is_private_and_list_has_no_secrets() -> None:
    store = SessionStore()
    assert store.save("example.com", STATE, source="steering", user_agent="UA")
    path = store.root / "example.com" / "state.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert "secret-value" not in json.dumps(store.list())
    assert store.list()[0]["signed_in_by_user"] is True
    assert store.load("www.example.com").user_agent == "UA"


def test_a_stale_writer_cannot_replace_a_newer_session() -> None:
    store = SessionStore()
    store.save("example.com", STATE, source="browser")
    before = store.version("example.com")
    time.sleep(0.01)
    store.save("example.com", STATE, source="steering")
    assert not store.save("example.com", {"cookies": [{"value": "old"}]}, source="browser", expected_version=before)
    assert store.load("example.com").state["cookies"][0]["value"] == "secret-value-123456"


def test_expired_cookies_are_dropped_and_corrupt_files_ignored() -> None:
    store = SessionStore()
    store.save("example.com", {"cookies": [{**STATE["cookies"][0], "expires": 5}], "origins": []}, source="browser")
    assert store.load("example.com").state["cookies"] == []
    (store.root / "example.com" / "state.json").write_text("{oops")
    assert store.load("example.com") is None


def test_clear() -> None:
    store = SessionStore()
    for name in ("a.com", "b.com", "c.com"):
        store.save(name, STATE, source="browser")
    assert store.clear("https://www.a.com/login") == ["a.com"]
    assert store.clear("a.com") == []
    assert store.clear() == ["b.com", "c.com"]
