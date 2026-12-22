from __future__ import annotations

import io
import logging
import socket

import pytest

from clutch_engine.errors import BlockedURLError
from clutch_engine.security import REDACTED, RedactingFormatter, Redactor, UrlGuard, is_public_ip, redact_url


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/", "http://LOCALHOST./", "http://api.localhost", "http://printer.local",
        "http://127.0.0.1", "http://127.8.8.8:8080/x", "http://127.1", "http://0x7f000001", "http://2130706433",
        "http://0177.0.0.1", "http://0.0.0.0", "http://169.254.169.254/latest/meta-data", "http://10.1.2.3",
        "http://192.168.1.1", "http://172.16.0.1", "http://172.31.255.255", "http://100.64.0.1", "http://[::1]/",
        "http://[::ffff:127.0.0.1]/", "http://[::ffff:a00:1]/", "http://[fe80::1]/", "http://[fd00::1]/",
        "http://[64:ff9b::7f00:1]/", "http://[2002:7f00:1::]/", "http://224.0.0.1", "http://255.255.255.255",
        "file:///etc/passwd", "ftp://example.com", "gopher://example.com", "javascript:alert(1)", "data:text/html,x",
        "http://user:pass@example.com", "http://example.com\\@127.0.0.1/", "http://exa mple.com", "http://", "", "example.com",
        "http://example.com:99999/",
    ],
)  # fmt: skip
async def test_guard_blocks(url: str) -> None:
    with pytest.raises(BlockedURLError):
        await UrlGuard().check(url)


@pytest.mark.parametrize("url", ["https://example.com/a?b=c", "http://93.184.216.34/", "https://[2606:2800:220:1::1]/"])
def test_guard_allows_public(url: str) -> None:
    assert UrlGuard().parse(url)[0] == url


@pytest.mark.parametrize("answers", [["10.0.0.5"], ["93.184.216.34", "127.0.0.1"], ["::1"]])
async def test_guard_blocks_names_that_resolve_to_private_addresses(answers, monkeypatch) -> None:
    import asyncio

    async def fake(self, host, port, **_):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in answers]

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", fake)
    with pytest.raises(BlockedURLError):
        await UrlGuard().check("https://innocent.example.com/")


def test_the_test_exception_does_not_leak_to_other_hosts() -> None:
    guard = UrlGuard(allow_hosts=frozenset({"127.0.0.1"}))
    guard.parse("http://127.0.0.1:9/")
    for url in ("http://localhost/", "http://127.0.0.2/", "http://[::1]/"):
        with pytest.raises(BlockedURLError):
            guard.parse(url)


def test_public_ip() -> None:
    assert is_public_ip("1.1.1.1") and not is_public_ip("fe80::1%en0")


def test_redact_url() -> None:
    assert "abc" not in redact_url("https://x.com/cb?code=abc&page=2")
    assert "page=2" in redact_url("https://x.com/cb?code=abc&page=2")
    assert "abc" not in redact_url("https://x.com/#access_token=abc")
    assert redact_url("https://x.com/a?zipcode=1&monkey=2") == "https://x.com/a?zipcode=1&monkey=2"


def test_redactor_catches_encoded_and_escaped_values() -> None:
    state = {"cookies": [{"value": "abc_def/123456=="}, {"value": "en"}], "origins": [{"localStorage": [{"name": "t", "value": "x" * 30}]}]}
    redact = Redactor.from_states(state)
    for leak in ("abc_def/123456==", "abc_def%2F123456%3D%3D", r"abc\_def/123456==", "x" * 30):
        assert redact(f"a {leak} b") == f"a {REDACTED} b"
    assert redact({"k": ["open an account"]}) == {"k": ["open an account"]}


def test_logs_are_redacted_including_tracebacks() -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(RedactingFormatter("%(message)s"))
    logger = logging.Logger("test")
    logger.addHandler(handler)
    logger.info("Cookie: sid=topsecret")
    logger.info("GET https://x.com/cb?code=topsecret")
    logger.info("password=topsecret otp: topsecret Authorization: Bearer topsecret")
    try:
        raise RuntimeError("at https://x.com/?token=topsecret")
    except RuntimeError:
        logger.exception("failed")
    assert "topsecret" not in stream.getvalue()
    assert "x.com/cb" in stream.getvalue()
