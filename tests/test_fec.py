from datetime import date

from app.models import Booking, Expense, ExpenseCategory
from app.services import fec
from app.services import rent as rent_svc
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user


def test_fec_lines_are_balanced(client_for, session):
    owner = create_user(session, "Claire")
    home = create_property(session, owner.id, parse_property_form(
        {"kind": "apartment", "name": "T2", "address": "1 rue X"}, owner, session))
    tenant = save_tenant(session, home.id, {
        "name": "Léa", "rent_cents": 60000, "charges_cents": 5000, "deposit_cents": 0,
        "lease_start": date(2025, 1, 1), "rent_due_day": 5, "rent_tracking_since": date(2025, 1, 1),
    })
    rent_svc.set_payment(session, tenant, "2025-03", True, owner.id)
    session.add(Expense(property_id=home.id, spent_on=date(2025, 6, 1), category=ExpenseCategory.PROPERTY_TAX,
                        label="Taxe\tfoncière", amount_cents=98000))
    session.add(Booking(property_id=home.id, guest="Max", platform="Airbnb", check_in=date(2025, 8, 1),
                        check_out=date(2025, 8, 4), amount_cents=30000, fees_cents=4500))
    session.commit()
    text = fec.export(session, [home], 2025)
    lines = text.rstrip("\r\n").split("\r\n")
    assert lines[0].split("\t") == fec.COLUMNS
    rows = [line.split("\t") for line in lines[1:]]
    assert all(len(row) == 18 for row in rows)
    to_cents = lambda value: int(value.replace(",", ""))  # noqa: E731
    by_entry: dict[str, int] = {}
    for row in rows:
        by_entry[row[2]] = by_entry.get(row[2], 0) + to_cents(row[11]) - to_cents(row[12])
    assert set(by_entry.values()) == {0} and len(by_entry) == 3
    assert any(row[4] == "635120" and row[11] == "980,00" and row[10] == "Taxe foncière — T2" for row in rows)
    assert any(row[4] == "708300" and row[12] == "50,00" for row in rows)
    response = client_for(owner).get("/finances/fec?year=2025")
    assert response.status_code == 200 and "FEC20251231.txt" in response.headers["content-disposition"]
