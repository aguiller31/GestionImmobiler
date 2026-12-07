"""Sign-in check for every request (pure ASGI, so downloads stream through untouched).

While no user has a password, requests pass as before (user switcher). Once sign-in is on,
a request needs a valid session cookie; the ``current_user_id`` cookie the pages read is then
rewritten from the session, so it can no longer be chosen by hand.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from http.cookies import SimpleCookie

from app.db import get_session
from app.services import auth, sharing

PUBLIC_PREFIXES = ("/login", "/static/", "/health", "/manifest.webmanifest", "/sw.js", "/offline",
                   "/favicon.ico", "/locataire/", "/api/")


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
            from urllib.parse import quote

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
