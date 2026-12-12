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
    assert "Rendement net" in page.text
    assert "Cash-flow" in client_for(owner).get(f"/properties/{home.id}/finances?year=2025&view=real").text


def test_notary_fees_as_amount_or_percentage_raise_the_acquisition_cost(client_for, session):
    from app.models import Property
    from app.services import properties, tax

    assert properties.parse_notary_fees("7,5 %") == (None, 750)
    assert properties.parse_notary_fees(" 15 000,50 € ") == (1_500_050, None)
    assert properties.parse_notary_fees("") == (None, None)
    for wrong in ("abc", "-3", "25 %"):
        try:
            properties.parse_notary_fees(wrong)
        except ValueError:
            pass
        else:
            raise AssertionError(wrong)

    owner = create_user(session, "Claire")
    home = create_property(session, owner.id, parse_property_form(
        {"kind": "apartment", "name": "T2", "address": "1 rue X", "purchase_price": "200000",
         "notary_fees": "7,5 %"}, owner, session))
    assert (home.notary_fees_cents, home.notary_fees_bp) == (None, 750)
    assert properties.notary_fees(home) == 1_500_000 and properties.acquisition_cost(home) == 21_500_000
    assert properties.property_form_values(home)["notary_fees"] == "7,5 %"
    home.notary_fees_bp = 1000
    assert properties.notary_fees_text(home) == "10 %"
    home.notary_fees_bp = 750
    tenant = save_tenant(session, home.id, {"name": "Léa", "rent_cents": 100000, "charges_cents": 0, "deposit_cents": 0,
                                            "lease_start": date(2025, 1, 1), "rent_tracking_since": date(2025, 1, 1)})
    for month in range(1, 13):
        rent_svc.set_payment(session, tenant, f"2025-{month:02d}", True, owner.id)
    summary = finances.yearly_summary(session, [home], 2025)
    row = summary["rows"][0]
    assert row["gross_yield"] == round(1_200_000 * 100 / 21_500_000, 2)  # 5,58 % instead of 6 %

    client = client_for(owner)
    client.post(f"/properties/{home.id}/edit", data={**properties.property_form_values(home), "notary_fees": "15000"})
    session.refresh(home)
    assert (home.notary_fees_cents, home.notary_fees_bp) == (1_500_000, None)
    assert "Frais de notaire" in client.get(f"/properties/{home.id}").text
    assert "prix d’achat + frais de notaire" in client.get(f"/properties/{home.id}/finances?year=2025").text

    # LMNP: the fees are depreciated with the building.
    item = Property(name="x", address="x", purchase_price_cents=3_000_000, notary_fees_bp=1000,
                    purchase_date=date(2024, 1, 1))
    assert tax.depreciation(item, 2025) == 3_300_000 * 85 // 100 // 30


def test_real_finances_count_every_payment_to_the_lender_once(client_for, session):
    owner = create_user(session, "Claire")
    home = create_property(session, owner.id, parse_property_form(
        {"kind": "apartment", "name": "T2", "address": "1 rue X", "purchase_price": "150000"}, owner, session))
    other = create_property(session, owner.id, parse_property_form(
        {"kind": "apartment", "name": "Studio", "address": "2 rue X"}, owner, session))
    tenant = save_tenant(session, home.id, {
        "name": "Léa", "rent_cents": 70000, "charges_cents": 5000, "deposit_cents": 0,
        "lease_start": date(2025, 1, 1), "rent_tracking_since": date(2025, 1, 1),
    })
    for month in range(1, 13):
        rent_svc.set_payment(session, tenant, f"2025-{month:02d}", True, owner.id)
    loan = LoanApplication(property_id=home.id, bank_name="B", status=LoanStatus.ACCEPTED, amount_cents=12_000_000,
                           rate_bp=300, duration_months=240, first_payment_on=date(2024, 1, 10))
    session.add(loan)
    for property_id, category, cents in [(home.id, ExpenseCategory.PROPERTY_TAX, 100000),
                                         (home.id, ExpenseCategory.LOAN_INTEREST, 340000),  # from the schedule
                                         (other.id, ExpenseCategory.LOAN_INTEREST, 50000)]:  # loan not in the app
        session.add(Expense(property_id=property_id, spent_on=date(2025, 5, 1), category=category, label="x",
                            amount_cents=cents))
    session.commit()
    entry = loans.year_entry(loan, 2025)
    summary = finances.yearly_summary(session, [home, other], 2025)
    data = cashflow.real(session, summary)
    rows = {row["property"].name: row for row in data["rows"]}
    assert rows["T2"]["paid"] == 100000 and rows["T2"]["loan"] == entry["payment"]
    assert rows["T2"]["principal"] == entry["principal"] and rows["T2"]["interest"] == entry["interest"]
    assert rows["T2"]["cash_flow"] == 900000 - 100000 - entry["payment"]
    assert rows["Studio"]["paid"] == 50000 and rows["Studio"]["cash_flow"] == -50000
    assert data["totals"]["cash_flow"] == rows["T2"]["cash_flow"] - 50000
    # The tax view counts the interest but not the capital.
    assert summary["totals"]["expenses"] == 100000 + 340000 + 50000

    client = client_for(owner)
    page = client.get("/finances?year=2025&view=real").text
    assert "Versé au prêteur" in page and "Capital remboursé" in page and 'aria-current="page">Finances réelles' in page
    page = client.get("/finances?year=2025").text
    assert "le capital remboursé n’en est pas une" in page and "Versé au prêteur" not in page
    page = client.get(f"/properties/{home.id}/finances?year=2025&view=real").text
    assert "Cash-flow" in page and 'name="view" value="real"' in page
