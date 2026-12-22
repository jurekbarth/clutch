"""Filesystem locations. Every directory Clutch creates is private to the user."""

from __future__ import annotations

import os
from pathlib import Path


def support_dir() -> Path:
    """`~/Library/Application Support/Clutch`, or `$CLUTCH_HOME` for tests and development."""
    override = os.environ.get("CLUTCH_HOME")
    return Path(override) if override else Path.home() / "Library" / "Application Support" / "Clutch"


def sessions_dir() -> Path:
    return support_dir() / "sessions"


def ipc_file() -> Path:
    return support_dir() / "ipc.json"


def token_file() -> Path:
    return support_dir() / "token"


def logs_dir() -> Path:
    override = os.environ.get("CLUTCH_HOME")
    return Path(override) / "Logs" if override else Path.home() / "Library" / "Logs" / "Clutch"


def ensure_private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)
    return path


def write_private(path: Path, data: str) -> None:
    """Atomically write a file that is never readable by other users, not even briefly."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
