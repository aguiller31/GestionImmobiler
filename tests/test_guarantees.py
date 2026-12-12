from datetime import date, timedelta

import pytest

from app.models import LeaseGuarantee
from app.services import agenda, guarantees
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user
from sqlmodel import select


@pytest.fixture
def lease(session):
    owner = create_user(session, "Claire Martin")
    values = parse_property_form({"kind": "apartment", "name": "Studio", "address": "12 rue du Capitole, Toulouse"}, owner, session)
    property_ = create_property(session, owner.id, values)
    tenant = save_tenant(session, property_.id, {
        "name": "Léa Petit", "rent_cents": 52000, "charges_cents": 4000, "deposit_cents": 52000,
        "lease_start": date(2026, 1, 1),
    })
    return owner, property_, tenant


def test_add_validate_and_names_for_the_lease(session, lease):
    _, _, tenant = lease
    with pytest.raises(ValueError):
        guarantees.add(session, tenant, {"kind": "person", "name": ""})
    with pytest.raises(ValueError):
        guarantees.add(session, tenant, {"kind": "unknown", "name": "X"})
    with pytest.raises(ValueError):
        guarantees.add(session, tenant, {"kind": "person", "name": "Paul Petit", "limit": "abc"})
    person = guarantees.add(session, tenant, {"kind": "person", "name": "Paul Petit", "limit": "12 000,00"})
    assert person.limit_cents == 1200000
    visale = guarantees.add(session, tenant, {"kind": "visale", "reference": "V123"})
    assert visale.name == "Action Logement"
    guarantees.add(session, tenant, {"kind": "gli", "name": "Assureur", "reference": "P-9"})
    assert guarantees.guarantor_names(session, tenant) == ["Paul Petit", "Visale (V123)"]


def test_end_date_in_agenda(session, lease):
    _, property_, tenant = lease
    soon = date.today() + timedelta(days=10)
    guarantees.add(session, tenant, {"kind": "gli", "name": "Assureur", "ends_on": soon.isoformat()})
    items = agenda.upcoming(session, [property_])
    assert any(item["kind"] == "guarantee" and item["date"] == soon for item in items)


def test_routes_add_list_and_delete(client_for, session, lease):
    owner, property_, tenant = lease
    client = client_for(owner)
    base = f"/properties/{property_.id}/tenants/{tenant.id}/guarantees"
    response = client.post(base, data={"kind": "person", "name": "Paul Petit", "phone": "06 00 00 00 00"},
                           headers={"HX-Request": "true"})
    assert response.status_code == 200 and "Paul Petit" in response.text
    row = session.exec(select(LeaseGuarantee)).one()
    page = client.get(f"/properties/{property_.id}")
    assert "Caution solidaire" in page.text
    lease_pdf = client.post(f"/properties/{property_.id}/tenants/{tenant.id}/lease", data={"action": "download"})
    assert b"Paul Petit" in lease_pdf.content
    assert client.post(base, data={"kind": "person", "name": ""}).status_code == 400
    response = client.post(f"{base}/{row.id}/delete", follow_redirects=False)
    assert response.status_code == 303
    assert len(session.exec(select(LeaseGuarantee)).all()) == 0


def test_anonymizing_the_tenant_removes_guarantors(session, lease):
    from app.services.privacy import anonymize_tenant

    _, _, tenant = lease
    guarantees.add(session, tenant, {"kind": "person", "name": "Paul Petit"})
    anonymize_tenant(session, tenant)
    assert len(session.exec(select(LeaseGuarantee)).all()) == 0


def test_a_guarantee_can_be_edited(client_for, session, lease):
    owner, property_, tenant = lease
    row = guarantees.add(session, tenant, {"kind": "person", "name": "Paul Petit", "limit": "12 000,00"})
    client = client_for(owner)
    page = client.get(f"/properties/{property_.id}").text
    assert f'/guarantees/{row.id}"' in page and 'value="12 000,00"' in page.replace(" ", " ")
    url = f"/properties/{property_.id}/tenants/{tenant.id}/guarantees/{row.id}"
    response = client.post(url, data={"kind": "person", "name": "Paul Petit-Durand", "limit": "15 000",
                                      "address": "8 avenue des Pins, Albi", "ends_on": "2029-12-31"},
                           headers={"HX-Request": "true"})
    assert response.status_code == 200 and "Paul Petit-Durand" in response.text
    session.refresh(row)
    assert (row.name, row.limit_cents, row.address, row.ends_on) == (
        "Paul Petit-Durand", 1500000, "8 avenue des Pins, Albi", date(2029, 12, 31))
    assert client.post(url, data={"kind": "person", "name": ""}).status_code == 400
    assert client.post(url, data={"kind": "person", "name": "X", "email": "pas-un-mail"}).status_code == 400
    assert client.post(f"/properties/{property_.id}/tenants/{tenant.id}/guarantees/999",
                       data={"kind": "person", "name": "X"}).status_code == 404
    stranger = client_for(create_user(session, "Marc Bernard"))
    assert stranger.post(url, data={"kind": "person", "name": "Y"}).status_code == 404


