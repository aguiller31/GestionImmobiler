"""« Mes listes »: things to do and bring on the day of an appointment, ticked on the agenda, with
reminders the day before and on the day (fictitious people and places)."""

from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlmodel import select

from app.models import CalendarAccount, Candidate, ChecklistRun, EventKind, PushSubscription
from app.services import agenda, calendar_sync, checklists, push
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_event, save_tenant
from app.services.users import create_user


@pytest.fixture
def owner(session):
    return create_user(session, "Bailleur Fictif")


@pytest.fixture
def flat(session, owner):
    return create_property(session, owner.id, parse_property_form(
        {"kind": "apartment", "name": "Studio test", "address": "1 rue Imaginaire, 31000 Toulouse"}, owner, session))


def _event(session, flat, title, kind=EventKind.OTHER, day=None, start_time=None):
    return save_event(session, flat.id, {"kind": kind, "date": day or date.today(), "title": title,
                                         "description": None, "start_time": start_time, "end_time": None,
                                         "location": None, "people": None})


def test_each_user_edits_their_lists_by_kind_of_appointment(session, owner, client_for):
    other = create_user(session, "Autre Fictif")
    defaults = checklists.lists(session, owner.id)
    assert set(defaults) == set(checklists.KINDS)
    assert {"text": "Un stylo", "bring": True} in defaults["lease_signing"]
    assert any(not item["bring"] for item in defaults["entry_inspection"])

    client = client_for(owner)
    page = client.get("/settings/checklists").text
    assert "Signature du bail" in page and "État des lieux de sortie" in page and "Un stylo" in page
    response = client.post("/settings/checklists/lease_signing", data={
        "todo": "Imprimer le bail\n\n- Imprimer le bail\nAppeler le locataire", "bring": "Stylo bleu\nLes clés"},
        follow_redirects=False)
    assert response.headers["location"].endswith("saved=lease_signing#list-lease_signing")
    assert checklists.lists(session, owner.id)["lease_signing"] == [
        {"text": "Imprimer le bail", "bring": False}, {"text": "Appeler le locataire", "bring": False},
        {"text": "Stylo bleu", "bring": True}, {"text": "Les clés", "bring": True}]
    assert checklists.lists(session, other.id)["lease_signing"] == defaults["lease_signing"]  # each their own
    assert "modifiée" in client.get("/settings/checklists").text

    too_long = client.post("/settings/checklists/visit", data={"todo": "x" * 201, "bring": ""}, follow_redirects=False)
    assert "error=" in too_long.headers["location"]
    assert client.post("/settings/checklists/unknown", data={"todo": "a"}, follow_redirects=False).status_code == 303
    assert "unknown" not in checklists.customised(session, owner.id)

    client.post("/settings/checklists/lease_signing", data={"action": "reset"})
    assert checklists.lists(session, owner.id)["lease_signing"] == defaults["lease_signing"]


def test_agenda_appointments_get_the_list_of_their_kind_and_are_ticked(session, owner, flat, client_for):
    today = date.today()
    exit_ = _event(session, flat, "État des lieux de sortie", EventKind.INSPECTION)
    works = _event(session, flat, "Passage du plombier", EventKind.WORKS, today + timedelta(days=3))
    plain = _event(session, flat, "Rappeler la banque")
    signing = agenda.add_task(session, flat.id, owner.id, {"title": "Signature du bail avec Léa Petit",
                                                            "due_date": today + timedelta(days=1)})
    tenant = save_tenant(session, flat.id, {"name": "Léa Petit", "rent_cents": 50000, "charges_cents": 5000, "deposit_cents": 50000,
                                            "lease_start": today + timedelta(days=10)})
    candidate = Candidate(property_id=flat.id, name="Hugo Martin", status="visit",
                          visit_at=datetime.combine(today + timedelta(days=2), datetime.min.time()).replace(hour=18))
    refused = Candidate(property_id=flat.id, name="Ninon Faure", status="refused",
                        visit_at=datetime.combine(today + timedelta(days=2), datetime.min.time()).replace(hour=19))
    session.add_all([candidate, refused])
    session.commit()

    items = checklists.attach(session, owner.id, agenda.upcoming(session, [flat], today, horizon_days=30))
    kinds = {item["uid"]: (item["checklist"] or {}).get("kind") for item in items}
    assert kinds[f"event-{exit_.id}"] == "exit_inspection"
    assert kinds[f"event-{works.id}"] == "works"
    assert kinds[f"event-{plain.id}"] is None
    assert kinds[f"task-{signing.id}"] == "lease_signing"
    assert kinds[f"lease-start-{tenant.id}"] == "entry_inspection"
    assert kinds[f"visit-{candidate.id}"] == "visit"
    assert f"visit-{refused.id}" not in kinds
    visit = next(item for item in items if item["uid"] == f"visit-{candidate.id}")
    assert visit["time"] == "18:00" and visit["title"] == "Visite de Hugo Martin"

    client = client_for(owner)
    ref = f"event-{exit_.id}"
    page = client.get("/agenda").text
    assert f'id="{ref}"' in page and f'action="/checklists/{ref}"' in page and "Comparer pièce par pièce" in page
    assert 'class="checklist-box" open' in page  # today: unfolded

    response = client.post(f"/checklists/{ref}", data={"done": ["Un stylo", "Une lampe de poche"]},
                           headers={"HX-Request": "true"})
    assert response.status_code == 204
    item = next(item for item in checklists.attach(session, owner.id, agenda.upcoming(session, [flat], today, 30))
                if item["uid"] == ref)
    assert item["checklist"]["done_count"] == 2
    assert [entry["text"] for entry in item["checklist"]["bring"] if entry["done"]] == ["Un stylo", "Une lampe de poche"]
    # Ticks are each user's own.
    stranger = create_user(session, "Autre Fictif")
    assert checklists.attach(session, stranger.id, [dict(item)])[0]["checklist"]["done_count"] == 0

    # Another list for this appointment, or none.
    redirect = client.post(f"/checklists/{ref}", data={"kind": "entry_inspection", "next": "/agenda"},
                           follow_redirects=False)
    assert redirect.headers["location"] == f"/agenda#{ref}"
    assert checklists.attach(session, owner.id, [dict(item)])[0]["checklist"]["kind"] == "entry_inspection"
    client.post(f"/checklists/{ref}", data={"kind": "none"})
    assert checklists.attach(session, owner.id, [dict(item)])[0]["checklist"] is None
    assert client.post("/checklists/bad%20ref", data={"done": "x"}).status_code == 400
    assert client.post(f"/checklists/{ref}", data={"kind": "unknown"}).status_code == 400
    assert session.exec(select(ChecklistRun).where(ChecklistRun.user_id == owner.id)).one().kind == "none"


