from datetime import date

import pytest

from app.services import agenda, deposit
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user


@pytest.fixture
def lease(session):
    owner = create_user(session, "Claire Martin")
    values = parse_property_form({"kind": "apartment", "name": "Studio", "address": "12 rue du Capitole, Toulouse"}, owner, session)
    property_ = create_property(session, owner.id, values)
    tenant = save_tenant(session, property_.id, {
        "name": "Léa Petit", "rent_cents": 50000, "charges_cents": 4000, "deposit_cents": 50000,
        "lease_start": date(2024, 1, 1), "lease_end": date(2026, 6, 30),
    })
    return owner, property_, tenant


def test_deadline_and_late_months():
    assert deposit.deadline(date(2026, 6, 30), True) == date(2026, 7, 30)
    assert deposit.deadline(date(2026, 1, 31), False) == date(2026, 3, 31)
    due = date(2026, 7, 30)
    assert deposit.late_months(due, date(2026, 7, 30)) == 0
    assert deposit.late_months(due, date(2026, 7, 31)) == 1
    assert deposit.late_months(due, date(2026, 8, 30)) == 1
    assert deposit.late_months(due, date(2026, 8, 31)) == 2


def test_statement_with_deductions_and_penalty(lease):
    _, _, tenant = lease
    lines = [{"label": "Peinture", "cents": 15000}]
    data = deposit.statement(tenant, lines, True, date(2026, 6, 30), date(2026, 9, 15))
    assert data["refund_cents"] == 35000
    assert data["late_months"] == 2 and data["penalty_cents"] == 10000
    assert data["total_to_pay_cents"] == 45000
    big = deposit.statement(tenant, [{"label": "Travaux", "cents": 80000}], False, date(2026, 6, 30), date(2026, 7, 10))
    assert big["refund_cents"] == 0 and big["owed_by_tenant_cents"] == 30000 and big["penalty_cents"] == 0


def test_parse_form_validates():
    values = deposit.parse_form({"label_0": "Ménage", "amount_0": "80,00", "conform": "0", "keys_returned": "2026-06-30"})
    assert values["deductions"] == [{"label": "Ménage", "cents": 8000}] and not values["conform"]
    with pytest.raises(ValueError):
        deposit.parse_form({"amount_0": "10"})
    with pytest.raises(ValueError):
        deposit.parse_form({"keys_returned": "31/06/2026"})


def test_page_save_pdf_and_agenda(client_for, session, lease):
    owner, property_, tenant = lease
    client = client_for(owner)
    base = f"/properties/{property_.id}/tenants/{tenant.id}/deposit"
    assert "Restitution du dépôt de garantie" in client.get(base).text
    today = date(2026, 7, 5)
    assert any(item["kind"] == "deposit" for item in agenda.upcoming(session, [property_], today))
    response = client.post(base, data={"keys_returned": "2026-06-30", "conform": "1", "label_0": "Peinture",
                                       "amount_0": "150", "returned_on": "2026-07-20"}, follow_redirects=False)
    assert response.status_code == 303
    session.refresh(tenant)
    assert tenant.deposit_returned_on == date(2026, 7, 20)
    assert deposit.saved_deductions(tenant) == [{"label": "Peinture", "cents": 15000}]
    page = client.get(base)
    assert "350,00" in page.text
    pdf = client.get(f"{base}/pdf")
    assert pdf.headers["content-type"] == "application/pdf" and "Peinture".encode() in pdf.content
    assert not any(item["kind"] == "deposit" for item in agenda.upcoming(session, [property_], today))
