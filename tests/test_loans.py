from datetime import date

from app.models import Expense, LoanApplication, LoanStatus
from app.services import loans
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user


def _loan(**extra):
    values = {"property_id": 1, "bank_name": "Banque", "status": LoanStatus.ACCEPTED, "amount_cents": 20_000_000,
              "rate_bp": 350, "duration_months": 240, "first_payment_on": date(2025, 3, 5), **extra}
    return LoanApplication(**values)


def test_monthly_payment_and_schedule():
    assert loans.monthly_payment(20_000_000, 350, 240) == 115_992
    assert loans.monthly_payment(1_200_000, 0, 12) == 100_000
    rows = loans.schedule(_loan(insurance_monthly_cents=2000))
    assert len(rows) == 240 and rows[-1]["remaining"] == 0
    assert sum(row["principal"] for row in rows) == 20_000_000
    assert rows[0]["interest"] == 58_333 and rows[0]["date"] == date(2025, 3, 5)
    years = loans.by_year(rows)
    assert years[0]["year"] == 2025 and years[0]["months"] == 10
    totals = loans.totals(rows)
    assert totals["insurance"] == 240 * 2000 and totals["end"] == date(2045, 2, 5)
    assert "Capital restant dû" in loans.schedule_csv(rows[:2])


def test_schedule_page_and_interest_expense(client_for, session):
    owner = create_user(session, "Claire")
    home = create_property(session, owner.id, parse_property_form(
        {"kind": "apartment", "name": "T2", "address": "1 rue X"}, owner, session))
    loan = _loan(property_id=home.id)
    session.add(loan)
    session.commit()
    client = client_for(owner)
    base = f"/properties/{home.id}/applications/{loan.id}"
    assert "Tableau d’amortissement" in client.get(base).text
    page = client.get(f"{base}/schedule")
    assert page.status_code == 200 and "Ajouter aux dépenses" in page.text
    assert client.get(f"{base}/schedule.csv").headers["content-type"].startswith("text/csv")
    for _ in range(2):  # idempotent
        assert client.post(f"{base}/interest/2025", follow_redirects=False).status_code == 303
    expense = session.query(Expense).one()
    expected = loans.by_year(loans.schedule(loan))[0]["interest"]
    assert expense.amount_cents == expected and expense.spent_on == date(2025, 12, 31)
    assert "Dans les dépenses" in client.get(f"{base}/schedule").text
