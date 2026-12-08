from datetime import date, timedelta

from app.models import ContactKind, ContactProperty, ContactRole
from app.services import contact_roles, contacts
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user
from sqlmodel import select


def _setup(session):
    owner = create_user(session, "Claire Martin")
    values = parse_property_form({"kind": "parking", "name": "Parking", "address": "1 rue A, Toulouse"}, owner, session)
    property_ = create_property(session, owner.id, values)
    old = contacts.create_contact(session, ContactKind.ORGANIZATION, "Parkings du Sud", owner.id, phone="05 61 00 00 01")
    new = contacts.create_contact(session, ContactKind.ORGANIZATION, "Indigo", owner.id, phone="05 61 00 00 02")
    return owner, property_, old, new


def test_labels():
    role = ContactProperty(contact_id=1, property_id=1, role=ContactRole.PARKING_MANAGER)
    assert contact_roles.role_label(role) == "Gestionnaire de parking"
    role.former = True
    assert contact_roles.role_label(role) == "Ancien gestionnaire de parking"
    role.former = False
    role.end_date = date.today() - timedelta(days=1)
    assert contact_roles.is_former(role)
    assert contact_roles.role_label(ContactProperty(contact_id=1, property_id=1, role=ContactRole.FORMER_TENANT)) == "Ancien locataire"
    assert set(contact_roles.FORMER_LABELS) == set(contact_roles.ROLE_LABELS) == set(ContactRole)


def test_former_roles_pages(session, client_for):
    owner, property_, old, new = _setup(session)
    client = client_for(owner)
    client.post(f"/contacts/{old.id}/properties", data={"property_id": property_.id, "role": "parking_manager", "former": "1"})
    client.post(f"/contacts/{new.id}/properties", data={"property_id": property_.id, "role": "parking_manager"})
    old_role = session.exec(select(ContactProperty).filter_by(contact_id=old.id)).one()
    assert old_role.former
    page = client.get(f"/properties/{property_.id}").text
    assert "Ancien gestionnaire de parking" in page
    assert page.index("Indigo") < page.index("Parkings du Sud")  # current first
    sheet = client.get(f"/properties/{property_.id}/emergency").text
    assert "Indigo" in sheet and "Parkings du Sud" not in sheet
    assert "Marquer comme actuel" in client.get(f"/contacts/{old.id}").text
    client.post(f"/contacts/{old.id}/properties/{old_role.id}/former", data={"former": "0"})
    session.refresh(old_role)
    assert not old_role.former
    assert "Parkings du Sud" in client.get(f"/properties/{property_.id}/emergency").text
    tenant_role = contacts.link_property(session, new.id, property_.id, "tenant")
    assert client.post(f"/contacts/{new.id}/properties/{tenant_role.id}/former", data={"former": "1"}).status_code == 400
