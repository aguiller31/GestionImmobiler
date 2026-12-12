from datetime import date

from app.models import Expense, ExpenseCategory
from app.services import finances, tax
from app.services import rent as rent_svc
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user


def _rented(session, owner, name, rent_cents, furnished=False):
    values = parse_property_form({"kind": "apartment", "name": name, "address": "1 rue X",
                                  **({"is_furnished": "on"} if furnished else {})}, owner, session)
    property_ = create_property(session, owner.id, values)
    tenant = save_tenant(session, property_.id, {
        "name": f"Locataire {name}", "rent_cents": rent_cents, "charges_cents": 5000, "deposit_cents": 0,
        "lease_start": date(2025, 1, 1), "rent_tracking_since": date(2025, 1, 1),
    })
    for month in range(1, 13):
        rent_svc.set_payment(session, tenant, f"2025-{month:02d}", True, owner.id)
    return property_


def _expense(session, property_, category, cents, recoverable=False):
    session.add(Expense(property_id=property_.id, spent_on=date(2025, 6, 1), category=category,
                        label="x", amount_cents=cents, recoverable=recoverable))
    session.commit()


def test_form_2044_and_regime_choice(session):
    owner = create_user(session, "Claire")
    flat = _rented(session, owner, "Nu", 60000)
    _rented(session, owner, "Meublé", 70000, furnished=True)
    _expense(session, flat, ExpenseCategory.PROPERTY_TAX, 90000)
    _expense(session, flat, ExpenseCategory.LOAN_INTEREST, 150000)
    _expense(session, flat, ExpenseCategory.CONDO_FEES, 40000, recoverable=True)  # left out
    _expense(session, flat, ExpenseCategory.OTHER, 1000)

    from app.services.properties import list_user_properties

    data = tax.unfurnished(finances.yearly_summary(session, list_user_properties(session, owner.id), 2025))
    assert [p.name for p in data["properties"]] == ["Nu"]
    assert data["gross"] == 720000  # charges excluded
    lines = {line["code"]: line["cents"] for line in data["deductions"]}
    assert lines["222"] == 2000 and lines["227"] == 90000 and lines["250"] == 150000 and lines["229"] == 0
    assert data["net"] == 720000 - 242000
    assert data["micro_taxable"] == 504000 and data["micro_allowed"]
    assert data["best"] == "reel" and data["unclassified"] == 1000


def test_deficit_split(session):
    owner = create_user(session, "Claire")
    flat = _rented(session, owner, "Nu", 50000)
    _expense(session, flat, ExpenseCategory.WORKS, 2_000_000)
    _expense(session, flat, ExpenseCategory.LOAN_INTEREST, 300_000)
    summary = finances.yearly_summary(session, [flat], 2025)
    data = tax.unfurnished(summary)
    assert data["deficit"] == 2_302_000 - 600_000
    assert data["deficit_global"] == tax.GLOBAL_DEFICIT_LIMIT
    assert data["deficit_carried"] == data["deficit"] - tax.GLOBAL_DEFICIT_LIMIT


def test_tax_page(client_for, session):
    owner = create_user(session, "Claire")
    _rented(session, owner, "Nu", 60000)
    page = client_for(owner).get("/finances/tax?year=2025")
    assert page.status_code == 200
    assert "Micro-foncier" in page.text and "040,00" in page.text
    assert "/finances/tax" in client_for(owner).get("/finances").text


def test_lmnp_micro_bic_and_depreciation(session):
    owner = create_user(session, "Claire")
    flat = _rented(session, owner, "Meublé", 70000, furnished=True)
    flat.purchase_price_cents, flat.purchase_date = 20_000_000, date(2020, 1, 1)
    session.add(flat)
    session.commit()
    _expense(session, flat, ExpenseCategory.PROPERTY_TAX, 100000, recoverable=True)  # deductible in BIC
    data = tax.furnished(finances.yearly_summary(session, [flat], 2025))
    assert data["long_term"] == 12 * 75000
    assert data["micro_taxable"] == 450000 and data["micro_allowed"]
    assert data["before_depreciation"] == 800000
    assert data["depreciation_available"] == 20_000_000 * 85 // 100 // 30
    assert data["reel"] == 800000 - data["depreciation_used"] and data["best"] == "reel"
    # Depreciation never creates a deficit.
    _expense(session, flat, ExpenseCategory.WORKS, 900000)
    data = tax.furnished(finances.yearly_summary(session, [flat], 2025))
    assert data["reel"] == -100000 and data["depreciation_used"] == 0


