"""SSRF guard and secret redaction."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
from dataclasses import dataclass, field
from typing import Any, Iterable
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

from .errors import BlockedURLError, FetchError

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa", ".localdomain")


def _embedded_ipv4(ip: IPAddress) -> ipaddress.IPv4Address | None:
    """The IPv4 address an IPv6 transition address would really reach."""
    if ip.version == 4:
        return None
    if ip.ipv4_mapped:
        return ip.ipv4_mapped
    if ip.sixtofour:
        return ip.sixtofour
    if ip.teredo:
        return ip.teredo[1]
    if ip in _NAT64:
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    if int(ip) >> 32 == 0:  # deprecated IPv4-compatible ::a.b.c.d
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return None


def is_public_ip(value: str | IPAddress) -> bool:
    ip = ipaddress.ip_address(value.split("%", 1)[0]) if isinstance(value, str) else value
    embedded = _embedded_ipv4(ip)
    if embedded is not None:
        return is_public_ip(embedded)
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_unspecified or ip.is_loopback)


@dataclass(frozen=True)
class Target:
    """A URL that passed the guard, with the exact addresses that were checked."""

    url: str
    host: str
    port: int
    addresses: tuple[str, ...]


@dataclass(frozen=True)
class UrlGuard:
    """Rejects URLs that would reach this Mac or its local network.

    `allow_hosts` exists for the test suite's local server. It is deliberately not
    reachable from the environment, a config file or a tool argument.
    """

    allow_hosts: frozenset[str] = field(default_factory=frozenset)

    def parse(self, url: str) -> tuple[str, str, int]:
        """Check everything that needs no DNS. Returns (normalized url, host, port)."""
        url = (url or "").strip()
        if any(ord(char) < 32 or char in "\\ " for char in url):
            raise BlockedURLError("The URL contains characters that are not allowed.")
        try:
            parts = urlsplit(url)
            host = (parts.hostname or "").rstrip(".").lower()
            port = parts.port
        except ValueError:
            raise BlockedURLError("The URL is malformed.") from None
        if parts.scheme.lower() not in ("http", "https"):
            raise BlockedURLError("Only http:// and https:// URLs can be fetched.")
        if not host:
            raise BlockedURLError("The URL has no host.")
        if parts.username is not None or parts.password is not None:
            raise BlockedURLError("URLs with embedded credentials are not allowed.")
        if port is None:
            port = 443 if parts.scheme.lower() == "https" else 80
        self.check_host(host)
        return url, host, port

    def check_host(self, host: str) -> None:
        if host in self.allow_hosts:
            return
        if host == "localhost" or host.endswith(_LOCAL_SUFFIXES):
            raise BlockedURLError("Local and private network addresses are blocked.")
        literal = _ip_literal(host)
        if literal is not None and not is_public_ip(literal):
            raise BlockedURLError("Local and private network addresses are blocked.")

    async def resolve(self, host: str, port: int) -> tuple[str, ...]:
        """Resolve a host and require every address to be public."""
        self.check_host(host)
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except (OSError, UnicodeError):
            raise FetchError(f"Could not resolve {host}.", "DNS_FAILED") from None
        addresses = tuple(dict.fromkeys(str(info[4][0]) for info in infos))
        if host not in self.allow_hosts and not all(is_public_ip(address) for address in addresses):
            raise BlockedURLError("The host resolves to a local or private network address.")
        return addresses

    async def check(self, url: str) -> Target:
        url, host, port = self.parse(url)
        return Target(url, host, port, await self.resolve(host, port))


def _ip_literal(host: str) -> IPAddress | None:
    """Parse an IP in any spelling the OS accepts: 127.1, 0x7f000001, 2130706433, 0177.0.0.1."""
    try:
        return ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        pass
    if re.fullmatch(r"(0x[0-9a-f]*|\d+)(\.(0x[0-9a-f]*|\d+)){0,3}", host):
        try:
            return ipaddress.IPv4Address(socket.inet_aton(host))
        except (OSError, ValueError):
            raise BlockedURLError("The URL has an invalid IP address.") from None
    return None


def strip_control(text: str) -> str:
    """Flatten text that will be shown in the app's own UI."""
    return " ".join("".join(char if char.isprintable() else " " for char in text).split())


