from datetime import date

from app.models import Expense, ExpenseCategory, LoanApplication, LoanStatus
from app.services import cashflow, finances, loans
from app.services import rent as rent_svc
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user


def test_net_yield_and_cash_flow(client_for, session):
    owner = create_user(session, "Claire")
    home = create_property(session, owner.id, parse_property_form(
        {"kind": "apartment", "name": "T2", "address": "1 rue X", "purchase_price": "150000"}, owner, session))
    tenant = save_tenant(session, home.id, {
        "name": "Léa", "rent_cents": 70000, "charges_cents": 5000, "deposit_cents": 0,
        "lease_start": date(2025, 1, 1), "rent_tracking_since": date(2025, 1, 1),
    })
    for month in range(1, 13):
        rent_svc.set_payment(session, tenant, f"2025-{month:02d}", True, owner.id)
    for category, cents, recoverable in [(ExpenseCategory.PROPERTY_TAX, 100000, False),
                                         (ExpenseCategory.CONDO_FEES, 60000, True),
                                         (ExpenseCategory.LOAN_INTEREST, 400000, False)]:
        session.add(Expense(property_id=home.id, spent_on=date(2025, 5, 1), category=category, label="x",
                            amount_cents=cents, recoverable=recoverable))
    loan = LoanApplication(property_id=home.id, bank_name="B", status=LoanStatus.ACCEPTED, amount_cents=12_000_000,
                           rate_bp=300, duration_months=240, first_payment_on=date(2024, 1, 10))
    session.add(loan)
    session.commit()
    summary = finances.yearly_summary(session, [home], 2025)
    data = cashflow.compute(session, home, summary["rows"][0], summary["expenses"], 2025)
    assert data["net_income"] == 840000 - 100000
    assert data["net_yield"] == round(740000 * 100 / 15_000_000, 2)
    yearly = loans.monthly_payment(12_000_000, 300, 240) * 12
    assert data["loan_payments"] == yearly
    assert data["cash_flow"] == 900000 - 160000 - yearly
    page = client_for(owner).get(f"/properties/{home.id}/finances?year=2025")
    assert "Cash-flow" in page.text and "Rendement net" in page.text
