"""Demo mode: fictitious data built without test dependencies, nothing leaves the server,
a guided tour whose every step opens, and « Réinitialiser » restores the pristine copy."""

import sqlite3
import subprocess
import sys
import textwrap
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import settings
from app.models import CalendarAccount, MailAccount, User
from app.services import api, auth, demo, mail_imap, mailer, push, updates
from app.services.calendar_sync import CalDavError, Client

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def demo_on(monkeypatch):
    config = replace(settings, demo_mode=True)
    monkeypatch.setattr(demo, "settings", config)
    yield config


def test_demo_pages_do_not_exist_outside_demo_mode(session, client_for):
    user = User(name="Alice")
    session.add(user)
    session.commit()
    client = client_for(user)
    assert client.get("/demo").status_code == 404
    assert client.post("/demo/reset").status_code == 404
    assert client.get("/demo/releve-exemple.csv").status_code == 404
    assert "demo-strip" not in client.get("/").text


def test_demo_mode_sends_nothing_and_keeps_passwords(session, demo_on):
    user = User(name="Alice")
    session.add(user)
    session.commit()
    account = MailAccount(user_id=user.id, label="Perso", username="alice@gmail.com", app_password="abcd")
    session.add(account)
    session.commit()

    def refuse(*_args, **_kwargs):
        raise AssertionError("no network in demo mode")

    with pytest.raises(ValueError, match="Mode démo"):
        mailer.send_as_user(session, user, ["bob@example.org"], "Objet", "Texte", smtp_factory=refuse)
    with pytest.raises(ValueError, match="Mode démo"):
        mailer.save_draft_as_user(session, user, ["bob@example.org"], "Objet", "Texte", imap_factory=refuse)
    with pytest.raises(mail_imap.MailError, match="Mode démo"):
        mail_imap.open_mailbox(account, 5, imap_factory=refuse)
    calendar = CalendarAccount(user_id=user.id, server_url="https://cloud.example.fr", username="alice", app_password="x")
    with pytest.raises(CalDavError, match="Mode démo"):
        Client(calendar, transport=refuse).calendars()
    assert push.send(demo_on, SimpleNamespace(endpoint="https://push.example", p256dh="", auth=""), "t", "b",
                     opener=refuse) == 0
    assert api.deliver([(1, "https://hook.example", "secret")], "test", {}) == ["Non envoyé (mode démo)"]
    assert updates.available(demo_on, session, user, True) == demo.NO_UPDATE
    with pytest.raises(ValueError, match="Mode démo"):
        auth.set_password(session, user, "correct horse battery", "correct horse battery")
    assert user.password_hash is None


def test_restore_puts_back_the_pristine_copy(tmp_path):
    data, pristine = tmp_path / "data", tmp_path / "data.pristine"
    for folder, value in ((pristine, "origine"), (data, "modifié")):
        (folder / "library").mkdir(parents=True)
        with sqlite3.connect(folder / "app.db") as conn:
            conn.execute("create table t (v text)")
            conn.execute("insert into t values (?)", (value,))
        (folder / "library" / "facture.pdf").write_text(value, encoding="utf-8")
    (data / "library" / "ajout.pdf").write_text("ajouté par un visiteur", encoding="utf-8")
    config = SimpleNamespace(data_dir=data, demo_mode=True, fts_enabled=False)

    assert demo.restore(config) is True
    with sqlite3.connect(data / "app.db") as conn:
        assert conn.execute("select v from t").fetchall() == [("origine",)]
    assert (data / "library" / "facture.pdf").read_text(encoding="utf-8") == "origine"
    assert not (data / "library" / "ajout.pdf").exists()
    assert demo.restore(SimpleNamespace(data_dir=tmp_path / "ailleurs", demo_mode=True)) is False
    assert demo.restore(SimpleNamespace(data_dir=data, demo_mode=False)) is False


def test_demo_banner_tour_page_and_sample_statement(session, client_for, demo_on):
    user = User(name="Claire")
    session.add(user)
    session.commit()
    client = client_for(user)
    home = client.get("/").text
    assert "demo-strip" in home and "/static/js/demo.js" in home
    page = client.get("/demo")
    assert page.status_code == 200
    assert "Commencer la visite" in page.text and 'id="demo-steps"' in page.text
    statement = client.get("/demo/releve-exemple.csv")
    assert statement.status_code == 200 and statement.text.startswith("Date;Libellé;Montant")
    assert client.post("/demo/reset").status_code == 409  # no pristine copy next to the test data
    assert client.post("/settings/notifications/test").json()["error"] == demo.OFFLINE


