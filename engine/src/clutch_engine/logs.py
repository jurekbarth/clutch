"""Logging. stdout belongs to the MCP protocol, so logs only go to stderr and ~/Library/Logs/Clutch."""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from .paths import ensure_private_dir, logs_dir
from .security import RedactingFormatter

_FORMAT = "%(asctime)s %(levelname)s %(process)d %(name)s: %(message)s"


def configure(mode: str, verbose: bool = False) -> None:
    formatter = RedactingFormatter(_FORMAT)
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    try:
        path = ensure_private_dir(logs_dir()) / f"clutch-mcp-{mode}.log"
        handlers.append(RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8"))
    except OSError:
        pass
    root = logging.getLogger()
    root.handlers[:] = handlers
    root.setLevel(logging.INFO)
    for handler in handlers:
        handler.setFormatter(formatter)
    logging.getLogger("clutch").setLevel(logging.DEBUG if verbose else logging.INFO)
    for noisy in ("mcp", "uvicorn", "httpx", "httpx2", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def quiet_scrapling() -> None:
    """Scrapling logs every fetched URL at INFO through its own handler. Route it through ours."""
    logger = logging.getLogger("scrapling")
    logger.handlers.clear()
    logger.propagate = True
    logger.setLevel(logging.WARNING)
