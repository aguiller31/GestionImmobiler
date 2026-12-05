"""Dashboard "Premiers pas" guide and first-run screens."""

from datetime import date

from sqlalchemy import event

from app.models import Contact, ContactKind, Tenant
from app.services.onboarding import getting_started
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user
from tests.test_rent import _client


def _done(result):
    return {step["key"] for step in result["steps"] if step["done"]}


def test_getting_started_follows_the_data_in_one_query(session, database_engine):
    user = create_user(session, "Alice")
    assert _done(getting_started(session, user.id, [])) == set()

    values = parse_property_form({"kind": "apartment", "name": "Appart", "address": "1 rue, Toulouse"}, user, session)
    home = create_property(session, user.id, values)
    session.add(Tenant(property_id=home.id, name="Martin", rent_cents=1, charges_cents=0,
                       deposit_cents=0, lease_start=date(2026, 1, 1), rent_due_day=5))
    session.add(Contact(user_id=user.id, kind=ContactKind.ORGANIZATION, display_name="Syndic"))
    session.commit()
    home_id, user_id = home.id, user.id

    statements = []
    listener = lambda *args: statements.append(args[2])
    event.listen(database_engine, "before_cursor_execute", listener)
    try:
        result = getting_started(session, user_id, [home_id])
    finally:
        event.remove(database_engine, "before_cursor_execute", listener)
    assert len(statements) == 1
    assert _done(result) == {"property", "tenant", "rent", "contact"}
    assert result["done"] == 4 and not result["complete"]
    by_key = {step["key"]: step for step in result["steps"]}
    assert by_key["document"]["url"] == f"/properties/{home_id}/documents"

    # Another user's contacts do not count.
    bob = create_user(session, "Bob")
    assert "contact" not in _done(getting_started(session, bob.id, []))


def test_first_run_dashboard_offers_user_creation_then_the_guide(session):
    with _client(session) as client:
        page = client.get("/")
        assert 'action="/users"' in page.text and "Votre prénom" in page.text
        response = client.post("/users", data={"name": "Marie"}, follow_redirects=False)
        assert response.status_code == 303
        client.cookies.set("current_user_id", response.cookies["current_user_id"])
        page = client.get("/")
        assert "Premiers pas" in page.text and "Ajouter mon premier bien" in page.text