def test_reminders_the_day_before_and_on_the_day(session, owner, flat, tmp_path):
    today = date(2026, 12, 7)
    signing = _event(session, flat, "Signature du bail", day=today + timedelta(days=1), start_time="10:00")
    _event(session, flat, "État des lieux d’entrée", EventKind.INSPECTION, day=today)
    _event(session, flat, "Rappeler la banque", day=today)
    later = _event(session, flat, "Visite de l’appartement", day=today + timedelta(days=5))

    messages = checklists.reminders(session, owner, today)
    titles = [title for title, _, _ in messages]
    assert titles == ["Aujourd’hui : État des lieux d’entrée (Studio test)",
                      "Demain à 10:00 : Signature du bail (Studio test)"]
    assert "À prendre : Le bail imprimé" in messages[1][1] and "Un stylo" in messages[1][1]
    assert messages[1][2] == f"/agenda#event-{signing.id}"

    # Everything ticked: nothing left to recall.
    every = [item["text"] for item in checklists.lists(session, owner.id)["lease_signing"]]
    checklists.tick(session, owner.id, f"event-{signing.id}", every)
    assert len(checklists.reminders(session, owner, today)) == 1

    # Sent with the morning notification, to the phones where it is turned on.
    from tests.test_push import Browser

    browser = Browser()
    push.subscribe(session, owner, {"endpoint": "https://push.example/ok", "keys": {
        "p256dh": browser.p256dh, "auth": push.b64url(browser.auth)}}, None)
    sent = []
    config = SimpleNamespace(data_dir=tmp_path, push_contact="mailto:test@example.com", notify_hour=8)
    original = push.notify_user
    push.notify_user = lambda session_, config_, user_id, title, body, url="/", opener=None: sent.append(title) or 1
    try:
        push.send_digests(session, config, datetime.combine(today, datetime.min.time()).replace(hour=8, minute=5))
    finally:
        push.notify_user = original
    assert "Aujourd’hui : État des lieux d’entrée (Studio test)" in sent
    assert session.exec(select(PushSubscription)).first() is not None

    # Calendars: the list and two alarms, the day before and on the day.
    items = checklists.attach(session, owner.id, agenda.upcoming(session, [flat], today, horizon_days=30))
    ics = agenda.to_ics(items).replace("\r\n ", "")
    assert ics.count("BEGIN:VALARM") == 6  # signing, entry inspection, visit
    assert "TRIGGER:-P1D" in ics and "TRIGGER:-PT2H" in ics and "TRIGGER:-PT15H" in ics and "TRIGGER:PT8H" in ics
    assert "Liste « Signature du bail »" in ics and "☑ Un stylo" in ics

    account = CalendarAccount(user_id=owner.id, server_url="https://cloud.example", username="fictif")
    session.add(account)
    session.commit()
    desired = calendar_sync.desired_items(session, account, today)
    later_ics = desired[f"event-{later.id}@gestion-immobiliere"]["ics"]
    assert "BEGIN:VALARM" in later_ics and "Liste « Visite »" in later_ics.replace("\r\n ", "")
