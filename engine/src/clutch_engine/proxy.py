"""A loopback forward proxy that applies the SSRF guard to every headless browser connection.

Playwright route handlers do not see redirect hops, WebSockets or a second DNS lookup, so a
public page could still bounce the browser to 127.0.0.1. Here each connection is resolved,
checked and dialled by address, which closes redirects and DNS rebinding alike. TLS stays end
to end: HTTPS is tunnelled with CONNECT and never decrypted.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from urllib.parse import urlsplit

from .errors import BlockedURLError, ClutchError
from .security import UrlGuard

log = logging.getLogger("clutch.proxy")

_MAX_HEAD = 256 * 1024
_CONNECT_TIMEOUT = 6
_DROP_HEADERS = {"proxy-connection", "proxy-authorization", "connection", "keep-alive"}


class GuardProxy:
    def __init__(self, guard: UrlGuard):
        self.guard = guard
        self.blocked_count = 0
        self._server: asyncio.Server | None = None
        self._lock = asyncio.Lock()
        self._connections: set[asyncio.Task[None]] = set()

    async def url(self) -> str:
        """Start on first use and return the proxy URL."""
        async with self._lock:
            if self._server is None:
                self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0, limit=_MAX_HEAD)
            return f"http://127.0.0.1:{self._server.sockets[0].getsockname()[1]}"

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
        for task in list(self._connections):
            task.cancel()
        await asyncio.gather(*self._connections, return_exceptions=True)

    async def _dial(self, host: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        error: Exception = OSError("no address")
        for address in await self.guard.resolve(host, port):
            try:
                return await asyncio.wait_for(asyncio.open_connection(address, port), _CONNECT_TIMEOUT)
            except (OSError, asyncio.TimeoutError) as exc:
                error = exc
        raise error

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        upstream: asyncio.StreamWriter | None = None
        task = asyncio.current_task()
        assert task is not None
        self._connections.add(task)
        task.add_done_callback(self._connections.discard)
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
            request_line, *header_lines = head[:-4].decode("latin-1").split("\r\n")
            method, target, version = request_line.split(" ")
            try:
                if method == "CONNECT":
                    parts = urlsplit(f"//{target}")
                    up_reader, upstream = await self._dial((parts.hostname or "").rstrip("."), parts.port or 443)
                    writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                else:
                    _, host, port = self.guard.parse(target)
                    up_reader, upstream = await self._dial(host, port)
                    parts = urlsplit(target)
                    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
                    kept = [h for h in header_lines if h.split(":", 1)[0].strip().lower() not in _DROP_HEADERS]
                    # One request per connection, so a reused connection cannot switch hosts unchecked.
                    # Upgrade requests (ws://) need their Connection header to survive.
                    upgrade = any(h.lower().startswith("upgrade:") for h in kept)
                    kept.append("Connection: Upgrade" if upgrade else "Connection: close")
                    upstream.write("\r\n".join([f"{method} {path} {version}", *kept, "", ""]).encode("latin-1"))
            except BlockedURLError:
                self.blocked_count += 1
                log.warning("Blocked a browser request to a local or private address")
                await self._refuse(writer, "403 Forbidden")
                return
            except (ClutchError, OSError, asyncio.TimeoutError):
                await self._refuse(writer, "502 Bad Gateway")
                return
            await self._relay(reader, writer, up_reader, upstream)
        except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError):
            pass
        finally:
            for stream in (upstream, writer):
                if stream is not None:
                    with contextlib.suppress(Exception):
                        stream.close()

    @staticmethod
    async def _refuse(writer: asyncio.StreamWriter, status: str) -> None:
        writer.write(f"HTTP/1.1 {status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
        await writer.drain()

    @staticmethod
    async def _relay(
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        up_reader: asyncio.StreamReader,
        up_writer: asyncio.StreamWriter,
    ) -> None:
        async def pump(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
            with contextlib.suppress(OSError):
                while data := await source.read(65536):
                    sink.write(data)
                    await sink.drain()
                if sink.can_write_eof():
                    sink.write_eof()

        upload = asyncio.create_task(pump(reader, up_writer))
        try:
            await pump(up_reader, writer)
        finally:
            upload.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await upload