# --- Redaction -------------------------------------------------------------------------------

REDACTED = "[REDACTED]"

_SECRET_PARAM = re.compile(
    r"(^|[_\-.])(code|token|ticket|session|sessionid|sid|state|nonce|otp|pin|key|apikey|secret|password|passwd|pwd"
    r"|auth|authorization|assertion|signature|sig|jwt|credential|samlresponse|samlrequest|relaystate)($|[_\-.])",
    re.IGNORECASE,
)
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_LOG_PATTERNS = (
    (re.compile(r"(https?://[^\s?#'\"<>]+)[?#][^\s'\"<>]*"), r"\1?" + REDACTED),
    (re.compile(r"(?i)\b(set-cookie|cookie|authorization)(['\"]?\s*[:=]\s*)[^\r\n]+"), r"\1\2" + REDACTED),
    (re.compile(r"(?i)\b(bearer)\s+[\w\-.~+/=]+"), r"\1 " + REDACTED),
    (
        re.compile(r"(?i)\b(password|passwd|passcode|otp|secret|access_token|refresh_token|id_token)(['\"]?\s*[:=]\s*)\S+"),
        r"\1\2" + REDACTED,
    ),
)


def is_secret_name(name: str) -> bool:
    return bool(_SECRET_PARAM.search(_CAMEL.sub("_", name)))


def redact_url(url: str) -> str:
    """Mask credential-like query parameters, and any fragment that carries them."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return REDACTED

    def clean(query: str) -> str:
        pairs = parse_qsl(query, keep_blank_values=True)
        if not any(is_secret_name(name) for name, _ in pairs):
            return query
        return urlencode([(k, REDACTED if is_secret_name(k) else v) for k, v in pairs], safe="[]")

    fragment = clean(parts.fragment) if "=" in parts.fragment else parts.fragment
    return urlunsplit((parts.scheme, parts.netloc.rpartition("@")[2], parts.path, clean(parts.query), fragment))


def redact_log(text: str) -> str:
    for pattern, replacement in _LOG_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class RedactingFormatter(logging.Formatter):
    """Applied to the final rendered line, so tracebacks and third-party arguments are covered too."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_log(super().format(record))


def _looks_secret(value: str) -> bool:
    if any(char.isspace() for char in value):
        return False
    has_mix = any(c.isdigit() for c in value) and any(c.isalpha() for c in value)
    return len(value) >= 20 or (len(value) >= 10 and has_mix)


class Redactor:
    """Removes known session values from text that is about to leave the process.

    A page can echo its own cookies (httpbin.org/cookies does), so dropping cookies from
    our own output is not enough.
    """

    def __init__(self, secrets: Iterable[str] = ()):
        variants: set[str] = set()
        for secret in secrets:
            for form in (secret, unquote(secret)):
                if _looks_secret(form):
                    variants.update((form, quote(form, safe="")))
        # Markdown escapes underscores and asterisks, which would otherwise hide a match.
        variants |= {re.sub(r"([_*])", r"\\\1", value) for value in variants}
        ordered = sorted(variants, key=len, reverse=True)
        self._pattern = re.compile("|".join(map(re.escape, ordered))) if ordered else None

    @classmethod
    def from_states(cls, *states: dict[str, Any] | None) -> Redactor:
        secrets: list[str] = []
        for state in states:
            if not state:
                continue
            secrets += [str(cookie.get("value", "")) for cookie in state.get("cookies", [])]
            for origin in state.get("origins", []):
                secrets += [str(item.get("value", "")) for item in origin.get("localStorage", [])]
        return cls(secrets)

    def __call__(self, value: Any) -> Any:
        if self._pattern is None:
            return value
        if isinstance(value, str):
            return self._pattern.sub(REDACTED, value)
        if isinstance(value, dict):
            return {key: self(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self(item) for item in value]
        return value