def test_seed_runs_without_httpx_and_every_tour_step_opens(tmp_path):
    """The seed needs no test dependency (httpx is not on the Pi); the tour finds every page."""
    script = textwrap.dedent("""
        import runpy, sys
        sys.modules["httpx"] = None  # as on the Raspberry Pi
        runpy.run_module("app.demo_seed", run_name="__main__")
        from sqlmodel import Session
        from app.db import engine
        from app.main import app
        from app.services import demo
        from app.demo_seed import Client
        with Session(engine) as session:
            chapters = demo.tour(session)
        steps = [step for chapter in chapters for step in chapter["steps"]]
        assert len(steps) >= 25, len(steps)
        with Client(app) as client:
            client.cookies.set("current_user_id", "1")
            for step in steps:
                status = client.get(step["href"]).status_code
                assert status == 200, (step["href"], status)
            assert "chauffe-eau" in client.get("/search?query=chauffe-eau").text.lower()
        print("STEPS", len(steps))
    """)
    env = {"PATH": "/usr/bin:/bin", "APP_DATA_DIR": str(tmp_path / "data"), "DEMO_MODE": "1"}
    result = subprocess.run([sys.executable, "-c", script], cwd=ROOT, env=env, capture_output=True, text=True,
                            timeout=300)
    assert result.returncode == 0, result.stderr[-3000:]
    assert "STEPS" in result.stdout


# ---------------------------------------------------------------- the demo offered on the sign-in page
@pytest.fixture
def host_on(monkeypatch, tmp_path):
    from app.services import demo_host

    config = replace(settings, demo_enabled=True, demo_mode=False, demo_dir=tmp_path / "demo")
    monkeypatch.setattr(demo_host, "settings", config)
    yield demo_host


def _signed_in_setup(session) -> User:
    user = User(name="Alice", password_hash=auth.hash_password("motdepasse-solide"))
    session.add(user)
    session.commit()
    return user


def test_sign_in_page_offers_the_demo_only_when_enabled(session, client_for, host_on, monkeypatch):
    _signed_in_setup(session)
    client = client_for()
    page = client.get("/login")
    assert "Découvrir la démo" in page.text and 'href="/demo/essayer"' in page.text

    monkeypatch.setattr(host_on, "settings", replace(host_on.settings, demo_enabled=False))
    assert "Découvrir la démo" not in client.get("/login").text
    assert client.get("/demo/essayer", follow_redirects=False).status_code == 404


def test_try_waits_while_preparing_then_enters_the_demo(session, client_for, host_on, monkeypatch):
    _signed_in_setup(session)
    client = client_for()
    monkeypatch.setattr(host_on, "ensure_started", lambda config=None: "seeding")
    waiting = client.get("/demo/essayer", follow_redirects=False)
    assert waiting.status_code == 200 and "Préparation de la démo" in waiting.text
    assert 'http-equiv="refresh"' in waiting.text and "demo_visit" not in waiting.headers.get("set-cookie", "")

    monkeypatch.setattr(host_on, "ensure_started", lambda config=None: "error")
    monkeypatch.setattr(host_on, "error_message", lambda: "La démo n’a pas pu démarrer.")
    assert client.get("/demo/essayer", follow_redirects=False).status_code == 503

    monkeypatch.setattr(host_on, "ensure_started", lambda config=None: "ready")
    entered = client.get("/demo/essayer?suite=/agenda%3Fx%3D1", follow_redirects=False)
    assert entered.status_code == 303 and entered.headers["location"] == "/agenda?x=1"
    cookies = entered.headers.get_list("set-cookie")
    assert any(c.startswith("demo_visit=1") for c in cookies)
    assert any(c.startswith("demo__current_user_id=1") for c in cookies)
    # Never redirected off the site.
    client.cookies.clear()
    assert client.get("/demo/essayer?suite=//evil.example", follow_redirects=False).headers["location"] == "/demo"


