"""Passkeys (WebAuthn): sign in with the phone's fingerprint or face, or a security key.

Only what the app needs: "none" attestation, ES256 and RS256 keys, discoverable credentials
and user verification. The browser does the cryptography with the device; the server checks
the challenge, the origin, the site and the signature.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import struct
import threading
import time
from datetime import datetime

from app.timeutil import utcnow

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from sqlmodel import Session, select

from app.models import Passkey, User

CHALLENGE_SECONDS = 300
RP_NAME = "Gestion immobilière"


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def unb64url(text: str) -> bytes:
    text = str(text or "")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# ------------------------------------------------------------------- CBOR


def cbor_decode(data: bytes, offset: int = 0):
    """Minimal CBOR decoder (what WebAuthn uses). Returns (value, next offset)."""
    initial = data[offset]
    major, info = initial >> 5, initial & 0x1F
    offset += 1
    if info < 24:
        length = info
    elif info in (24, 25, 26, 27):
        size = 1 << (info - 24)
        length = int.from_bytes(data[offset:offset + size], "big")
        offset += size
    else:
        raise ValueError("CBOR non pris en charge")
    if major == 0:
        return length, offset
    if major == 1:
        return -1 - length, offset
    if major in (2, 3):
        chunk = data[offset:offset + length]
        if len(chunk) != length:
            raise ValueError("CBOR tronqué")
        return (chunk if major == 2 else chunk.decode("utf-8")), offset + length
    if major == 4:
        items = []
        for _ in range(length):
            item, offset = cbor_decode(data, offset)
            items.append(item)
        return items, offset
    if major == 5:
        mapping = {}
        for _ in range(length):
            key, offset = cbor_decode(data, offset)
            mapping[key], offset = cbor_decode(data, offset)
        return mapping, offset
    if major == 7 and info in (20, 21, 22):
        return {20: False, 21: True, 22: None}[info], offset
    raise ValueError("CBOR non pris en charge")


def cose_to_public_key(cose: dict):
    if cose.get(1) == 2 and cose.get(3) == -7 and cose.get(-1) == 1:  # EC2, ES256, P-256
        x, y = cose[-2], cose[-3]
        return ec.EllipticCurvePublicNumbers(
            int.from_bytes(x, "big"), int.from_bytes(y, "big"), ec.SECP256R1()
        ).public_key()
    if cose.get(1) == 3 and cose.get(3) == -257:  # RSA, RS256
        return rsa.RSAPublicNumbers(int.from_bytes(cose[-2], "big"), int.from_bytes(cose[-1], "big")).public_key()
    raise ValueError("Type de clé non pris en charge (ES256 ou RS256 attendu).")


def _verify(public_key, signature: bytes, signed: bytes) -> None:
    if isinstance(public_key, ec.EllipticCurvePublicKey):
        public_key.verify(signature, signed, ec.ECDSA(hashes.SHA256()))
    else:
        public_key.verify(signature, signed, padding.PKCS1v15(), hashes.SHA256())


# -------------------------------------------------------------- challenges


class Challenges:
    """One-time challenges, kept in memory for five minutes."""

    def __init__(self):
        self._items: dict[str, tuple[str, int | None, float]] = {}
        self._lock = threading.Lock()

    def new(self, purpose: str, user_id: int | None = None) -> str:
        challenge = b64url(secrets.token_bytes(32))
        now = time.monotonic()
        with self._lock:
            self._items = {k: v for k, v in self._items.items() if v[2] > now}
            self._items[challenge] = (purpose, user_id, now + CHALLENGE_SECONDS)
        return challenge

    def take(self, challenge: str, purpose: str) -> tuple[bool, int | None]:
        with self._lock:
            item = self._items.pop(challenge, None)
        if item is None or item[0] != purpose or item[2] < time.monotonic():
            return False, None
        return True, item[1]


challenges = Challenges()


# ----------------------------------------------------------------- checks


def _client_data(raw: bytes, kind: str, purpose: str, origin: str) -> int | None:
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise ValueError("Réponse du navigateur illisible.") from exc
    if data.get("type") != kind:
        raise ValueError("Réponse du navigateur inattendue.")
    if data.get("origin") != origin:
        raise ValueError("Adresse du site inattendue : ouvrez l’application avec son adresse habituelle.")
    ok, user_id = challenges.take(str(data.get("challenge", "")), purpose)
    if not ok:
        raise ValueError("Demande expirée : réessayez.")
    return user_id


def _auth_data(auth_data: bytes, rp_id: str) -> tuple[int, int]:
    if len(auth_data) < 37 or auth_data[:32] != hashlib.sha256(rp_id.encode()).digest():
        raise ValueError("Clé d’accès créée pour un autre site.")
    flags = auth_data[32]
    if not flags & 0x01 or not flags & 0x04:  # user present and verified
        raise ValueError("Vérification de l’utilisateur manquante (empreinte, visage ou code).")
    (count,) = struct.unpack(">I", auth_data[33:37])
    return flags, count


def creation_options(session: Session, user: User, rp_id: str) -> dict:
    existing = session.exec(select(Passkey.credential_id).where(Passkey.user_id == user.id)).all()
    return {
        "challenge": challenges.new("register", user.id),
        "rp": {"id": rp_id, "name": RP_NAME},
        "user": {"id": b64url(str(user.id).encode()), "name": user.name, "displayName": user.name},
        "pubKeyCredParams": [{"type": "public-key", "alg": -7}, {"type": "public-key", "alg": -257}],
        "authenticatorSelection": {"residentKey": "required", "userVerification": "required"},
        "excludeCredentials": [{"type": "public-key", "id": cid} for cid in existing],
        "attestation": "none",
        "timeout": CHALLENGE_SECONDS * 1000,
    }


def register(session: Session, user: User, payload: dict, rp_id: str, origin: str) -> Passkey:
    owner = _client_data(unb64url(payload.get("clientDataJSON")), "webauthn.create", "register", origin)
    if owner != user.id:
        raise ValueError("Demande expirée : réessayez.")
    attestation, _ = cbor_decode(unb64url(payload.get("attestationObject")))
    auth_data = attestation.get("authData") if isinstance(attestation, dict) else None
    if not isinstance(auth_data, bytes):
        raise ValueError("Réponse du navigateur illisible.")
    flags, count = _auth_data(auth_data, rp_id)
    if not flags & 0x40:
        raise ValueError("La clé d’accès n’a pas été créée.")
    (length,) = struct.unpack(">H", auth_data[53:55])
    credential_id = auth_data[55:55 + length]
    cose, _ = cbor_decode(auth_data, 55 + length)
    public_key = cose_to_public_key(cose)
    pem = public_key.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()
    name = (str(payload.get("name") or "").strip() or "Clé d’accès")[:100]
    passkey = Passkey(user_id=user.id, credential_id=b64url(credential_id), public_key=pem,
                      sign_count=count, name=name)
    session.add(passkey)
    session.commit()
    return passkey


def request_options(rp_id: str) -> dict:
    return {
        "challenge": challenges.new("login"),
        "rpId": rp_id,
        "userVerification": "required",
        "allowCredentials": [],
        "timeout": CHALLENGE_SECONDS * 1000,
    }


def authenticate(session: Session, payload: dict, rp_id: str, origin: str) -> User:
    passkey = session.exec(select(Passkey).where(Passkey.credential_id == str(payload.get("id", "")))).first()
    client_data = unb64url(payload.get("clientDataJSON"))
    _client_data(client_data, "webauthn.get", "login", origin)
    if passkey is None:
        raise ValueError("Clé d’accès inconnue : elle a peut-être été supprimée.")
    auth_data = unb64url(payload.get("authenticatorData"))
    _, count = _auth_data(auth_data, rp_id)
    public_key = serialization.load_pem_public_key(passkey.public_key.encode())
    try:
        _verify(public_key, unb64url(payload.get("signature")), auth_data + hashlib.sha256(client_data).digest())
    except InvalidSignature as exc:
        raise ValueError("Signature de la clé d’accès invalide.") from exc
    if count and passkey.sign_count and count <= passkey.sign_count:
        raise ValueError("Clé d’accès peut-être copiée : connexion refusée.")
    user = session.get(User, passkey.user_id)
    if user is None or not user.password_hash:
        raise ValueError("Ce compte n’a pas de connexion activée.")
    passkey.sign_count = count
    passkey.last_used_at = utcnow()
    session.add(passkey)
    session.commit()
    return user


def list_passkeys(session: Session, user_id: int) -> list[Passkey]:
    return list(session.exec(select(Passkey).where(Passkey.user_id == user_id).order_by(Passkey.created_at)).all())


def delete_passkey(session: Session, user_id: int, passkey_id: int) -> None:
    passkey = session.get(Passkey, passkey_id)
    if passkey is not None and passkey.user_id == user_id:
        session.delete(passkey)
        session.commit()
