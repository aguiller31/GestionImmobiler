from datetime import date

from app.models import Expense, LoanApplication, LoanStatus
from app.services import loans
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user
from sqlmodel import select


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
    assert rows[0]["payment"] == 115_992 + 2000  # the installment includes a fixed insurance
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
    expense = session.exec(select(Expense)).one()
    expected = loans.by_year(loans.schedule(loan))[0]["deductible"]
    assert expense.amount_cents == expected and expense.spent_on == date(2025, 12, 31)
    assert "Dans les dépenses" in client.get(f"{base}/schedule").text


def _bank_loan(**extra):
    """Figures of a real bank table: 112 000 € at 2,58 % over 180 months, insurance 0,19 % a year on
    the remaining capital, funds released on 4 November, first installment on 5 December, 495 € of fees."""
    return _loan(amount_cents=11_200_000, rate_bp=258, duration_months=180, insurance_rate_mpct=190,
                 insurance_on_remaining=True, disbursed_on=date(2026, 11, 4), first_payment_on=date(2026, 12, 5),
                 fees_cents=49_500, **extra)


def test_schedule_matches_a_bank_table_to_the_cent():
    rows = loans.schedule(_bank_loan())
    release, first, second = rows[0], rows[1], rows[2]
    assert release["release"] and release["fees"] == 49_500 and release["date"] == date(2026, 11, 4)
    # Broken first period (31 days by /365): more interest, the same capital part as a regular month.
    assert (first["payment"], first["principal"], first["interest"], first["insurance"], first["remaining"]) == (
        76_574, 50_259, 24_542, 1773, 11_149_741)
    assert (second["payment"], second["principal"], second["interest"], second["insurance"], second["remaining"]) == (
        76_112, 50_375, 23_972, 1765, 11_099_366)
    assert rows[-1]["payment"] == 76_168 and rows[-1]["remaining"] == 0 and rows[-1]["date"] == date(2041, 11, 5)
    totals = loans.totals(rows)
    assert (totals["payment"], totals["interest"], totals["insurance"], totals["fees"]) == (
        13_750_178, 2_329_188, 171_490, 49_500)
    assert totals["installment"] == 76_112 and totals["months"] == 180
    year_2027 = loans.by_year(rows)[1]
    assert (year_2027["payment"], year_2027["principal"], year_2027["interest"], year_2027["insurance"]) == (
        913_344, 612_232, 280_460, 20_652)
    assert year_2027["remaining"] == 10_537_509
    first_year = loans.by_year(rows)[0]
    assert first_year["deductible"] == 24_542 + 1773 + 49_500  # interest, insurance and fees
    table = loans.with_year_totals(rows)
    assert table[2]["year_total"] and table[2]["year"] == 2026
    # The installment printed by the bank is recognised; another one is flagged.
    assert loans.check_payment(_bank_loan(monthly_payment_cents=76_112)) is None
    assert loans.check_payment(_bank_loan(monthly_payment_cents=75_000))["computed"] == 76_112


def test_insurance_on_the_initial_capital_is_fixed():
    rows = loans.schedule(_loan(insurance_rate_mpct=300, insurance_on_remaining=False))
    assert {row["insurance"] for row in rows} == {5000}  # 200 000 € × 0,30 % / 12


def test_finances_page_shows_the_year_of_each_loan(client_for, session):
    owner = create_user(session, "Claire")
    home = create_property(session, owner.id, parse_property_form(
        {"kind": "apartment", "name": "T2", "address": "1 rue X"}, owner, session))
    loan = _bank_loan(property_id=home.id)
    session.add(loan)
    session.commit()
    client = client_for(owner)
    page = client.get(f"/properties/{home.id}/finances?year=2027").text
    assert "Prêts 2027" in page and "3\u202f011,12 €" in page  # 2 804,60 + 206,52 deductible
    response = client.post(f"/properties/{home.id}/applications/{loan.id}/interest/2026"
                           f"?next=/properties/{home.id}/finances%3Fyear%3D2026", follow_redirects=False)
    assert response.headers["location"] == f"/properties/{home.id}/finances?year=2026"
    expense = session.exec(select(Expense)).one()
    assert expense.amount_cents == 75_815 and "frais de dossier" in expense.notes
    # The loan's details change: the recorded expense is offered for an update, then updated.
    loan.fees_cents = 0
    session.add(loan)
    session.commit()
    assert "Mettre à jour la dépense" in client.get(f"/properties/{home.id}/finances?year=2026").text
    client.post(f"/properties/{home.id}/applications/{loan.id}/interest/2026", follow_redirects=False)
    session.refresh(expense)
    assert expense.amount_cents == 75_815 - 49_500 and len(session.exec(select(Expense)).all()) == 1


def test_loan_form_saves_the_bank_details(client_for, session):
    owner = create_user(session, "Claire")
    home = create_property(session, owner.id, parse_property_form(
        {"kind": "apartment", "name": "T2", "address": "1 rue X"}, owner, session))
    loan = _loan(property_id=home.id, status=LoanStatus.OFFER)
    session.add(loan)
    session.commit()
    client = client_for(owner)
    response = client.post(f"/properties/{home.id}/applications/{loan.id}/edit", data={
        "status": "accepted", "amount": "112000", "rate": "2,58", "duration_months": "180",
        "insurance_rate": "0,19", "insurance_basis": "remaining", "fees": "495", "monthly_payment": "761.12",
        "disbursed_on": "2026-11-04", "first_payment_on": "2026-12-05"}, follow_redirects=False)
    assert response.status_code == 303
    session.refresh(loan)
    assert (loan.rate_bp, loan.insurance_rate_mpct, loan.fees_cents, loan.disbursed_on) == (
        258, 190, 49_500, date(2026, 11, 4))
    page = client.get(f"/properties/{home.id}/applications/{loan.id}/schedule").text
    assert "761,12" in page and "765,74" in page and "Total année 2027" in page and "diffère" not in page
    bad = client.post(f"/properties/{home.id}/applications/{loan.id}/edit", data={"status": "accepted", "rate": "abc"})
    assert bad.status_code == 400
