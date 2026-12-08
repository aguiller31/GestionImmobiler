import json
import struct
from datetime import date, datetime
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.models import PushSubscription
from app.services import push
from app.services.push import b64url, unb64url
from app.services.users import create_user
from sqlmodel import select


def _hkdf(salt, ikm, info, length):
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(ikm)


class Browser:
    """The receiving side of RFC 8291, to check what the server sends."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.auth = b"0123456789abcdef"
        point = self.key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.p256dh = b64url(point)

    def decrypt(self, body: bytes) -> bytes:
        salt, (rs, idlen) = body[:16], struct.unpack(">IB", body[16:21])
        sender = body[21:21 + idlen]
        record = body[21 + idlen:]
        shared = self.key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sender))
        prk = _hkdf(self.auth, shared, b"WebPush: info\x00" + unb64url(self.p256dh) + sender, 32)
        cek = _hkdf(salt, prk, b"Content-Encoding: aes128gcm\x00", 16)
        nonce = _hkdf(salt, prk, b"Content-Encoding: nonce\x00", 12)
        plain = AESGCM(cek).decrypt(nonce, record, None)
        assert plain.endswith(b"\x02") and rs == 4096
        return plain[:-1]


class FakeResponse:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@pytest.fixture
def config(tmp_path):
    return SimpleNamespace(data_dir=tmp_path, push_contact="mailto:test@example.com", notify_hour=8)


def test_encryption_round_trip():
    browser = Browser()
    body = push.encrypt(b'{"title": "Bonjour"}', browser.p256dh, b64url(browser.auth))
    assert browser.decrypt(body) == b'{"title": "Bonjour"}'


def test_vapid_key_is_kept_and_header_verifies(config):
    key = push.vapid_key(config.data_dir)
    assert push.vapid_key(config.data_dir).private_numbers() == key.private_numbers()
    assert (config.data_dir / "vapid.pem").stat().st_mode & 0o777 == 0o600
    header = push.vapid_header(key, "https://fcm.googleapis.com/fcm/send/abc", config.push_contact)
    token = header.split("t=")[1].split(",")[0]
    head, claims, signature = token.split(".")
    assert json.loads(unb64url(claims))["aud"] == "https://fcm.googleapis.com"
    raw = unb64url(signature)
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    key.public_key().verify(der, f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))
    assert header.endswith("k=" + push.public_key_b64(config.data_dir))


def test_notify_user_delivers_and_forgets_gone_devices(session, config):
    user = create_user(session, "Alice")
    browser = Browser()
    push.subscribe(session, user, {"endpoint": "https://push.example/ok", "keys": {"p256dh": browser.p256dh, "auth": b64url(browser.auth)}}, "Chrome")
    push.subscribe(session, user, {"endpoint": "https://push.example/gone", "keys": {"p256dh": browser.p256dh, "auth": b64url(browser.auth)}}, "Firefox")
    received = []

    def opener(request, timeout):
        received.append(request)
        if request.full_url.endswith("gone"):
            import urllib.error
            raise urllib.error.HTTPError(request.full_url, 410, "Gone", {}, None)
        return FakeResponse(201)

    assert push.notify_user(session, config, user.id, "Titre", "Texte", "/agenda", opener) == 1
    payload = json.loads(browser.decrypt(received[0].data))
    assert payload == {"title": "Titre", "body": "Texte", "url": "/agenda"}
    assert received[0].headers["Content-encoding"] == "aes128gcm"
    assert [row.endpoint for row in session.exec(select(PushSubscription)).all()] == ["https://push.example/ok"]


def test_subscribe_rejects_bad_keys(session):
    user = create_user(session, "Alice")
    with pytest.raises(ValueError):
        push.subscribe(session, user, {"endpoint": "http://insecure", "keys": {}}, None)
    with pytest.raises(ValueError):
        push.subscribe(session, user, {"endpoint": "https://x", "keys": {"p256dh": "abc", "auth": "abc"}}, None)


def test_digest_once_a_day_after_the_hour(session, config, monkeypatch):
    user = create_user(session, "Alice")
    browser = Browser()
    push.subscribe(session, user, {"endpoint": "https://push.example/ok", "keys": {"p256dh": browser.p256dh, "auth": b64url(browser.auth)}}, None)
    monkeypatch.setattr(push, "digest", lambda session, user, today: ("2 échéances aujourd’hui", "• A"))
    calls = []
    opener = lambda request, timeout: calls.append(request) or FakeResponse(201)  # noqa: E731
    assert push.send_digests(session, config, datetime(2026, 12, 7, 7, 0), opener) == 0
    assert push.send_digests(session, config, datetime(2026, 12, 7, 8, 5), opener) == 1
    assert push.send_digests(session, config, datetime(2026, 12, 7, 9, 5), opener) == 0
    assert len(calls) == 1


def test_digest_is_empty_without_deadlines(session):
    user = create_user(session, "Alice")
    assert push.digest(session, user, date(2026, 12, 7)) is None


def test_settings_page_offers_notifications(client_for, session):
    user = create_user(session, "Alice")
    page = client_for(user).get("/settings/account")
    assert "data-push" in page.text
    assert "Activer sur cet appareil" in page.text
