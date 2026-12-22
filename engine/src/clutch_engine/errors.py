"""Errors whose messages are safe to show to an MCP client."""


class ClutchError(Exception):
    """A failure with a stable code. The message must never contain secrets."""

    code = "ERROR"

    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        if code:
            self.code = code

    def __str__(self) -> str:
        return f"{self.code}: {super().__str__()}"


class BlockedURLError(ClutchError):
    code = "BLOCKED_URL"


class FetchError(ClutchError):
    code = "FETCH_FAILED"


class BrowserMissingError(ClutchError):
    code = "BROWSER_NOT_FOUND"