def test_leaving_the_demo_forgets_every_demo_cookie(session, client_for, host_on):
    _signed_in_setup(session)
    client = client_for()
    client.cookies.set("demo_visit", "1")
    client.cookies.set("demo__current_user_id", "3")
    client.cookies.set("demo__csrf", "x")
    response = client.get("/demo/quitter", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/login"
    cleared = {c.split("=", 1)[0] for c in response.headers.get_list("set-cookie") if "Max-Age=0" in c}
    assert {"demo_visit", "demo__current_user_id", "demo__csrf"} <= cleared


def test_proxy_isolates_cookies_and_restarts_a_stopped_demo(session, client_for, host_on, monkeypatch):
    """A visiting browser reaches the demo server: only demo__ cookies go there, its cookies come
    back prefixed, bodies pass both ways; the real session never reaches it."""
    import json
    import threading

    import uvicorn

    async def upstream(scope, receive, send):
        if scope["type"] != "http":
            return
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        headers = {k.decode(): v.decode() for k, v in scope["headers"]}
        payload = json.dumps({"path": scope["path"], "query": scope["query_string"].decode(),
                              "method": scope["method"], "cookie": headers.get("cookie", ""),
                              "embedded": headers.get("x-demo-embedded"), "body": body.decode()}).encode()
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"application/json"),
                                (b"set-cookie", b"current_user_id=2; Path=/; HttpOnly")]})
        await send({"type": "http.response.body", "body": payload})

    port = host_on._free_port()
    server = uvicorn.Server(uvicorn.Config(upstream, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            import time
            time.sleep(0.05)
        monkeypatch.setattr(host_on, "running_port", lambda: port)
        user = _signed_in_setup(session)
        client = client_for(user)
        client.cookies.set("session", "real-secret")
        client.cookies.set("demo_visit", "1")
        client.cookies.set("demo__current_user_id", "1")

        seen = client.get("/biens?q=chauffe-eau").json()
        assert seen["path"] == "/biens" and seen["query"] == "q=chauffe-eau" and seen["embedded"] == "1"
        assert seen["cookie"] == "current_user_id=1"
        assert "real-secret" not in seen["cookie"]

        posted = client.post("/contacts", content=b"name=Bob", follow_redirects=False)
        assert posted.json()["body"] == "name=Bob" and posted.json()["method"] == "POST"
        assert any(c.startswith("demo__current_user_id=2") for c in posted.headers.get_list("set-cookie"))

        # The demo stopped after a quiet while: a page brings the visitor back through the start page.
        monkeypatch.setattr(host_on, "running_port", lambda: None)
        stopped = client.get("/agenda?x=1", follow_redirects=False)
        assert stopped.status_code == 303
        assert stopped.headers["location"] == "/demo/essayer?suite=%2Fagenda%3Fx%3D1"
        assert client.post("/contacts", follow_redirects=False).status_code == 503
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_demo_process_gets_only_whitelisted_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("SMTP_PASSWORD", "secret")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "secret")
    monkeypatch.setenv("LANG", "fr_FR.UTF-8")
    env = demo.demo_env(tmp_path / "data")
    assert "SMTP_PASSWORD" not in env and "GMAIL_APP_PASSWORD" not in env
    assert env["LANG"] == "fr_FR.UTF-8" and env["DEMO_MODE"] == "1" and env["DEMO_ENABLED"] == "0"
    assert env["APP_DATA_DIR"] == str(tmp_path / "data")
    assert demo.needs_seed(tmp_path)


def test_demo_host_builds_starts_and_restarts_from_the_original_data(host_on):
    """Real run: the data is built in the background, the demo server starts and answers, and
    a start after a stop begins again from the original data."""
    import time

    path = host_on.root()
    try:
        states = []
        deadline = time.monotonic() + 240
        while time.monotonic() < deadline:
            states.append(host_on.ensure_started())
            if states[-1] in ("ready", "error"):
                break
            time.sleep(0.5)
        assert states[0] == "seeding" and states[-1] == "ready", (states[-1], host_on.error_message())
        assert (path / "data.pristine" / "app.db").is_file() and not host_on.demo.needs_seed(path)
        assert host_on._healthy(host_on.running_port())

        (path / "data" / "left-by-a-visitor.txt").write_text("x", encoding="utf-8")
        host_on.stop()
        assert host_on.running_port() is None
        assert host_on.ensure_started() == "starting"
        assert not (path / "data" / "left-by-a-visitor.txt").exists()
    finally:
        host_on.stop()
