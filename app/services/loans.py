"""Loan amortization (prêt amortissable à échéances constantes) from a loan application.

Computed the way French banks print their « tableau d'amortissement »:
- interest of a month on the capital remaining before the installment (rate / 12);
- borrower insurance either on the remaining capital (a yearly rate: it decreases and is part
  of a constant installment) or a fixed amount (a rate on the initial capital, or an amount);
- a first, broken period between the release of funds and the first installment: its interest
  is counted by days (/ 365) and only changes the first installment;
- fees (application, guarantee) paid at the release of funds;
- the last installment absorbs the roundings.
Interest, insurance and fees are deductible from unfurnished rental income (line 250 of 2044).
"""

from __future__ import annotations

import calendar
import csv
import io
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.models import LoanApplication

YEAR_KEYS = ("payment", "principal", "interest", "insurance", "fees")


def _round(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _add_months(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def _annuity(amount_cents: int, monthly_rate: Decimal, months: int) -> int:
    if months <= 0:
        raise ValueError("Durée invalide.")
    if monthly_rate == 0:
        return -(-amount_cents // months)
    return _round(Decimal(amount_cents) * monthly_rate / (1 - (1 + monthly_rate) ** -months))


def monthly_payment(amount_cents: int, rate_bp: int, months: int) -> int:
    """Constant monthly payment of capital and interest (no insurance), in cents."""
    return _annuity(amount_cents, Decimal(rate_bp) / Decimal(120_000), months)


def can_schedule(loan: LoanApplication) -> bool:
    return bool(loan.amount_cents and loan.rate_bp is not None and loan.duration_months)


def _insurance_rate(loan: LoanApplication) -> Decimal:
    """Monthly insurance rate (0 without a rate)."""
    return Decimal(loan.insurance_rate_mpct or 0) / Decimal(12 * 100_000)


def on_remaining(loan: LoanApplication) -> bool:
    return bool(loan.insurance_rate_mpct) and loan.insurance_on_remaining


def installment(loan: LoanApplication) -> int:
    """The constant installment the bank takes each month, insurance included."""
    rate = Decimal(loan.rate_bp) / Decimal(120_000)
    if on_remaining(loan):
        return _annuity(loan.amount_cents, rate + _insurance_rate(loan), loan.duration_months)
    return _annuity(loan.amount_cents, rate, loan.duration_months) + fixed_insurance(loan)


def fixed_insurance(loan: LoanApplication) -> int:
    if loan.insurance_rate_mpct:
        return 0 if loan.insurance_on_remaining else _round(loan.amount_cents * _insurance_rate(loan))
    return loan.insurance_monthly_cents or 0


def first_due(loan: LoanApplication) -> date:
    if loan.first_payment_on:
        return loan.first_payment_on
    if loan.disbursed_on:
        return _add_months(loan.disbursed_on, 1)
    return loan.decided_on or loan.applied_on or date.today().replace(day=1)


def schedule(loan: LoanApplication) -> list[dict]:
    """The release of funds (row 0, when its date or fees are known) and one row per installment.

    Each row: number, date, payment (what is taken, insurance and fees included), principal,
    interest, insurance, fees, cumulated interest, remaining capital.
    """
    if not can_schedule(loan):
        return []
    rate = Decimal(loan.rate_bp) / Decimal(120_000)
    insurance_rate = _insurance_rate(loan) if on_remaining(loan) else Decimal(0)
    fixed = fixed_insurance(loan)
    total = installment(loan)
    start = first_due(loan)
    remaining = loan.amount_cents
    rows: list[dict] = []
    fees = loan.fees_cents or 0
    if loan.disbursed_on or fees:
        rows.append({"number": 0, "release": True, "date": loan.disbursed_on or _add_months(start, -1),
                     "payment": fees, "principal": 0, "interest": 0, "insurance": 0, "fees": fees,
                     "interest_total": 0, "remaining": remaining})
    interest_total = 0
    for number in range(1, loan.duration_months + 1):
        interest = _round(remaining * rate)
        insurance = _round(remaining * insurance_rate) if insurance_rate else fixed
        principal = total - interest - insurance
        if number == loan.duration_months or principal > remaining:
            principal = remaining
        if number == 1 and loan.disbursed_on and loan.disbursed_on < start:
            # Broken first period: interest by days, the capital part stays that of a regular month.
            days = (start - loan.disbursed_on).days
            interest = _round(Decimal(remaining) * Decimal(loan.rate_bp) / Decimal(10_000) * days / 365)
        remaining -= principal
        interest_total += interest
        rows.append({
            "number": number, "release": False, "date": _add_months(start, number - 1),
            "payment": principal + interest + insurance, "principal": principal, "interest": interest,
            "insurance": insurance, "fees": 0, "interest_total": interest_total, "remaining": remaining,
        })
        if remaining <= 0:
            break
    return rows


def installments(rows: list[dict]) -> list[dict]:
    return [row for row in rows if not row["release"]]


def by_year(rows: list[dict]) -> list[dict]:
    years: dict[int, dict] = {}
    for row in rows:
        entry = years.setdefault(row["date"].year, {"year": row["date"].year, "months": 0, "remaining": 0,
                                                     **{key: 0 for key in YEAR_KEYS}})
        for key in YEAR_KEYS:
            entry[key] += row[key]
        entry["remaining"] = row["remaining"]
        entry["months"] += 0 if row["release"] else 1
        entry["deductible"] = entry["interest"] + entry["insurance"] + entry["fees"]
    return list(years.values())


def expense_label(loan: LoanApplication, year: int) -> str:
    """Label of the expense holding a year's deductible loan costs (one per loan and year)."""
    return f"Intérêts d’emprunt {year} — {loan.bank_name}"[:200]


def year_entry(loan: LoanApplication, year: int) -> dict | None:
    return next((entry for entry in by_year(schedule(loan)) if entry["year"] == year), None)


def totals(rows: list[dict]) -> dict:
    due = installments(rows)
    sums = {key: sum(row[key] for row in rows) for key in YEAR_KEYS}
    return {**sums, "cost": sums["interest"] + sums["insurance"] + sums["fees"],
            "installment": due[1]["payment"] if len(due) > 1 else (due[0]["payment"] if due else 0),
            "first": due[0] if due else None, "months": len(due), "end": due[-1]["date"] if due else None}


def with_year_totals(rows: list[dict]) -> list[dict]:
    """The rows with a « Total année » line after each year's last row, as on a bank's table."""
    out: list[dict] = []
    years = {entry["year"]: entry for entry in by_year(rows)}
    for index, row in enumerate(rows):
        out.append(row)
        last_of_year = index + 1 == len(rows) or rows[index + 1]["date"].year != row["date"].year
        if last_of_year:
            out.append({"year_total": True, **years[row["date"].year]})
    return out


def check_payment(loan: LoanApplication) -> dict | None:
    """When the installment typed from the offer differs from the computed one, both values."""
    if not loan.monthly_payment_cents or not can_schedule(loan):
        return None
    computed = installment(loan)
    without = computed - fixed_insurance(loan) if not on_remaining(loan) else None
    if abs(loan.monthly_payment_cents - computed) <= 100 or (without and abs(loan.monthly_payment_cents - without) <= 100):
        return None
    return {"typed": loan.monthly_payment_cents, "computed": computed}


def schedule_csv(rows: list[dict]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(["Échéance", "Date", "Montant échéance", "Capital amorti", "Intérêts", "Intérêts cumulés",
                     "Assurance", "Frais", "Capital restant dû"])
    euros = lambda cents: f"{cents / 100:.2f}".replace(".", ",")  # noqa: E731
    for row in rows:
        writer.writerow([
            "Déblocage" if row["release"] else row["number"], row["date"].strftime("%d/%m/%Y"),
            euros(row["payment"]), euros(row["principal"]), euros(row["interest"]), euros(row["interest_total"]),
            euros(row["insurance"]), euros(row["fees"]), euros(row["remaining"]),
        ])
    return out.getvalue()
