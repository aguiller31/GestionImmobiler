"""Deleting a contact: refused while they are the tenant of a lease in progress."""

from datetime import date, datetime, timedelta

from sqlmodel import select

from app.models import Contact, ContactKind, ContactProperty, ContactRole, Interaction, Tenant
from app.services.contacts import create_contact, deletion_blockers, link_property
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user


def _setup(session):
    owner = create_user(session, "Claire Martin")
    values = parse_property_form({"kind": "apartment", "name": "T2", "address": "3 rue des Lilas, Toulouse"}, owner, session)
    property_ = create_property(session, owner.id, values)
    contact = create_contact(session, ContactKind.PERSON, "Léa Petit", owner.id, email="lea@example.org")
    tenant = save_tenant(session, property_.id, {"name": "Léa Petit", "rent_cents": 50000, "charges_cents": 0,
                                                 "deposit_cents": 50000, "lease_start": date(2025, 9, 1),
                                                 "contact_id": contact.id})
    link_property(session, contact.id, property_.id, ContactRole.TENANT, start_date=tenant.lease_start)
    return owner, property_, contact, tenant


def test_tenant_with_a_lease_in_progress_cannot_be_deleted(client_for, session):
    owner, property_, contact, tenant = _setup(session)
    client = client_for(owner)
    page = client.get(f"/contacts/{contact.id}").text
    assert "Supprimer ce contact" in page and "la suppression est bloquée" in page
    response = client.post(f"/contacts/{contact.id}/delete", follow_redirects=False)
    assert response.status_code == 303 and "delete_error=" in response.headers["location"]
    assert "Terminez d’abord le bail" in client.get(response.headers["location"]).text
    assert session.get(Contact, contact.id) is not None

    # A lease ending today is still in progress; the day after, the contact is a former tenant.
    assert deletion_blockers(session, contact, today=date.today())
    tenant.lease_end = date.today() - timedelta(days=1)
    session.add(tenant)
    session.commit()
    assert deletion_blockers(session, contact) == []


def test_former_tenant_is_deleted_and_the_lease_is_kept(client_for, session):
    owner, property_, contact, tenant = _setup(session)
    client = client_for(owner)
    # Ending the lease from the property page turns the role into « ancien locataire ».
    edited = client.post(f"/properties/{property_.id}/tenants/{tenant.id}/edit", data={
        "name": "Léa Petit", "rent": "500", "charges": "0", "deposit": "500", "lease_start": "2025-09-01",
        "lease_end": (date.today() - timedelta(days=1)).isoformat(), "contact_id": str(contact.id)})
    assert edited.status_code == 200, edited.text[:300]
    session.expire_all()
    roles = session.exec(select(ContactProperty).where(ContactProperty.contact_id == contact.id)).all()
    assert [role.role for role in roles] == [ContactRole.FORMER_TENANT]
    session.add(Interaction(contact_id=contact.id, kind="note", direction="none", source="manual", summary="Appel", occurred_at=datetime(2026, 1, 5)))
    session.commit()
    page = client.get(f"/contacts/{contact.id}").text
    assert "Supprimer le contact" in page and "la suppression est bloquée" not in page
    response = client.post(f"/contacts/{contact.id}/delete", follow_redirects=False)
    assert response.headers["location"].startswith("/contacts?deleted=")
    assert "Contact supprimé : Léa Petit" in client.get(response.headers["location"]).text
    session.expire_all()
    assert session.get(Contact, contact.id) is None
    lease = session.get(Tenant, tenant.id)
    assert lease is not None and lease.contact_id is None and lease.name == "Léa Petit" and lease.rent_cents == 50000
    assert session.exec(select(ContactProperty)).all() == [] and session.exec(select(Interaction)).all() == []


def test_role_without_ended_lease_blocks_and_other_users_cannot_delete(client_for, session):
    owner, property_, contact, tenant = _setup(session)
    tenant.contact_id = None
    session.add(tenant)
    session.commit()
    assert [row["reason"] for row in deletion_blockers(session, contact)] == ["role"]
    stranger = create_user(session, "Paul")
    assert client_for(stranger).post(f"/contacts/{contact.id}/delete").status_code == 404
