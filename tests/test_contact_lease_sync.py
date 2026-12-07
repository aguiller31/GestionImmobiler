from datetime import date

from app.models import Contact, ContactEmail, ContactKind, Tenant
from app.services import contacts
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user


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
    row = session.query(ContactEmail).filter_by(contact_id=contact.id).one()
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
    emails = {row.email for row in session.query(ContactEmail).filter_by(contact_id=contact.id)}
    assert emails == {"second@exemple.fr", "old@exemple.fr"}


def test_removing_the_main_email_falls_back_to_the_next(session):
    _, _, contact, tenant = _setup(session)
    contacts.add_email(session, contact.id, "autre@exemple.fr")
    first = session.query(ContactEmail).filter_by(contact_id=contact.id, email="old@exemple.fr").one()
    contacts.remove_email(session, contact.id, first.id)
    assert session.get(Tenant, tenant.id).email == "autre@exemple.fr"
