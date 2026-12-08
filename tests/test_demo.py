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
        runpy.run_module("scripts.demo_seed", run_name="__main__")
        from sqlmodel import Session
        from app.db import engine
        from app.main import app
        from app.services import demo
        from scripts.demo_seed import Client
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
