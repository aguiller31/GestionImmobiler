"""Sign-in check for every request (pure ASGI, so downloads stream through untouched).

While no user has a password, requests pass as before (user switcher). Once sign-in is on,
a request needs a valid session cookie; the ``current_user_id`` cookie the pages read is then
rewritten from the session, so it can no longer be chosen by hand.
"""

from __future__ import annotations

import re
import time
from contextlib import contextmanager
from http.cookies import SimpleCookie
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

from app.db import get_session
from app.services import auth, sharing

PUBLIC_PREFIXES = ("/login", "/static/", "/health", "/manifest.webmanifest", "/sw.js", "/offline",
                   "/favicon.ico", "/locataire/", "/api/", "/demo/essayer", "/demo/quitter")


@contextmanager
def db_session(scope):
    """The request's database session, honouring test overrides of ``get_session``."""
    app = scope.get("app")
    factory = getattr(app, "dependency_overrides", {}).get(get_session, get_session)
    generator = factory()
    try:
        yield next(generator)
    finally:
        generator.close()


def _cookies(scope) -> dict[str, str]:
    jar = SimpleCookie()
    for name, value in scope.get("headers", []):
        if name == b"cookie":
            try:
                jar.load(value.decode("latin-1"))
            except Exception:
                pass
    return {key: morsel.value for key, morsel in jar.items()}


def _with_cookies(scope, cookies: dict[str, str]):
    headers = [(n, v) for n, v in scope.get("headers", []) if n != b"cookie"]
    headers.append((b"cookie", "; ".join(f"{k}={v}" for k, v in cookies.items()).encode("latin-1")))
    return {**scope, "headers": headers}


class EmptyQueryMiddleware:
    """Drop empty query parameters (``?property_id=``, sent by « Tous les biens » options and
    cleared search fields), so a route sees « not given » and uses its default instead of
    answering 422 for an empty number or boolean."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("query_string"):
            raw = scope["query_string"].decode("latin-1")
            pairs = parse_qsl(raw, keep_blank_values=True)
            kept = [(key, value) for key, value in pairs if value != ""]
            if len(kept) != len(pairs):
                scope = dict(scope, query_string=urlencode(kept).encode("latin-1"))
        await self.app(scope, receive, send)


class SignatureChoiceMiddleware:
    """``?signature=0`` on a page or a PDF leaves the user's signature (and « Lu et approuvé »)
    out of the documents it produces (services/signature.py)."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and b"signature=" in scope.get("query_string", b""):
            values = [value for key, value in parse_qsl(scope["query_string"].decode("latin-1")) if key == "signature"]
            if values and values[-1] == "0":
                from app.services import signature  # noqa: PLC0415

                token = signature.set_wanted(False)
                try:
                    await self.app(scope, receive, send)
                finally:
                    signature.reset_wanted(token)
                return
        await self.app(scope, receive, send)


class SignInMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"].startswith(PUBLIC_PREFIXES):
            await self.app(scope, receive, send)
            return
        cookies = _cookies(scope)
        with db_session(scope) as session:
            if not auth.sign_in_enabled(session):
                found = None
                enabled = False
            else:
                enabled = True
                found = auth.session_user(session, cookies.get(auth.SESSION_COOKIE))
                user_id = found[0].id if found else None
                session_id = found[1].id if found else None
        if not enabled:
            await self.app(scope, receive, send)
            return
        if found is None:
            await self._refuse(scope, send)
            return
        cookies["current_user_id"] = str(user_id)
        scope = _with_cookies(scope, cookies)
        scope.setdefault("state", {})["session_id"] = session_id
        await self.app(scope, receive, send)

    async def _refuse(self, scope, send):
        if scope["method"] in ("GET", "HEAD") and not _is_htmx(scope):
            path = scope["path"] + (("?" + scope["query_string"].decode()) if scope.get("query_string") else "")
            location = "/login?next=" + quote(path, safe="")
            await send({"type": "http.response.start", "status": 303,
                        "headers": [(b"location", location.encode()), (b"cache-control", b"no-store")]})
            await send({"type": "http.response.body", "body": b""})
            return
        body = "Session expirée : reconnectez-vous.".encode()
        headers = [(b"content-type", b"text/plain; charset=utf-8"), (b"hx-redirect", b"/login")]
        await send({"type": "http.response.start", "status": 401, "headers": headers})
        await send({"type": "http.response.body", "body": body})


def _is_htmx(scope) -> bool:
    return any(name == b"hx-request" for name, _ in scope.get("headers", []))


