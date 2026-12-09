"""Agenda reminders about candidates: answer them after a few days, and send a refusal to the
others once one is retained (fictitious people)."""

from datetime import date, datetime, timedelta

import pytest
from sqlmodel import select

from app.models import Candidate, Letter
from app.services import agenda
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user

TODAY = date(2026, 12, 9)


def _at(day: date, hour: int = 10) -> datetime:
    return datetime.combine(day, datetime.min.time()).replace(hour=hour)


@pytest.fixture
def owner(session):
    return create_user(session, "Bailleur Fictif")


@pytest.fixture
def flat(session, owner):
    return create_property(session, owner.id, parse_property_form(
        {"kind": "apartment", "name": "Studio test", "address": "1 rue Imaginaire, 31000 Toulouse"}, owner, session))


def _candidate(session, flat, name, created: date, status="new", visit_at=None, updated: date | None = None):
    candidate = Candidate(property_id=flat.id, name=name, status=status, visit_at=visit_at,
                          created_at=_at(created), updated_at=_at(updated or created))
    session.add(candidate)
    session.commit()
    return candidate


def _reminders(session, flat, reply_days=7):
    return {item["uid"]: item for item in agenda.upcoming(session, [flat], TODAY, horizon_days=30, reply_days=reply_days)
            if item["kind"] in ("candidate_reply", "candidate_refusal")}


def test_a_reminder_to_answer_a_candidate_after_some_days(session, owner, flat, client_for):
    late = _candidate(session, flat, "Hugo Martin", TODAY - timedelta(days=10))
    fresh = _candidate(session, flat, "Inès Garnier", TODAY - timedelta(days=2))
    visited = _candidate(session, flat, "Jules Roux", TODAY - timedelta(days=20), status="visit",
                         visit_at=_at(TODAY - timedelta(days=1)))
    planned = _candidate(session, flat, "Lina Morel", TODAY - timedelta(days=20), status="visit",
                         visit_at=_at(TODAY + timedelta(days=40)))
    written = _candidate(session, flat, "Malo Perrin", TODAY - timedelta(days=20))
    session.add(Letter(owner_id=owner.id, kind="received", title="Pièces reçues", candidate_id=written.id,
                       status="sent", sent_on=TODAY - timedelta(days=3)))
    _candidate(session, flat, "Noé Blanc", TODAY - timedelta(days=30), status="refused")
    session.commit()

    items = _reminders(session, flat)
    by_name = {item["title"]: item for item in items.values()}
    assert by_name["Répondre à Hugo Martin"]["date"] == TODAY - timedelta(days=3)
    assert by_name["Répondre à Hugo Martin"]["overdue"] is True
    assert by_name["Répondre à Inès Garnier"]["date"] == TODAY + timedelta(days=5)
    assert by_name["Répondre à Jules Roux"]["date"] == TODAY + timedelta(days=6)  # counted from the visit
    assert by_name["Répondre à Malo Perrin"]["date"] == TODAY + timedelta(days=4)  # from the last letter sent
    assert "Répondre à Lina Morel" not in by_name  # a visit is planned
    assert "Répondre à Noé Blanc" not in by_name  # refused
    assert by_name["Répondre à Hugo Martin"]["url"] == f"/properties/{flat.id}/candidates#candidate-{late.id}"
    assert {item["title"] for item in _reminders(session, flat, reply_days=3).values()} >= {"Répondre à Inès Garnier"}
    assert _reminders(session, flat, reply_days=0) == {}
    assert fresh.id and visited.id and planned.id

    # Each user sets the delay on the candidates page; the agenda follows it.
    client = client_for(owner)
    page = client.get(f"/properties/{flat.id}/candidates").text
    assert 'action="/properties/%d/candidates/reply-days"' % flat.id in page and 'value="7"' in page
    response = client.post(f"/properties/{flat.id}/candidates/reply-days", data={"days": "3"}, follow_redirects=False)
    assert response.status_code == 303
    session.refresh(owner)
    assert owner.candidate_reply_days == 3 and agenda.reply_days(owner) == 3
    assert client.post(f"/properties/{flat.id}/candidates/reply-days", data={"days": "-2"}).status_code == 400
    assert "Répondre à" in client.get("/agenda").text
    client.post(f"/properties/{flat.id}/candidates/reply-days", data={"days": "0"})
    assert "Répondre à" not in client.get("/agenda").text
    stranger = client_for(create_user(session, "Autre Fictif"))
    assert stranger.post(f"/properties/{flat.id}/candidates/reply-days", data={"days": "5"}).status_code == 404


def test_a_reminder_to_send_refusals_once_a_candidate_is_retained(session, owner, flat):
    _candidate(session, flat, "Hugo Martin", TODAY - timedelta(days=10))
    _candidate(session, flat, "Inès Garnier", TODAY - timedelta(days=8), status="file")
    _candidate(session, flat, "Noé Blanc", TODAY - timedelta(days=9), status="refused")
    chosen = _candidate(session, flat, "Léa Petit", TODAY - timedelta(days=12), status="accepted",
                        updated=TODAY - timedelta(days=1))
    later = _candidate(session, flat, "Paul Henry", TODAY)  # came after: for the next letting

    items = _reminders(session, flat)
    refusal = items[f"refusals-{flat.id}-{chosen.id}"]
    assert refusal["title"] == "Envoyer un refus aux 2 autres candidats"
    assert refusal["date"] == TODAY - timedelta(days=1) and refusal["overdue"] is True
    assert "Léa Petit" in refusal["detail"] and "Hugo Martin" in refusal["detail"] and "Paul Henry" not in refusal["detail"]
    assert refusal["url"] == f"/properties/{flat.id}/candidates"
    replies = {item["title"] for item in items.values() if item["kind"] == "candidate_reply"}
    assert replies == {"Répondre à Paul Henry"}  # the others: the refusal says it

    # Refused one by one: the reminder goes away.
    for candidate in session.exec(select(Candidate).where(Candidate.status.in_(("new", "file")),
                                                          Candidate.id != later.id)).all():
        candidate.status = "refused"
    session.commit()
    assert not any(item["kind"] == "candidate_refusal" for item in _reminders(session, flat).values())
    single = _candidate(session, flat, "Zoé Lambert", TODAY - timedelta(days=5))
    assert _reminders(session, flat)[f"refusals-{flat.id}-{chosen.id}"]["title"] == "Envoyer un refus à Zoé Lambert"
    assert single.id
