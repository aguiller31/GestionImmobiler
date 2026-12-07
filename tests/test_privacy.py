import json
from datetime import date

from sqlmodel import select

from app.models import Contact, ContactEmail, ContactKind, Interaction, RentPayment, Tenant
from app.services import privacy
from app.services.contacts import create_contact
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user


def _setup(session):
    user = create_user(session, "Alice")
    values = parse_property_form({"kind": "apartment", "name": "Studio", "address": "Toulouse"}, user, session)
    property_ = create_property(session, user.id, values)
    contact = create_contact(session, ContactKind.PERSON, "Léa Martin", user.id, email="lea@example.org")
    old = Tenant(property_id=property_.id, contact_id=contact.id, name="Léa Martin", phone="0611", email="lea@example.org",
                 rent_cents=50000, charges_cents=4000, deposit_cents=50000,
                 lease_start=date(2015, 1, 1), lease_end=date(2019, 6, 30), notes="Gentille")
    current = Tenant(property_id=property_.id, name="Hugo", rent_cents=50000, charges_cents=0, deposit_cents=0,
                     lease_start=date(2024, 1, 1))
    session.add_all([old, current])
    session.commit()
    session.add(RentPayment(tenant_id=old.id, month="2019-06", is_paid=True, received_cents=54000))
    session.add(Interaction(contact_id=contact.id, kind="email", direction="incoming", subject="Clés",
                            summary="Rendu des clés", occurred_at=date(2019, 6, 30), source="manual"))
    session.commit()
    return user, property_, contact, old


def test_expired_tenants_are_anonymized_but_accounting_stays(session):
    user, _, contact, old = _setup(session)
    expired = privacy.expired_tenants(session, user.id, 5, today=date(2026, 12, 7))
    assert [tenant.name for tenant, _ in expired] == ["Léa Martin"]
    assert privacy.expired_tenants(session, user.id, 10, today=date(2026, 12, 7)) == []

    privacy.anonymize_tenant(session, old)
    session.refresh(old)
    assert old.name == "Ancien locataire (2015–2019)" and old.email is None and old.notes is None
    assert old.rent_cents == 50000
    assert session.exec(select(RentPayment)).one().received_cents == 54000
    contact = session.get(Contact, contact.id)
    assert contact.display_name == "Contact anonymisé" and contact.email is None
    assert session.exec(select(ContactEmail)).first() is None
    assert session.exec(select(Interaction)).one().summary is None
    assert privacy.expired_tenants(session, user.id, 5, today=date(2026, 12, 7)) == []


def test_privacy_page_and_person_export(session, client_for):
    user, _, contact, old = _setup(session)
    client = client_for(user)
    assert "Léa Martin" in client.get("/settings/privacy").text
    export = client.get(f"/contacts/{contact.id}/personal-data.json")
    assert export.status_code == 200
    data = json.loads(export.text)
    assert data["contact"]["display_name"] == "Léa Martin"
    assert data["emails"] == ["lea@example.org"]
    assert data["leases"][0]["lease_end"] == "2019-06-30"
    assert data["rent_payments"][0]["month"] == "2019-06"
    assert data["exchanges"][0]["summary"] == "Rendu des clés"

    response = client.post(f"/settings/privacy/tenants/{old.id}/anonymize", follow_redirects=False)
    assert response.status_code == 303
    session.refresh(old)
    assert old.name.startswith("Ancien locataire")
