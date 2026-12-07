from datetime import date

import pytest

from app.models import CoTenant
from app.services import cotenants
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user
from sqlmodel import select


@pytest.fixture
def lease(session):
    owner = create_user(session, "Claire Martin")
    values = parse_property_form({"kind": "apartment", "name": "T3", "address": "12 rue du Capitole, Toulouse"}, owner, session)
    property_ = create_property(session, owner.id, values)
    tenant = save_tenant(session, property_.id, {"name": "Léa Petit", "rent_cents": 90000, "charges_cents": 10000,
                                                  "deposit_cents": 90000, "lease_start": date(2026, 1, 1)})
    return owner, property_, tenant


def test_shares_and_validation(session, lease):
    _, _, tenant = lease
    row = cotenants.add(session, tenant, {"name": "Tom", "share": "33,5 %"})
    assert row.share_bp == 3350 and cotenants.share_amount(tenant, row) == 33500
    with pytest.raises(ValueError):
        cotenants.add(session, tenant, {"name": "Ana", "share": "70"})
    with pytest.raises(ValueError):
        cotenants.add(session, tenant, {"name": "", "share": "10"})
    with pytest.raises(ValueError):
        cotenants.add(session, tenant, {"name": "Ana", "share": "abc"})


def test_leaving_ends_solidarity_six_months_later(session, lease):
    _, _, tenant = lease
    row = cotenants.add(session, tenant, {"name": "Tom"})
    cotenants.leave(session, row, date(2026, 8, 31))
    assert cotenants.solidarity_ends(row) == date(2027, 2, 28)
    assert cotenants.names(session, tenant, date(2026, 9, 15)) == []
    assert cotenants.names(session, tenant, date(2026, 8, 1)) == ["Tom"]


def test_routes_and_lease_pdf(client_for, session, lease):
    owner, property_, tenant = lease
    client = client_for(owner)
    base = f"/properties/{property_.id}/tenants/{tenant.id}/cotenants"
    response = client.post(base, data={"name": "Tom Durand", "share": "50"}, headers={"HX-Request": "true"})
    assert response.status_code == 200 and "Tom Durand" in response.text and "500,00" in response.text
    pdf = client.post(f"/properties/{property_.id}/tenants/{tenant.id}/lease", data={"action": "download"})
    assert "Locataires : Léa Petit, Tom Durand".encode("cp1252") in pdf.content
    row = session.exec(select(CoTenant)).one()
    assert client.post(f"{base}/{row.id}/leave", data={"left_on": "bad"}).status_code == 400
    client.post(f"{base}/{row.id}/leave", data={"left_on": "2026-08-31"})
    session.refresh(row)
    assert row.left_on == date(2026, 8, 31)
    assert "solidaire du paiement jusqu’au 28/02/2027" in client.get(f"/properties/{property_.id}").text
    client.post(f"{base}/{row.id}/delete")
    assert len(session.exec(select(CoTenant)).all()) == 0
