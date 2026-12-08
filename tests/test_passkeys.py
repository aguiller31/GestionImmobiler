import hashlib
import json
import struct

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from app.models import Passkey, User
from app.services import auth, passkeys
from app.services.passkeys import b64url, unb64url
from sqlmodel import select

PASSWORD = "correct horse battery"
ORIGIN = "http://testserver"
RP_ID = "testserver"


def cbor(value) -> bytes:
    def head(major, length):
        if length < 24:
            return bytes([major << 5 | length])
        for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
            if length < 1 << (8 * size):
                return bytes([major << 5 | info]) + length.to_bytes(size, "big")

    if value is None:
        return b"\xf6"
    if isinstance(value, bool):
        return bytes([0xF5 if value else 0xF4])
    if isinstance(value, int):
        return head(0, value) if value >= 0 else head(1, -1 - value)
    if isinstance(value, bytes):
        return head(2, len(value)) + value
    if isinstance(value, str):
        return head(3, len(value.encode())) + value.encode()
    if isinstance(value, list):
        return head(4, len(value)) + b"".join(cbor(v) for v in value)
    return head(5, len(value)) + b"".join(cbor(k) + cbor(v) for k, v in value.items())


class FakeDevice:
    """A phone holding one ES256 passkey."""

    def __init__(self, rp_id=RP_ID, origin=ORIGIN):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = b"credential-123"
        self.rp_id, self.origin, self.count = rp_id, origin, 0

    def _auth_data(self, flags, extra=b""):
        self.count += 1
        return hashlib.sha256(self.rp_id.encode()).digest() + bytes([flags]) + struct.pack(">I", self.count) + extra

    def create(self, options):
        numbers = self.key.public_key().public_numbers()
        cose = {1: 2, 3: -7, -1: 1, -2: numbers.x.to_bytes(32, "big"), -3: numbers.y.to_bytes(32, "big")}
        attested = bytes(16) + struct.pack(">H", len(self.credential_id)) + self.credential_id + cbor(cose)
        client = json.dumps({"type": "webauthn.create", "challenge": options["challenge"], "origin": self.origin}).encode()
        attestation = cbor({"fmt": "none", "attStmt": {}, "authData": self._auth_data(0x45, attested)})
        return {"clientDataJSON": b64url(client), "attestationObject": b64url(attestation), "name": "Mon téléphone"}

    def get(self, options, flags=0x05):
        client = json.dumps({"type": "webauthn.get", "challenge": options["challenge"], "origin": self.origin}).encode()
        auth_data = self._auth_data(flags)
        signature = self.key.sign(auth_data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return {
            "id": b64url(self.credential_id), "clientDataJSON": b64url(client),
            "authenticatorData": b64url(auth_data), "signature": b64url(signature), "next": "/finances",
        }


@pytest.fixture(autouse=True)
def fresh_limiter():
    auth.login_limiter.reset("testclient")
    yield
    auth.login_limiter.reset("testclient")


@pytest.fixture
def alice(session):
    user = User(name="Alice")
    session.add(user)
    session.commit()
    auth.set_password(session, user, PASSWORD, PASSWORD)
    return user


def _signed_in(client_for, alice):
    client = client_for()
    client.post("/login", data={"user_id": alice.id, "password": PASSWORD})
    return client


def test_base64url_round_trip():
    assert unb64url(b64url(b"\x00\xff\xfe")) == b"\x00\xff\xfe"


def test_add_a_passkey_then_sign_in_with_it(client_for, alice, session):
    device = FakeDevice()
    client = _signed_in(client_for, alice)
    options = client.post("/settings/security/passkeys/options").json()
    assert options["rp"]["id"] == RP_ID
    added = client.post("/settings/security/passkeys", json=device.create(options))
    assert added.status_code == 200, added.text
    stored = session.exec(select(Passkey)).one()
    assert stored.name == "Mon téléphone"
    assert "Mon téléphone" in client.get("/settings/security").text

    other = client_for()
    assert "clé d’accès" in other.get("/login").text
    login = other.post("/login/passkey", json=device.get(other.post("/login/passkey/options").json()))
    assert login.status_code == 200, login.text
    assert login.json()["redirect"] == "/finances"
    assert other.get("/finances").status_code == 200
    session.refresh(stored)
    assert stored.last_used_at is not None

    # A challenge works only once.
    replay_options = other.post("/login/passkey/options").json()
    first = device.get(replay_options)
    assert other.post("/login/passkey", json=first).status_code == 200
    assert other.post("/login/passkey", json=first).status_code == 400


def test_passkey_refuses_wrong_origin_signature_or_missing_verification(client_for, alice, session):
    device = FakeDevice()
    client = _signed_in(client_for, alice)
    client.post("/settings/security/passkeys", json=device.create(client.post("/settings/security/passkeys/options").json()))
    other = client_for()

    phishing = FakeDevice(origin="https://evil.example")
    phishing.key, phishing.count = device.key, device.count
    response = other.post("/login/passkey", json=phishing.get(other.post("/login/passkey/options").json()))
    assert response.status_code == 400
    assert "Adresse" in response.json()["error"]

    not_verified = other.post("/login/passkey", json=device.get(other.post("/login/passkey/options").json(), flags=0x01))
    assert not_verified.status_code == 400

    forged = device.get(other.post("/login/passkey/options").json())
    forged["signature"] = b64url(ec.generate_private_key(ec.SECP256R1()).sign(b"x", ec.ECDSA(hashes.SHA256())))
    assert other.post("/login/passkey", json=forged).status_code == 400
    assert other.get("/", follow_redirects=False).status_code == 303


def test_passkey_can_be_deleted(client_for, alice, session):
    device = FakeDevice()
    client = _signed_in(client_for, alice)
    client.post("/settings/security/passkeys", json=device.create(client.post("/settings/security/passkeys/options").json()))
    passkey = session.exec(select(Passkey)).one()
    client.post(f"/settings/security/passkeys/{passkey.id}/delete")
    assert len(session.exec(select(Passkey)).all()) == 0
    other = client_for()
    response = other.post("/login/passkey", json=device.get(other.post("/login/passkey/options").json()))
    assert response.status_code == 400


def test_cbor_decoder_handles_nested_values():
    value = {"a": [1, -2, b"\x01", True, None], 3: {"x": "é"}}
    assert passkeys.cbor_decode(cbor(value))[0] == value
