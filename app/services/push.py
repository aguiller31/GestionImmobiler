"""Web push notifications to the phones and computers where a user turned them on.

Standard Web Push, without a third-party service of ours: the server signs each request with its
own VAPID key (kept in ``DATA_DIR/vapid.pem``) and encrypts the message for the device
(RFC 8291, aes128gcm); the browser's push service (Google, Apple, Mozilla) only relays it.

A daily digest (``NOTIFY_HOUR``, default 8) lists what is due today or late; the supervision
alerts use the same channel.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import struct
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime

from app.timeutil import utcnow
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlmodel import Session, select

from app.models import PushSubscription, User
from app.services.formatting import s

logger = logging.getLogger(__name__)

KEY_FILE = "vapid.pem"
STATUS_FILE = "notify-status.json"


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def unb64url(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _point(public_key) -> bytes:
    return public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


# ------------------------------------------------------------------ VAPID


def vapid_key(data_dir: Path):
    """The server's signing key, created on first use (private: mode 600)."""
    path = Path(data_dir) / KEY_FILE
    if path.is_file():
        return serialization.load_pem_private_key(path.read_bytes(), password=None)
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(pem)
    return key


def public_key_b64(data_dir: Path) -> str:
    return b64url(_point(vapid_key(data_dir).public_key()))


