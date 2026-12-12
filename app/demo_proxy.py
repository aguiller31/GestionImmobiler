"""Forwards the requests of a browser visiting the demo to the demo server (pure ASGI, streamed).

A visitor who clicked « Découvrir la démo » carries the ``demo_visit`` cookie: every request of
that browser then goes to the demo process (app/services/demo_host.py) instead of the real
application, at the same address, until « Quitter la démo ». The two never share cookies: the
demo's cookies are stored with a ``demo__`` prefix, and only those are sent to it, so the demo
never sees the real session and the real application never sees the demo's choice of user.
"""

from __future__ import annotations

import asyncio
import logging
from urllib.parse import quote

from app.middleware import _cookies
from app.services import demo_host

logger = logging.getLogger(__name__)

MARKER = "demo_visit"
PREFIX = "demo__"
# Served by the real application even during a visit: starting and leaving the demo.
OWN_PATHS = ("/demo/essayer", "/demo/quitter")
HOP_BY_HOP = {b"connection", b"keep-alive", b"transfer-encoding", b"te", b"trailer", b"upgrade",
              b"proxy-connection", b"proxy-authorization", b"proxy-authenticate"}
DROPPED_REQUEST = HOP_BY_HOP | {b"cookie", b"x-forwarded-for", b"x-forwarded-proto", b"x-demo-embedded",
                                b"content-length"}


def demo_cookies(cookies: dict[str, str]) -> dict[str, str]:
    return {name[len(PREFIX):]: value for name, value in cookies.items() if name.startswith(PREFIX)}


def rename_set_cookie(value: bytes) -> bytes:
    """``name=value; attributes`` set by the demo, stored under the demo's prefix."""
    return PREFIX.encode() + value.lstrip()


async def _plain(send, status: int, text: str, headers: list | None = None) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"text/plain; charset=utf-8"), (b"cache-control", b"no-store")]
                + (headers or [])})
    await send({"type": "http.response.body", "body": text.encode()})


class DemoProxyMiddleware:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"].startswith(OWN_PATHS) or not demo_host.enabled():
            await self.app(scope, receive, send)
            return
        cookies = _cookies(scope)
        if cookies.get(MARKER) != "1":
            await self.app(scope, receive, send)
            return
        port = demo_host.running_port()
        if port is None:  # stopped after a quiet while: start it again and come back
            await self._restart(scope, send)
            return
        started = False

        async def tracked(message):
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await forward(scope, receive, tracked, port, demo_cookies(cookies))
        except (ConnectionError, OSError, asyncio.IncompleteReadError, ValueError) as exc:
            logger.warning("demo proxy: %r", exc)
            if not started:
                await self._restart(scope, send)

    async def _restart(self, scope, send) -> None:
        if scope["method"] in ("GET", "HEAD") and not any(n == b"hx-request" for n, _ in scope["headers"]):
            target = scope["path"] + ("?" + scope["query_string"].decode("latin-1") if scope.get("query_string") else "")
            location = "/demo/essayer?suite=" + quote(target, safe="")
            await send({"type": "http.response.start", "status": 303,
                        "headers": [(b"location", location.encode()), (b"cache-control", b"no-store")]})
            await send({"type": "http.response.body", "body": b""})
            return
        await _plain(send, 503, "La démo redémarre : rechargez la page dans quelques secondes.",
                     [(b"hx-refresh", b"true")])


async def forward(scope, receive, send, port: int, cookies: dict[str, str]) -> None:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        await _send_request(scope, receive, writer, cookies)
        await _relay_response(scope, reader, send)
    finally:
        writer.close()


async def _send_request(scope, receive, writer, cookies: dict[str, str]) -> None:
    headers = [(name.lower(), value) for name, value in scope["headers"] if name.lower() not in DROPPED_REQUEST]
    length = next((value for name, value in scope["headers"] if name.lower() == b"content-length"), None)
    if cookies:
        headers.append((b"cookie", "; ".join(f"{k}={v}" for k, v in cookies.items()).encode("latin-1")))
    client = (scope.get("client") or ("127.0.0.1", 0))[0]
    headers += [(b"x-forwarded-for", client.encode()), (b"x-forwarded-proto", scope.get("scheme", "http").encode()),
                (b"x-demo-embedded", b"1"), (b"connection", b"close")]
    chunked = length is None and scope["method"] not in ("GET", "HEAD", "OPTIONS", "DELETE")
    headers.append((b"transfer-encoding", b"chunked") if chunked else (b"content-length", length or b"0"))
    target = scope.get("raw_path") or quote(scope["path"]).encode()
    if scope.get("query_string"):
        target += b"?" + scope["query_string"]
    head = scope["method"].encode() + b" " + target + b" HTTP/1.1\r\n"
    head += b"".join(name + b": " + value + b"\r\n" for name, value in headers) + b"\r\n"
    writer.write(head)
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            raise ConnectionError("visitor left")
        body = message.get("body", b"")
        if body:
            writer.write(b"%x\r\n%s\r\n" % (len(body), body) if chunked else body)
            await writer.drain()
        if not message.get("more_body"):
            break
    if chunked:
        writer.write(b"0\r\n\r\n")
    await writer.drain()


async def _relay_response(scope, reader, send) -> None:
    raw = await reader.readuntil(b"\r\n\r\n")
    lines = raw[:-4].split(b"\r\n")
    status = int(lines[0].split(b" ", 2)[1])
    headers, length, chunked = [], None, False
    for line in lines[1:]:
        name, _, value = line.partition(b":")
        name, value = name.strip().lower(), value.strip()
        if name == b"transfer-encoding":
            chunked = b"chunked" in value.lower()
            continue
        if name in HOP_BY_HOP:
            continue
        if name == b"content-length":
            length = int(value)
        if name == b"set-cookie":
            value = rename_set_cookie(value)
        headers.append((name, value))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    if scope["method"] == "HEAD" or status in (204, 304):
        await send({"type": "http.response.body", "body": b""})
        return
    if chunked:
        while True:
            size = int((await reader.readuntil(b"\r\n")).split(b";")[0].strip(), 16)
            if size == 0:
                while (await reader.readuntil(b"\r\n")) != b"\r\n":  # trailers
                    pass
                break
            chunk = await reader.readexactly(size)
            await reader.readexactly(2)
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
    elif length is not None:
        left = length
        while left > 0:
            chunk = await reader.read(min(left, 65536))
            if not chunk:
                break
            left -= len(chunk)
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
    else:
        while chunk := await reader.read(65536):
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
    await send({"type": "http.response.body", "body": b""})