def test_first_year_depreciation_is_prorated():
    from app.models import Property

    item = Property(name="x", address="x", purchase_price_cents=3_000_000, purchase_date=date(2025, 7, 1))
    assert tax.depreciation(item, 2025) == (3_000_000 * 85 // 100 // 30) * 184 // 365
    assert tax.depreciation(item, 2024) == 0


def test_deductible_share_of_each_expense(client_for, session):
    from app.services import deductibility

    assert deductibility.parse_rate("") is None and deductibility.parse_rate("auto") is None
    assert deductibility.parse_rate("50 %") == 5000 and deductibility.parse_rate("33,3") == 3330
    assert [deductibility.text(bp) for bp in (10000, 1000, 750, 0)] == ["100 %", "10 %", "7,5 %", "0 %"]
    for wrong in ("150", "-1", "abc"):
        try:
            deductibility.parse_rate(wrong)
        except ValueError:
            pass
        else:
            raise AssertionError(wrong)

    owner = create_user(session, "Claire")
    flat = _rented(session, owner, "Nu", 60000)
    furnished = _rented(session, owner, "Meublé", 70000, furnished=True)
    _expense(session, flat, ExpenseCategory.WORKS, 100000)  # automatic: 100 %
    _expense(session, flat, ExpenseCategory.OTHER, 20000)  # automatic: 0 %, to review
    session.add_all([
        Expense(property_id=flat.id, spent_on=date(2025, 6, 1), category=ExpenseCategory.WORKS,
                label="Extension", amount_cents=500000, deductible_bp=0),  # enlargement: not deductible
        Expense(property_id=flat.id, spent_on=date(2025, 6, 1), category=ExpenseCategory.INSURANCE,
                label="Assurance mixte", amount_cents=40000, deductible_bp=5000),
        Expense(property_id=flat.id, spent_on=date(2025, 6, 1), category=ExpenseCategory.OTHER,
                label="Frais de procédure", amount_cents=30000, deductible_bp=10000),
    ])
    session.commit()
    _expense(session, furnished, ExpenseCategory.OTHER, 12000)  # LMNP: everything for the rental
    _expense(session, furnished, ExpenseCategory.CONDO_FEES, 8000, recoverable=True)

    summary = finances.yearly_summary(session, [flat, furnished], 2025)
    data = tax.unfurnished(summary)
    lines = {line["label"][:6]: line["cents"] for line in data["deductions"]}
    codes = {line["code"]: line["cents"] for line in data["deductions"]}
    assert codes["224"] == 100000 and codes["223"] == 20000
    assert lines["Autres"] == 30000 and data["unclassified"] == 20000
    assert tax.furnished(summary)["expenses"] == 20000

    client = client_for(owner)
    url = f"/properties/{flat.id}/expenses"
    response = client.post(url, data={"label": "Peinture", "amount": "300", "spent_on": "2025-03-01",
                                      "category": "works", "deductible": "75 %"}, follow_redirects=False)
    assert response.status_code == 303
    row = session.exec(__import__("sqlmodel").select(Expense).where(Expense.label == "Peinture")).one()
    assert row.deductible_bp == 7500
    page = client.get(f"/properties/{flat.id}/finances?year=2025").text
    assert "Déductible" in page and "75 %" in page and "auto" in page
    bad = client.post(url, data={"label": "X", "amount": "1", "spent_on": "2025-03-01", "category": "works",
                                 "deductible": "120"}, follow_redirects=False)
    assert "error=" in bad.headers["location"]
