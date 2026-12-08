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