def vapid_header(key, endpoint: str, subject: str, now: float | None = None) -> str:
    parts = urlsplit(endpoint)
    claims = {"aud": f"{parts.scheme}://{parts.netloc}", "exp": int((now or time.time()) + 12 * 3600), "sub": subject}
    signing_input = (
        b64url(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
        + "." + b64url(json.dumps(claims, separators=(",", ":")).encode())
    )
    r, s = decode_dss_signature(key.sign(signing_input.encode(), ec.ECDSA(hashes.SHA256())))
    token = signing_input + "." + b64url(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={token}, k={b64url(_point(key.public_key()))}"


# ------------------------------------------------------------- encryption


def _hkdf(salt: bytes, ikm: bytes, info: bytes, length: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(ikm)


def encrypt(payload: bytes, p256dh: str, auth: str, salt: bytes | None = None, server_key=None) -> bytes:
    """RFC 8291 message encryption, one aes128gcm record."""
    receiver = unb64url(p256dh)
    receiver_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), receiver)
    server_key = server_key or ec.generate_private_key(ec.SECP256R1())
    sender = _point(server_key.public_key())
    shared = server_key.exchange(ec.ECDH(), receiver_key)
    prk = _hkdf(unb64url(auth), shared, b"WebPush: info\x00" + receiver + sender, 32)
    salt = salt or os.urandom(16)
    cek = _hkdf(salt, prk, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf(salt, prk, b"Content-Encoding: nonce\x00", 12)
    record = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    return salt + struct.pack(">IB", 4096, len(sender)) + sender + record


# ------------------------------------------------------------------ sending


def send(config, subscription: PushSubscription, title: str, body: str, url: str = "/", opener=None) -> int:
    """Send one notification; returns the push service's HTTP status (0: not sent, demo mode)."""
    from app.services import demo

    if demo.active(config):
        return 0
    payload = json.dumps({"title": title, "body": body, "url": url}, ensure_ascii=False).encode()
    data = encrypt(payload, subscription.p256dh, subscription.auth)
    key = vapid_key(config.data_dir)
    request = urllib.request.Request(subscription.endpoint, data=data, method="POST", headers={
        "Authorization": vapid_header(key, subscription.endpoint, config.push_contact),
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "TTL": "86400",
        "Urgency": "normal",
    })
    try:
        with (opener or urllib.request.urlopen)(request, timeout=15) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


def notify_user(session: Session, config, user_id: int, title: str, body: str, url: str = "/", opener=None) -> int:
    """Send to every device of a user; forgets devices the push service no longer knows.
    Returns how many devices got it."""
    delivered = 0
    for subscription in session.exec(select(PushSubscription).where(PushSubscription.user_id == user_id)).all():
        try:
            status = send(config, subscription, title, body, url, opener)
        except OSError as exc:
            logger.warning("push failed: %s", exc)
            continue
        if status in (404, 410):
            session.delete(subscription)
        elif 200 <= status < 300:
            delivered += 1
            subscription.last_used_at = utcnow()
            session.add(subscription)
    session.commit()
    return delivered


def subscribe(session: Session, user: User, payload: dict, device: str | None) -> PushSubscription:
    endpoint = str(payload.get("endpoint", ""))
    keys = payload.get("keys") or {}
    p256dh, auth = str(keys.get("p256dh", "")), str(keys.get("auth", ""))
    if not endpoint.startswith("https://") or len(endpoint) > 1000:
        raise ValueError("Abonnement invalide.")
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64url(p256dh))
        if len(unb64url(auth)) != 16:
            raise ValueError
    except (ValueError, TypeError) as exc:
        raise ValueError("Abonnement invalide.") from exc
    row = session.exec(select(PushSubscription).where(PushSubscription.endpoint == endpoint)).first()
    row = row or PushSubscription(endpoint=endpoint, user_id=user.id, p256dh=p256dh, auth=auth)
    row.user_id, row.p256dh, row.auth, row.device = user.id, p256dh, auth, (device or "")[:200] or None
    session.add(row)
    session.commit()
    return row


def unsubscribe(session: Session, user_id: int, endpoint: str) -> None:
    row = session.exec(select(PushSubscription).where(PushSubscription.endpoint == endpoint)).first()
    if row is not None and row.user_id == user_id:
        session.delete(row)
        session.commit()


def devices(session: Session, user_id: int) -> list[PushSubscription]:
    return list(session.exec(
        select(PushSubscription).where(PushSubscription.user_id == user_id).order_by(PushSubscription.created_at)
    ).all())


# ------------------------------------------------------------------ digest


def digest(session: Session, user: User, today: date) -> tuple[str, str] | None:
    """Title and text of the morning notification, or None when nothing is due."""
    from app.services import agenda
    from app.services.properties import list_user_properties

    properties = [item for item in list_user_properties(session, user.id) if not item.archived]
    items = [item for item in agenda.upcoming(session, properties, today, horizon_days=0, reply_days=agenda.reply_days(user)) if item["date"] <= today]
    if not items:
        return None
    late = sum(1 for item in items if item.get("overdue"))
    title = f"{len(items)} échéance{'s' if len(items) > 1 else ''} aujourd’hui" + (f", dont {late} en retard" if late else "")
    lines = [f"• {item['title']} ({item['property_name']})" for item in items[:4]]
    if len(items) > 4:
        lines.append(f"… et {len(items) - 4} autre{s(len(items) - 4)}")
    return title, "\n".join(lines)


def _read_status(data_dir: Path) -> dict:
    try:
        return json.loads((Path(data_dir) / STATUS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def send_digests(session: Session, config, now: datetime | None = None, opener=None) -> int:
    """Once a day after NOTIFY_HOUR: the digest to each user who has a device."""
    now = now or datetime.now()
    status = _read_status(config.data_dir)
    if config.notify_hour < 0 or now.hour < config.notify_hour or status.get("digest") == now.date().isoformat():
        return 0
    sent = 0
    user_ids = set(session.exec(select(PushSubscription.user_id)).all())
    for user in session.exec(select(User).where(User.id.in_(user_ids))).all() if user_ids else []:
        message = digest(session, user, now.date())
        if message:
            sent += notify_user(session, config, user.id, message[0], message[1], "/agenda", opener)
        # What to do and bring for today's and tomorrow's appointments (services/checklists.py).
        from app.services import checklists

        for title, body, url in checklists.reminders(session, user, now.date()):
            sent += notify_user(session, config, user.id, title, body, url, opener)
    status["digest"] = now.date().isoformat()
    (Path(config.data_dir) / STATUS_FILE).write_text(json.dumps(status), encoding="utf-8")
    return sent


_stop: threading.Event | None = None
_thread: threading.Thread | None = None


def start_push_scheduler(engine, config) -> None:
    global _stop, _thread
    if config.notify_hour < 0 or (_thread is not None and _thread.is_alive()):
        return
    _stop = threading.Event()
    stop = _stop

    def loop() -> None:
        while not stop.wait(600):
            try:
                with Session(engine) as session:
                    send_digests(session, config)
            except Exception:
                logger.exception("push digest failed")
            try:
                from app.services import digest as weekly_digest

                with Session(engine) as session:
                    weekly_digest.send_weekly(session, config)
            except Exception:
                logger.exception("weekly summary failed")

    _thread = threading.Thread(target=loop, name="push-digest", daemon=True)
    _thread.start()


def stop_push_scheduler() -> None:
    global _stop, _thread
    if _stop is not None:
        _stop.set()
    if _thread is not None:
        _thread.join(timeout=2)
    _stop = _thread = None
