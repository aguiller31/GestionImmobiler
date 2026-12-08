import pytest

from app.models import User, UserSession
from app.services import auth
from scripts.reset_password import reset_password
from sqlmodel import select

PASSWORD = "correct horse battery"


@pytest.fixture(autouse=True)
def fresh_limiter():
    auth.login_limiter.reset("testclient")
    yield
    auth.login_limiter.reset("testclient")


@pytest.fixture
def users(session):
    alice, bob = User(name="Alice"), User(name="Bob")
    session.add_all([alice, bob])
    session.commit()
    return alice, bob


def test_password_hash_round_trip():
    stored = auth.hash_password(PASSWORD)
    assert stored.startswith("scrypt$")
    assert auth.check_password(PASSWORD, stored)
    assert not auth.check_password("wrong password", stored)
    assert not auth.check_password(PASSWORD, None)
    assert not auth.check_password(PASSWORD, "garbage")


def test_new_password_rules():
    with pytest.raises(ValueError):
        auth.validate_new_password("short", "short")
    with pytest.raises(ValueError):
        auth.validate_new_password(PASSWORD, PASSWORD + "x")
    auth.validate_new_password(PASSWORD, PASSWORD)


def test_totp_matches_rfc_6238_vector():
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # "12345678901234567890"
    assert auth.totp_code(secret, at=59) == "287082"
    assert auth.totp_code(secret, at=1111111109) == "081804"
    assert auth.check_totp(secret, "287 082", at=59)
    assert auth.check_totp(secret, auth.totp_code(secret, at=1000), at=1030)  # clock drift
    assert not auth.check_totp(secret, "000000", at=59)
    assert len(auth.new_totp_secret()) == 32


def test_without_passwords_nothing_changes(client_for, users):
    alice, _ = users
    client = client_for(alice)
    assert client.get("/", follow_redirects=False).status_code == 200
    assert client.get("/login", follow_redirects=False).headers["location"] == "/"


def _first_password(client):
    return client.post(
        "/settings/security/password",
        data={"password": PASSWORD, "confirm": PASSWORD},
        follow_redirects=False,
    )


def test_first_password_signs_this_browser_in_and_locks_others(client_for, users, session):
    alice, bob = users
    client = client_for(alice)
    response = _first_password(client)
    assert response.status_code == 303
    assert auth.SESSION_COOKIE in response.cookies
    page = client.get("/settings/security")
    assert page.status_code == 200
    assert "Se déconnecter" in page.text
    assert "cet appareil" in page.text

    # Another browser, even claiming to be Alice or Bob, must sign in.
    stranger = client_for(bob)
    redirect = stranger.get("/finances", follow_redirects=False)
    assert redirect.status_code == 303
    assert redirect.headers["location"] == "/login?next=%2Ffinances"
    assert stranger.post("/users/select", data={"user_id": alice.id}, follow_redirects=False).status_code == 401
    assert stranger.get("/health").status_code == 200
    assert stranger.get("/login").status_code == 200


def test_session_cookie_overrides_a_forged_user_cookie(client_for, users, session):
    alice, bob = users
    client = client_for(alice)
    _first_password(client)
    client.cookies.set("current_user_id", str(bob.id))
    page = client.get("/settings/security")
    assert "Alice" in page.text
    assert "Choisir mon mot de passe" not in page.text  # Alice's page, not Bob's


def test_login_logout_and_rate_limit(client_for, users, session):
    alice, _ = users
    auth.set_password(session, alice, PASSWORD, PASSWORD)
    client = client_for()
    bad = client.post("/login", data={"user_id": alice.id, "password": "nope nope nope"})
    assert bad.status_code == 400
    assert "incorrect" in bad.text
    good = client.post(
        "/login", data={"user_id": alice.id, "password": PASSWORD, "next": "/finances"},
        follow_redirects=False,
    )
    assert good.status_code == 303
    assert good.headers["location"] == "/finances"
    assert client.get("/finances").status_code == 200

    client.post("/logout")
    assert client.get("/finances", follow_redirects=False).status_code == 303

    for _ in range(5):
        client.post("/login", data={"user_id": alice.id, "password": "nope nope nope"})
    blocked = client.post("/login", data={"user_id": alice.id, "password": PASSWORD})
    assert blocked.status_code == 429


def test_login_refuses_external_next(client_for, users, session):
    alice, _ = users
    auth.set_password(session, alice, PASSWORD, PASSWORD)
    response = client_for().post(
        "/login", data={"user_id": alice.id, "password": PASSWORD, "next": "//evil.example"},
        follow_redirects=False,
    )
    assert response.headers["location"] == "/"


def test_authenticator_code_is_required_once_enabled(client_for, users, session):
    alice, _ = users
    client = client_for(alice)
    _first_password(client)
    start = client.post("/settings/security/totp/start")
    secret = start.text.split('name="secret" value="')[1].split('"')[0]
    assert client.post("/settings/security/totp/enable", data={"secret": secret, "code": "000000"}).status_code in (400, 200)
    enabled = client.post(
        "/settings/security/totp/enable", data={"secret": secret, "code": auth.totp_code(secret)},
        follow_redirects=False,
    )
    assert enabled.status_code == 303
    session.refresh(alice)
    assert alice.totp_secret == secret

    other = client_for()
    without = other.post("/login", data={"user_id": alice.id, "password": PASSWORD})
    assert without.status_code == 400
    assert "Code" in without.text
    withcode = other.post(
        "/login", data={"user_id": alice.id, "password": PASSWORD, "code": auth.totp_code(secret)},
        follow_redirects=False,
    )
    assert withcode.status_code == 303


def test_devices_can_be_signed_out(client_for, users, session):
    alice, _ = users
    first = client_for(alice)
    _first_password(first)
    second = client_for()
    second.post("/login", data={"user_id": alice.id, "password": PASSWORD})
    assert len(auth.list_sessions(session, alice.id)) == 2
    first.post("/settings/security/sessions/revoke-others")
    assert len(auth.list_sessions(session, alice.id)) == 1
    assert second.get("/", follow_redirects=False).status_code == 303
    assert first.get("/").status_code == 200


def test_signed_in_user_gives_a_first_password_to_another(client_for, users, session):
    alice, bob = users
    client = client_for(alice)
    _first_password(client)
    assert "Utilisateurs sans mot de passe" in client.get("/settings/security").text
    response = client.post(
        f"/settings/security/users/{bob.id}/password",
        data={"password": PASSWORD, "confirm": PASSWORD}, follow_redirects=False,
    )
    assert response.status_code == 303
    session.refresh(bob)
    assert auth.check_password(PASSWORD, bob.password_hash)
    # Bob's password can only be changed by Bob now.
    again = client.post(f"/settings/security/users/{bob.id}/password", data={"password": "x", "confirm": "x"})
    assert again.status_code == 404


def test_reset_password_script_turns_sign_in_off(session, users):
    alice, _ = users
    auth.set_password(session, alice, PASSWORD, PASSWORD)
    auth.open_session(session, alice, "test")
    reset_password(session, "Alice")
    assert not auth.sign_in_enabled(session)
    assert len(session.exec(select(UserSession)).all()) == 0
    with pytest.raises(ValueError):
        reset_password(session, "Nobody")
