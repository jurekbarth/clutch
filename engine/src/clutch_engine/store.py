"""The session vault: `sessions/<domain>/state.json` plus non-secret metadata."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlsplit

from .errors import ClutchError
from .paths import ensure_private_dir, sessions_dir, write_private

State = dict[str, Any]


def domain_key(url_or_host: str) -> str:
    """The registrable domain (`app.example.co.uk` -> `example.co.uk`), safe as a folder name.

    The public suffix list keeps tenants on shared hosts apart (`foo.github.io`).
    """
    from tld import get_fld

    text = url_or_host.strip().lower()
    if "://" not in text:
        text = f"https://{text}"
    try:
        host = (urlsplit(text).hostname or "").rstrip(".")
        host = host.encode("idna").decode("ascii") if not host.isascii() else host
    except (ValueError, UnicodeError):
        raise ClutchError("That is not a valid domain.", "INVALID_DOMAIN") from None
    name = get_fld(f"https://{host}", fail_silently=True, search_private=True) if host else None
    name = re.sub(r"[^a-z0-9.\-]", "_", name or host)
    if not name.strip("._-"):
        raise ClutchError("That is not a valid domain.", "INVALID_DOMAIN")
    return name.lstrip(".")


_VAULT_ID = re.compile(r"[a-z0-9][a-z0-9.\-_]*@[a-z0-9_\-]+")


def vault_id(url_or_host: str, profile: str = "") -> str:
    """The folder of a session: `example.com`, or `example.com@gb` for a regional view."""
    text = url_or_host.strip().lower()
    if _VAULT_ID.fullmatch(text):
        return text
    return domain_key(text) + (f"@{profile}" if profile else "")


@dataclass
class Session:
    id: str
    state: State
    user_agent: str | None
    version: int


class SessionStore:
    def __init__(self, root: Path | None = None):
        self.root = root or sessions_dir()

    def _dir(self, domain: str, profile: str = "") -> Path:
        return self.root / vault_id(domain, profile)

    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        """Several engine processes share the vault, one per MCP client."""
        ensure_private_dir(self.root)
        fd = os.open(self.root / ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def _version(self, folder: Path) -> int:
        try:
            return (folder / "state.json").stat().st_mtime_ns
        except OSError:
            return 0

    def load(self, domain: str, profile: str = "") -> Session | None:
        folder = self._dir(domain, profile)
        version = self._version(folder)
        try:
            state = json.loads((folder / "state.json").read_text("utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(state, dict):
            return None
        now = time.time()
        state["cookies"] = [c for c in state.get("cookies", []) if not 0 < c.get("expires", -1) < now]
        state.setdefault("origins", [])
        return Session(folder.name, state, self._meta(folder).get("user_agent"), version)

    def version(self, domain: str, profile: str = "") -> int:
        return self._version(self._dir(domain, profile))

    def save(
        self,
        domain: str,
        state: State,
        *,
        profile: str = "",
        source: str,
        user_agent: str | None = None,
        expected_version: int | None = None,
    ) -> bool:
        """Write a session. With `expected_version`, skip if someone saved a newer one meanwhile,
        so a slow headless fetch cannot overwrite a sign-in the user just completed."""
        if not state.get("cookies") and not state.get("origins"):
            return False
        with self._locked():
            folder = self._dir(domain, profile)
            if expected_version is not None and self._version(folder) != expected_version:
                return False
            ensure_private_dir(folder)
            meta = self._meta(folder)
            if source == "steering":
                meta["steered_at"] = _now()
            if user_agent:
                meta["user_agent"] = user_agent
            meta["saved_at"] = _now()
            write_private(folder / "state.json", json.dumps(state))
            write_private(folder / "meta.json", json.dumps(meta))
            return True

    @staticmethod
    def _meta(folder: Path) -> dict[str, Any]:
        try:
            meta = json.loads((folder / "meta.json").read_text("utf-8"))
            return meta if isinstance(meta, dict) else {}
        except (OSError, ValueError):
            return {}

    def list(self) -> list[dict[str, Any]]:
        """Describe saved sessions without any cookie names, values or storage contents."""
        if not self.root.is_dir():
            return []
        result = []
        for folder in sorted(self.root.iterdir()):
            if folder.name.startswith(".") or not (folder / "state.json").is_file():
                continue
            session = self.load(folder.name)
            meta = self._meta(folder)
            domain, _, profile = folder.name.partition("@")
            result.append(
                {
                    "id": folder.name,
                    "domain": domain,
                    "view": profile.replace("_", " ").strip().upper() or None,
                    "saved_at": meta.get("saved_at"),
                    "signed_in_by_user": "steered_at" in meta,
                    "cookie_count": len(session.state["cookies"]) if session else 0,
                }
            )
        return result

    def clear(self, domain: str | None = None) -> list[str]:
        """Delete a site's sessions including its regional views, a single one by its id, or
        everything. Returns the ids removed."""
        removed = []
        with self._locked():
            if domain is not None:
                key = vault_id(domain)
                folders = [self.root / key, *([] if "@" in key else self.root.glob(f"{key}@*"))]
            else:
                folders = [f for f in self.root.iterdir() if f.is_dir() and not f.name.startswith(".")]
            for folder in folders:
                if folder.is_dir() and not folder.is_symlink():
                    shutil.rmtree(folder)
                    removed.append(folder.name)
        return sorted(removed)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