# POSTs under a property that only read (downloads, previews).
_READ_ONLY_POSTS = re.compile(r"^/properties/\d+/(documents/zip|applications/\d+/export)$")
_PROPERTY_PATH = re.compile(r"^/properties/(\d+)(/|$)")


class ReadOnlyMiddleware:
    """Refuses changes to a property from a member who may only read it (« Lecture seule »).
    Runs after the sign-in check, so the user cookie is trusted when sign-in is on."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        match = _PROPERTY_PATH.match(scope.get("path", "")) if scope["type"] == "http" else None
        if (
            match is None
            or scope["method"] in ("GET", "HEAD", "OPTIONS")
            or _READ_ONLY_POSTS.match(scope["path"])
        ):
            await self.app(scope, receive, send)
            return
        raw_user = _cookies(scope).get("current_user_id", "")
        role = None
        if raw_user.isdigit():
            with db_session(scope) as session:
                role = sharing.member_role(session, int(match.group(1)), int(raw_user))
        if role is not None and not sharing.can_edit(role):
            body = "Vous avez accès à ce bien en lecture seule : modification impossible.".encode()
            await send({"type": "http.response.start", "status": 403,
                        "headers": [(b"content-type", b"text/plain; charset=utf-8")]})
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)


class SecurityMiddleware:
    """Three cheap protections, in front of everything else:

    * changes coming from another site are refused (CSRF): browsers say where a request comes
      from with ``Sec-Fetch-Site`` (or ``Origin`` for older ones);
    * one address may not send more than ``limit`` requests a minute (``public_limit`` on the
      public tenant pages and API), so a script cannot hammer the Raspberry Pi;
    * a few response headers (no MIME sniffing, no framing by other sites, no full referrer).
    """

    SAFE = ("GET", "HEAD", "OPTIONS")
    CSRF_EXEMPT = ("/api/", "/share-target")
    PUBLIC = ("/locataire/", "/api/")
    HEADERS = [
        (b"x-content-type-options", b"nosniff"),
        (b"x-frame-options", b"SAMEORIGIN"),
        (b"referrer-policy", b"same-origin"),
    ]

    def __init__(self, app, limit: int = 1200, public_limit: int = 120):
        self.app = app
        self.limit, self.public_limit = limit, public_limit
        self._counts: dict[tuple[str, bool], tuple[int, int]] = {}
        _rate_limited.append(self)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        if scope["method"] not in self.SAFE and not path.startswith(self.CSRF_EXEMPT) and _cross_site(scope):
            await _plain(send, 403, "Requête refusée : elle ne vient pas de l’application.")
            return
        if self._over_limit(scope, path.startswith(self.PUBLIC)):
            await _plain(send, 429, "Trop de requêtes : réessayez dans une minute.", [(b"retry-after", b"60")])
            return

        async def with_headers(message):
            if message["type"] == "http.response.start":
                present = {name.lower() for name, _ in message.get("headers", [])}
                extra = [(n, v) for n, v in self.HEADERS if n not in present]
                message = {**message, "headers": list(message.get("headers", [])) + extra}
            await send(message)

        await self.app(scope, receive, with_headers)

    def _over_limit(self, scope, public: bool) -> bool:
        client = (scope.get("client") or ("unknown", 0))[0]
        minute = int(time.monotonic() // 60)
        key = (client, public)
        start, count = self._counts.get(key, (minute, 0))
        if start != minute:
            start, count = minute, 0
        count += 1
        if len(self._counts) > 10_000:  # forget old addresses
            self._counts = {k: v for k, v in self._counts.items() if v[0] == minute}
        self._counts[key] = (start, count)
        return count > (self.public_limit if public else self.limit)


_rate_limited: list[SecurityMiddleware] = []


def reset_rate_limits() -> None:
    """Forget every count (tests run hundreds of requests from one address)."""
    for middleware in _rate_limited:
        middleware._counts.clear()


def _header(scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", []):
        if key == name:
            return value.decode("latin-1")
    return None


def _cross_site(scope) -> bool:
    fetch_site = _header(scope, b"sec-fetch-site")
    if fetch_site is not None:
        return fetch_site not in ("same-origin", "none")
    origin = _header(scope, b"origin")
    if origin is None:
        return False  # old browser or not a browser: nothing to compare
    return urlsplit(origin).netloc != (_header(scope, b"host") or "")


async def _plain(send, status: int, text: str, headers=None) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"text/plain; charset=utf-8"), *(headers or [])]})
    await send({"type": "http.response.body", "body": text.encode()})
