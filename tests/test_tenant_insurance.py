from datetime import date, timedelta

import pytest

from app.models import PropertyKind
from app.services import agenda, tenant_insurance
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user


@pytest.fixture
def lease(session):
    owner = create_user(session, "Claire Martin")
    values = parse_property_form({"kind": "apartment", "name": "Studio", "address": "12 rue du Capitole, Toulouse"}, owner, session)
    property_ = create_property(session, owner.id, values)
    tenant = save_tenant(session, property_.id, {
        "name": "Léa Petit", "rent_cents": 52000, "charges_cents": 4000, "deposit_cents": 52000,
        "lease_start": date(2024, 3, 15),
    })
    return owner, property_, tenant


def test_insurance_certificate_is_asked_every_year(session, lease):
    _, _, tenant = lease
    today = date(2026, 12, 8)
    # Nothing recorded: on the next lease anniversary.
    assert tenant_insurance.due_date(tenant, PropertyKind.APARTMENT, today) == date(2027, 3, 15)
    # A year after the last certificate, late once that day is past.
    tenant.insurance_checked_on = date(2025, 11, 2)
    assert tenant_insurance.due_date(tenant, PropertyKind.APARTMENT, today) == date(2026, 11, 2)
    # Not for a parking space, nor a lease that is over or not started.
    assert tenant_insurance.due_date(tenant, PropertyKind.PARKING, today) is None
    tenant.lease_end = date(2026, 6, 30)
    assert tenant_insurance.due_date(tenant, PropertyKind.APARTMENT, today) is None
    tenant.lease_end, tenant.lease_start = None, date(2027, 1, 1)
    assert tenant_insurance.due_date(tenant, PropertyKind.APARTMENT, today) is None
    with pytest.raises(ValueError):
        tenant_insurance.record(session, tenant, date.today() + timedelta(days=1))


def test_insurance_reminder_in_agenda_and_received_from_the_card(client_for, session, lease):
    owner, property_, tenant = lease
    tenant.insurance_checked_on = date.today() - timedelta(days=370)
    session.add(tenant)
    session.commit()
    items = [item for item in agenda.upcoming(session, [property_]) if item["kind"] == "insurance"]
    assert len(items) == 1 and items[0]["overdue"] and items[0]["received_url"].endswith(f"/tenants/{tenant.id}/insurance")
    client = client_for(owner)
    page = client.get(f"/properties/{property_.id}").text
    assert "Assurance" in page and "à redemander depuis" in page
    assert "Reçue" in client.get("/agenda").text
    response = client.post(f"/properties/{property_.id}/tenants/{tenant.id}/insurance", headers={"HX-Request": "true"})
    assert response.status_code == 200
    session.refresh(tenant)
    assert tenant.insurance_checked_on == date.today()
    assert not [item for item in agenda.upcoming(session, [property_]) if item["kind"] == "insurance"]
    assert client.post(f"/properties/{property_.id}/tenants/{tenant.id}/insurance",
                       data={"received_on": "demain"}).status_code == 400
