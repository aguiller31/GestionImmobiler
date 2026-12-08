from datetime import date, datetime
from types import SimpleNamespace

import pytest

from app.models import Tenant
from app.services import agenda, digest, mailer
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user


@pytest.fixture
def config(tmp_path):
    return SimpleNamespace(data_dir=tmp_path, notify_hour=8)


def _home(session, user):
    values = parse_property_form({"kind": "apartment", "name": "Studio Fictif", "address": "1 rue Imaginaire, 31000 Toulouse"},
                                 user, session)
    return create_property(session, user.id, values)


def test_weekly_summary_lists_unpaid_rents_late_and_coming_deadlines(session):
    user = create_user(session, "Alice")
    assert digest.weekly(session, user, date(2026, 12, 7)) is None  # nothing to say
    home = _home(session, user)
    session.add(Tenant(property_id=home.id, name="Camille Fictive", rent_cents=50000, charges_cents=5000,
                       deposit_cents=50000, lease_start=date(2026, 1, 1), rent_due_day=5,
                       rent_tracking_since=date(2026, 11, 1)))
    session.commit()
    agenda.add_task(session, home.id, user.id, {"title": "Relancer le syndic", "due_date": date(2026, 12, 1)})
    agenda.add_task(session, home.id, user.id, {"title": "Ramoner", "due_date": date(2026, 12, 10)})
    agenda.add_task(session, home.id, user.id, {"title": "Plus tard", "due_date": date(2027, 1, 20)})
    subject, body = digest.weekly(session, user, date(2026, 12, 7))
    assert subject.startswith("Récapitulatif de la semaine : 2 loyers non reçus")
    assert "Camille Fictive, novembre 2026" in body and "Camille Fictive, décembre 2026" in body
    assert "Relancer le syndic" in body.split("Échéances en retard")[1].split("Cette semaine")[0]
    assert "10/12 — Ramoner" in body and "Plus tard" not in body
    assert "1 100,00 € en tout" in body


def test_weekly_summary_goes_on_monday_once_to_users_who_asked(session, config, monkeypatch):
    alice, bob = create_user(session, "Alice"), create_user(session, "Bob")
    alice.weekly_digest, alice.email = True, "alice@example.com"
    bob.email = "bob@example.com"  # did not ask
    session.add_all([alice, bob])
    session.commit()
    monkeypatch.setattr(digest, "weekly", lambda session, user, today: ("Récapitulatif", "• A"))
    sent = []
    monkeypatch.setattr(mailer, "send_as_user", lambda session, user, to, subject, body, **kw: sent.append((user.name, to)))
    assert digest.send_weekly(session, config, datetime(2026, 12, 8, 9, 0)) == 0  # a Tuesday
    assert digest.send_weekly(session, config, datetime(2026, 12, 7, 7, 0)) == 0  # before the hour
    assert digest.send_weekly(session, config, datetime(2026, 12, 7, 8, 5)) == 1
    assert digest.send_weekly(session, config, datetime(2026, 12, 7, 10, 5)) == 0  # once
    assert sent == [("Alice", ["alice@example.com"])]


def test_weekly_summary_setting_and_send_now(session, client_for, monkeypatch):
    user = create_user(session, "Alice")
    client = client_for(user)
    assert "Recevoir chaque lundi par e-mail" in client.get("/settings/account").text
    response = client.post("/settings/account/digest", data={"weekly_digest": ["0", "1"]}, follow_redirects=False)
    assert response.headers["location"] == "/settings/account?digest=noemail#notifications"
    session.refresh(user)
    assert user.weekly_digest is False
    user.email = "alice@example.com"
    session.add(user)
    session.commit()
    client.post("/settings/account/digest", data={"weekly_digest": ["0", "1"]})
    session.refresh(user)
    assert user.weekly_digest is True
    monkeypatch.setattr(digest, "weekly", lambda session, user, today: None)
    response = client.post("/settings/account/digest", data={"action": "send"}, follow_redirects=False)
    assert "digest=empty" in response.headers["location"]
    monkeypatch.setattr(digest, "weekly", lambda session, user, today: ("S", "B"))
    response = client.post("/settings/account/digest", data={"action": "send"}, follow_redirects=False)
    assert "digest=error" in response.headers["location"] and "compte" in response.headers["location"]  # no mailbox
