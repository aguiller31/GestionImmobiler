from datetime import date

from app.models import Contact, ContactEmail, ContactKind, Tenant
from app.services import contacts
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user
from sqlmodel import select


def _setup(session):
    owner = create_user(session, "Claire Martin")
    values = parse_property_form({"kind": "apartment", "name": "Studio", "address": "1 rue A, Toulouse"}, owner, session)
    property_ = create_property(session, owner.id, values)
    contact = Contact(display_name="Léa Petit", user_id=owner.id, kind=ContactKind.PERSON)
    session.add(contact)
    session.commit()
    tenant = save_tenant(session, property_.id, {
        "name": "Léa Petit", "email": "old@exemple.fr", "phone": "0600000001", "rent_cents": 50000,
        "charges_cents": 0, "deposit_cents": 0, "lease_start": date(2026, 1, 1), "contact_id": contact.id,
    })
    contacts.sync_tenant_points(session, contact.id, tenant.phone, tenant.email)
    return owner, property_, contact, tenant


def test_editing_the_contact_email_updates_the_lease(session):
    _, _, contact, tenant = _setup(session)
    row = session.exec(select(ContactEmail).filter_by(contact_id=contact.id)).one()
    contacts.update_email(session, contact.id, row.id, "new@exemple.fr")
    session.refresh(tenant)
    assert tenant.email == "new@exemple.fr"


def test_contact_form_edit_updates_the_lease(session):
    _, _, contact, tenant = _setup(session)
    old_email, old_phone = contact.email, contact.phone
    contact.email, contact.phone = "neuf@exemple.fr", "0611111111"
    contacts.apply_primary_points(session, contact, old_email, old_phone)
    session.commit()
    session.refresh(tenant)
    assert (tenant.email, tenant.phone) == ("neuf@exemple.fr", "0611111111")


def test_lease_edit_makes_the_new_email_the_main_one(session):
    _, _, contact, tenant = _setup(session)
    contacts.add_email(session, contact.id, "second@exemple.fr")
    contacts.sync_tenant_points(session, contact.id, tenant.phone, "second@exemple.fr")
    session.refresh(contact)
    session.refresh(tenant)
    assert contact.email == "second@exemple.fr" and tenant.email == "second@exemple.fr"
    emails = {row.email for row in session.exec(select(ContactEmail).filter_by(contact_id=contact.id))}
    assert emails == {"second@exemple.fr", "old@exemple.fr"}


def test_removing_the_main_email_falls_back_to_the_next(session):
    _, _, contact, tenant = _setup(session)
    contacts.add_email(session, contact.id, "autre@exemple.fr")
    first = session.exec(select(ContactEmail).filter_by(contact_id=contact.id, email="old@exemple.fr")).one()
    contacts.remove_email(session, contact.id, first.id)
    assert session.get(Tenant, tenant.id).email == "autre@exemple.fr"


def _unlinked(session):
    owner = create_user(session, "Claire Martin")
    values = parse_property_form({"kind": "apartment", "name": "Studio", "address": "1 rue A, Toulouse"}, owner, session)
    property_ = create_property(session, owner.id, values)
    contact = contacts.create_contact(session, ContactKind.PERSON, "Léa Martin", owner.id,
                                      email="lea@exemple.fr", phone="06 12 34 56 78")
    contacts.link_property(session, contact.id, property_.id, "tenant")
    tenant = save_tenant(session, property_.id, {
        "name": "Lea MARTIN", "email": None, "phone": None, "rent_cents": 50000,
        "charges_cents": 0, "deposit_cents": 0, "lease_start": date(2026, 1, 1),
    })
    other = save_tenant(session, property_.id, {
        "name": "Hugo Petit", "email": None, "phone": None, "rent_cents": 50000,
        "charges_cents": 0, "deposit_cents": 0, "lease_start": date(2024, 1, 1),
    })
    return owner, property_, contact, tenant, other


def test_leases_without_contact_are_linked_by_name(session):
    _, _, contact, tenant, other = _unlinked(session)
    assert contacts.link_all_leases(session) == 1
    session.refresh(tenant)
    session.refresh(other)
    assert tenant.contact_id == contact.id and other.contact_id is None
    assert contacts.link_all_leases(session) == 0


def test_contact_page_edit_reaches_an_unlinked_lease(session, client_for):
    owner, property_, contact, tenant, _ = _unlinked(session)
    tenant.name = "Léa Martin"
    session.add(tenant)
    session.commit()
    response = client_for(owner).post(f"/contacts/{contact.id}/edit", data={
        "display_name": "Léa Martin-Roux", "kind": "person", "email": "lea.roux@exemple.fr",
        "phone": "07 00 00 00 01", "address": "3 rue B\n31000 Toulouse",
    }, follow_redirects=False)
    assert response.status_code == 303
    session.refresh(tenant)
    assert tenant.contact_id == contact.id
    assert (tenant.name, tenant.email, tenant.phone) == ("Léa Martin-Roux", "lea.roux@exemple.fr", "07 00 00 00 01")
    page = client_for(owner).get(f"/properties/{property_.id}").text
    assert "Léa Martin-Roux" in page and "lea.roux@exemple.fr" in page


def test_tenant_rows_link_to_the_contact_page(session, client_for):
    owner, property_, contact, tenant, other = _unlinked(session)
    contacts.link_all_leases(session)
    page = client_for(owner).get(f"/properties/{property_.id}").text
    assert f'href="/contacts/{contact.id}"' in page and "Fiche contact" in page
    assert "Lier à un contact" in page  # Hugo Petit has no contact