def test_guarantors_of_a_lease_are_added_to_contacts_and_merged(client_for, session, lease):
    from app.models import Contact, ContactEmail, ContactProperty, ContactRole
    from app.services.contacts import create_contact

    owner, property_, tenant = lease
    known = create_contact(session, "person", "Paul Petit", owner.id, phone="06 11 22 33 44")
    paul = guarantees.add(session, tenant, {"kind": "person", "name": "paul petit", "email": "paul@example.org"})
    anne = guarantees.add(session, tenant, {"kind": "person", "name": "Anne Roux", "email": "anne@example.org"})
    visale = guarantees.add(session, tenant, {"kind": "visale"})
    client = client_for(owner)
    base = f"/properties/{property_.id}/tenants/{tenant.id}/guarantees"
    page = client.get(f"/properties/{property_.id}").text
    assert f"{base}/{paul.id}/contact" in page and f"{base}/{visale.id}/contact" not in page
    assert "Ajouter les 2 garants aux contacts" in page
    # One at a time: Paul is merged with the contact of the same name, completed with the e-mail.
    assert client.post(f"{base}/{paul.id}/contact", headers={"HX-Request": "true"}).status_code == 200
    session.expire_all()
    assert session.get(LeaseGuarantee, paul.id).contact_id == known.id
    known = session.get(Contact, known.id)
    assert known.email == "paul@example.org" and known.phone == "06 11 22 33 44" and "Garant de Léa Petit" in known.notes
    assert session.exec(select(ContactEmail.email).where(ContactEmail.contact_id == known.id)).all() == ["paul@example.org"]
    # All the others at once: Anne is created; Visale never becomes a contact.
    assert client.post(f"/properties/{property_.id}/tenants/{tenant.id}/guarantors-to-contacts", headers={"HX-Request": "true"}).status_code == 200
    session.expire_all()
    anne_contact = session.get(Contact, session.get(LeaseGuarantee, anne.id).contact_id)
    assert anne_contact.display_name == "Anne Roux" and session.get(LeaseGuarantee, visale.id).contact_id is None
    roles = session.exec(select(ContactProperty).where(ContactProperty.role == ContactRole.GUARANTOR)).all()
    assert sorted(row.contact_id for row in roles) == sorted([known.id, anne_contact.id])
    assert all(row.start_date == date(2026, 1, 1) for row in roles)
    assert client.post(f"{base}/{visale.id}/contact").status_code == 400
    # A guarantor added by hand with « Ajouter aussi à mes contacts ».
    client.post(base, data={"kind": "person", "name": "Jean Roux", "as_contact": "1"}, headers={"HX-Request": "true"})
    jean = session.exec(select(LeaseGuarantee).where(LeaseGuarantee.name == "Jean Roux")).one()
    assert session.get(Contact, jean.contact_id).display_name == "Jean Roux"


def test_guarantor_and_tenant_follow_their_contact_card_both_ways(client_for, session, lease):
    """The contact card is the reference: an edit of the guarantor or the tenant on the lease
    reaches the contact, and an edit of the contact reaches the lease (CON-014)."""
    from app.models import Contact, Tenant

    owner, property_, tenant = lease
    client = client_for(owner)
    row = guarantees.add(session, tenant, {"kind": "person", "name": "Paul Petit", "email": "paul@example.org"})
    contact, _ = guarantees.make_contact(session, tenant, row.id, owner.id)
    url = f"/properties/{property_.id}/tenants/{tenant.id}/guarantees/{row.id}"

    # Lease → contact.
    client.post(url, data={"kind": "person", "name": "Paul Petit-Durand", "email": "paul.pd@example.org",
                           "phone": "06 12 34 56 78", "address": "8 avenue des Pins, Albi"})
    session.expire_all()
    contact = session.get(Contact, contact.id)
    assert (contact.display_name, contact.email, contact.phone, contact.address) == (
        "Paul Petit-Durand", "paul.pd@example.org", "06 12 34 56 78", "8 avenue des Pins, Albi")

    # Contact → lease.
    client.post(f"/contacts/{contact.id}/edit", data={
        "display_name": "Paul Durand", "kind": "person", "email": "p.durand@example.org", "phone": "07 00 00 00 01",
        "address": "3 rue Neuve, Albi"})
    session.expire_all()
    row = session.get(LeaseGuarantee, row.id)
    assert (row.name, row.email, row.phone, row.address) == (
        "Paul Durand", "p.durand@example.org", "07 00 00 00 01", "3 rue Neuve, Albi")

    # The tenant: a new name on the lease renames the contact that showed the old one, and back.
    lea = Contact(display_name=tenant.name, user_id=owner.id, kind="person")
    session.add(lea)
    session.commit()
    tenant.contact_id = lea.id
    session.add(tenant)
    session.commit()
    old_name = tenant.name
    form = {"name": "Léa Bernard", "email": "lea.b@example.org", "phone": "", "rent": "500", "charges": "0",
            "deposit": "0", "lease_start": tenant.lease_start.isoformat(), "contact_id": str(lea.id)}
    from app.services.contacts import link_property
    from app.models import ContactRole

    link_property(session, lea.id, property_.id, ContactRole.TENANT)
    response = client.post(f"/properties/{property_.id}/tenants/{tenant.id}/edit", data=form)
    assert response.status_code in (200, 303), response.text[:300]
    session.expire_all()
    lea = session.get(Contact, lea.id)
    assert old_name != "Léa Bernard" and lea.display_name == "Léa Bernard" and lea.email == "lea.b@example.org"
    client.post(f"/contacts/{lea.id}/edit", data={"display_name": "Léa Bernard-Roux", "kind": "person",
                                                  "email": "lea.br@example.org"})
    session.expire_all()
    tenant = session.get(Tenant, tenant.id)
    assert (tenant.name, tenant.email) == ("Léa Bernard-Roux", "lea.br@example.org")
