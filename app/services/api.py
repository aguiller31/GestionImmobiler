"""Read-only API (« /api/v1/… », bearer key) and webhooks.

API keys: a user creates one in « API et webhooks »; it is shown once, only its SHA-256 is
stored, and it reads what that user can see (their properties, leases, agenda, finances).

Webhooks: each action recorded in a property's history (rent checked, document added, task,
lease…) is POSTed as JSON to the webhooks of the property's members, in a background thread.
The body is signed with HMAC-SHA256 and the webhook's secret: header
``X-Immobilier-Signature: sha256=<hex>``; ``X-Immobilier-Event`` gives the action.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import threading
import urllib.request
from datetime import datetime

from app.timeutil import utcnow
from urllib.parse import urlsplit

from sqlmodel import Session, select

from app.models import ApiToken, PropertyMember, User, Webhook
from app.services import demo

logger = logging.getLogger(__name__)
MAX_TOKENS = 20
MAX_WEBHOOKS = 10
TIMEOUT = 5


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_token(session: Session, user: User, label: str) -> str:
    label = label.strip()[:100]
    if not label:
        raise ValueError("Donnez un nom à la clé (ex. « Home Assistant »).")
    if len(list_tokens(session, user.id)) >= MAX_TOKENS:
        raise ValueError(f"{MAX_TOKENS} clés au plus.")
    token = "imm_" + secrets.token_urlsafe(30)
    session.add(ApiToken(user_id=user.id, label=label, token_hash=_hash(token)))
    session.commit()
    return token


def list_tokens(session: Session, user_id: int) -> list[ApiToken]:
    return list(session.exec(select(ApiToken).where(ApiToken.user_id == user_id).order_by(ApiToken.created_at)).all())


def revoke_token(session: Session, user_id: int, token_id: int) -> None:
    token = session.get(ApiToken, token_id)
    if token is not None and token.user_id == user_id:
        session.delete(token)
        session.commit()


def authenticate(session: Session, header: str | None) -> User | None:
    if not header or not header.lower().startswith("bearer "):
        return None
    raw = header[7:].strip()
    if not raw.startswith("imm_") or len(raw) > 100:
        return None
    token = session.exec(select(ApiToken).where(ApiToken.token_hash == _hash(raw))).first()
    if token is None:
        return None
    now = utcnow()
    if token.last_used_at is None or (now - token.last_used_at).total_seconds() > 300:
        token.last_used_at = now
        session.add(token)
        session.commit()
    return session.get(User, token.user_id)


# ------------------------------------------------------------------ webhooks


def add_webhook(session: Session, user: User, url: str) -> Webhook:
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc or len(url) > 500:
        raise ValueError("Adresse invalide : elle doit commencer par https:// (ou http:// sur le réseau local).")
    if len(list_webhooks(session, user.id)) >= MAX_WEBHOOKS:
        raise ValueError(f"{MAX_WEBHOOKS} webhooks au plus.")
    hook = Webhook(user_id=user.id, url=url, secret=secrets.token_hex(24))
    session.add(hook)
    session.commit()
    session.refresh(hook)
    return hook


def list_webhooks(session: Session, user_id: int) -> list[Webhook]:
    return list(session.exec(select(Webhook).where(Webhook.user_id == user_id).order_by(Webhook.created_at)).all())


def delete_webhook(session: Session, user_id: int, hook_id: int) -> None:
    hook = session.get(Webhook, hook_id)
    if hook is not None and hook.user_id == user_id:
        session.delete(hook)
        session.commit()


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _post(url: str, body: bytes, headers: dict) -> str:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310 (user's own address)
        return f"HTTP {response.status}"


def deliver(targets: list[tuple[int, str, str]], event: str, payload: dict, engine=None) -> list[str]:
    """POST the payload to each (webhook id, url, secret); returns the statuses."""
    body = json.dumps({"event": event, **payload}, ensure_ascii=False, default=str).encode()
    statuses = []
    for hook_id, url, secret in targets:
        headers = {"Content-Type": "application/json", "User-Agent": "gestion-immobiliere-webhook",
                   "X-Immobilier-Event": event, "X-Immobilier-Signature": sign(secret, body)}
        try:
            status = "Non envoyé (mode démo)" if demo.active() else _post(url, body, headers)
        except Exception as exc:  # noqa: BLE001 — a failing receiver must not break anything
            status = f"Échec : {type(exc).__name__}"[:100]
            logger.info("webhook %s failed: %s", hook_id, exc)
        statuses.append(status)
        if engine is not None:
            with Session(engine) as session:
                hook = session.get(Webhook, hook_id)
                if hook is not None:
                    hook.last_status = f"{utcnow():%d/%m %H:%M} UTC — {status}"[:100]
                    session.add(hook)
                    session.commit()
    return statuses


def targets_for_property(session: Session, property_id: int) -> list[tuple[int, str, str]]:
    rows = session.exec(
        select(Webhook).join(PropertyMember, PropertyMember.user_id == Webhook.user_id)
        .where(PropertyMember.property_id == property_id)
    ).all()
    return [(hook.id, hook.url, hook.secret) for hook in rows]


def dispatch(session: Session, entry) -> None:
    """Send an activity entry to the webhooks, in the background."""
    try:
        targets = targets_for_property(session, entry.property_id)
    except Exception:  # noqa: BLE001 (e.g. table missing during a migration)
        return
    if not targets:
        return
    payload = {"property_id": entry.property_id, "action": entry.action, "label": entry.label,
               "target_type": entry.target_type, "target_id": entry.target_id,
               "occurred_at": entry.occurred_at.isoformat() + "Z", "user_id": entry.user_id}
    threading.Thread(target=deliver, args=(targets, entry.action, payload, session.get_bind()), daemon=True,
                     name="webhook").start()
