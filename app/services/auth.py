"""Optional sign-in: passwords (scrypt), 6-digit authenticator codes (TOTP, RFC 6238) and
sessions. Nothing changes until a first user sets a password; from then on every page asks
to sign in and the user switcher disappears.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import struct
import threading
import time
from datetime import datetime, timedelta

from app.timeutil import utcnow
from urllib.parse import quote

from sqlmodel import Session, select

from app.models import User, UserSession

SESSION_COOKIE = "session"
SESSION_DAYS = 30
MIN_PASSWORD = 10

# ------------------------------------------------------------------ passwords


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$16384$8$1$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def check_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        computed = hashlib.scrypt(
            password.encode("utf-8"), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=32
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(computed, base64.b64decode(digest))


def validate_new_password(password: str, confirm: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"Le mot de passe doit faire au moins {MIN_PASSWORD} caractères.")
    if len(password) > 200:
        raise ValueError("Le mot de passe est trop long.")
    if password != confirm:
        raise ValueError("Les deux mots de passe ne sont pas identiques.")


def set_password(session: Session, user: User, password: str, confirm: str) -> None:
    from app.services import demo

    if demo.active():
        raise ValueError(demo.NO_PASSWORD)
    validate_new_password(password, confirm)
    user.password_hash = hash_password(password)
    session.add(user)
    session.commit()


def sign_in_enabled(session: Session) -> bool:
    return session.exec(select(User.id).where(User.password_hash.is_not(None)).limit(1)).first() is not None


# ------------------------------------------------------------------- TOTP


def new_totp_secret() -> str:
    return base64.b32encode(os.urandom(20)).decode().rstrip("=")


def totp_code(secret: str, at: float | None = None, step: int = 30) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    counter = int((at if at is not None else time.time()) // step)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{value % 1_000_000:06d}"


def check_totp(secret: str | None, code: str, at: float | None = None) -> bool:
    """Accepts the current code and the ones just before and after (clock drift)."""
    code = "".join(ch for ch in (code or "") if ch.isdigit())
    if not secret or len(code) != 6:
        return False
    now = at if at is not None else time.time()
    return any(hmac.compare_digest(totp_code(secret, now + shift * 30), code) for shift in (-1, 0, 1))


def totp_uri(secret: str, account: str) -> str:
    label = quote(f"Gestion immobilière:{account}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote('Gestion immobilière')}"


# ---------------------------------------------------------------- sessions


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def open_session(session: Session, user: User, device: str | None) -> str:
    token = secrets.token_urlsafe(32)
    session.add(UserSession(user_id=user.id, token_hash=_token_hash(token), device=(device or "")[:200] or None))
    session.commit()
    return token


def session_user(session: Session, token: str | None) -> tuple[User, UserSession] | None:
    """The signed-in user for a cookie token, or None (unknown or expired session)."""
    if not token or len(token) > 100:
        return None
    row = session.exec(select(UserSession).where(UserSession.token_hash == _token_hash(token))).first()
    if row is None:
        return None
    now = utcnow()
    if now - row.last_seen_at > timedelta(days=SESSION_DAYS):
        session.delete(row)
        session.commit()
        return None
    if now - row.last_seen_at > timedelta(minutes=5):  # sliding expiry, few writes
        row.last_seen_at = now
        session.add(row)
        session.commit()
    user = session.get(User, row.user_id)
    if user is None or not user.password_hash:
        return None
    return user, row


def close_session(session: Session, token: str | None) -> None:
    if token:
        row = session.exec(select(UserSession).where(UserSession.token_hash == _token_hash(token))).first()
        if row is not None:
            session.delete(row)
            session.commit()


def list_sessions(session: Session, user_id: int) -> list[UserSession]:
    return list(session.exec(
        select(UserSession).where(UserSession.user_id == user_id).order_by(UserSession.last_seen_at.desc())
    ).all())


def revoke_session(session: Session, user_id: int, session_id: int) -> None:
    row = session.get(UserSession, session_id)
    if row is not None and row.user_id == user_id:
        session.delete(row)
        session.commit()


def revoke_other_sessions(session: Session, user_id: int, keep_id: int | None) -> None:
    for row in list_sessions(session, user_id):
        if row.id != keep_id:
            session.delete(row)
    session.commit()


def device_label(user_agent: str | None) -> str:
    agent = user_agent or ""
    system = next((name for key, name in (
        ("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
        ("Mac OS", "Mac"), ("Linux", "Linux"),
    ) if key in agent), "Appareil")
    browser = next((name for key, name in (
        ("Edg/", "Edge"), ("Firefox", "Firefox"), ("Chrome", "Chrome"), ("Safari", "Safari"),
    ) if key in agent), "navigateur")
    return f"{browser} sur {system}"


# ------------------------------------------------------------ rate limiting


class AttemptLimiter:
    """At most ``limit`` failed attempts per key over ``window`` seconds (in memory: one
    worker, and a restart simply forgets)."""

    def __init__(self, limit: int = 5, window: int = 900):
        self.limit, self.window = limit, window
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def blocked(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            recent = [t for t in self._failures.get(key, []) if now - t < self.window]
            self._failures[key] = recent
            return len(recent) >= self.limit

    def failed(self, key: str) -> None:
        with self._lock:
            self._failures.setdefault(key, []).append(time.monotonic())

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)


login_limiter = AttemptLimiter()
