"""Loan amortization (prêt amortissable à mensualités constantes) from a loan application:
monthly payment, schedule, yearly totals (interest is deductible from unfurnished rental income,
line 250 of form 2044), and the total cost of the loan.
"""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.models import LoanApplication


def _add_months(day: date, months: int) -> date:
    import calendar

    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def monthly_payment(amount_cents: int, rate_bp: int, months: int) -> int:
    """Constant monthly payment excluding insurance, in cents."""
    if months <= 0:
        raise ValueError("Durée invalide.")
    if rate_bp == 0:
        return -(-amount_cents // months)
    rate = Decimal(rate_bp) / Decimal(120_000)
    payment = Decimal(amount_cents) * rate / (1 - (1 + rate) ** -months)
    return int(payment.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def can_schedule(loan: LoanApplication) -> bool:
    return bool(loan.amount_cents and loan.rate_bp is not None and loan.duration_months)


def schedule(loan: LoanApplication, start: date | None = None) -> list[dict]:
    """One row per monthly payment: date, payment, interest, principal, insurance, remaining."""
    if not can_schedule(loan):
        return []
    start = start or loan.first_payment_on or loan.decided_on or loan.applied_on or date.today().replace(day=1)
    payment = loan.monthly_payment_cents or monthly_payment(loan.amount_cents, loan.rate_bp, loan.duration_months)
    insurance = loan.insurance_monthly_cents or 0
    remaining = loan.amount_cents
    rows = []
    for number in range(1, loan.duration_months + 1):
        interest = int((Decimal(remaining) * loan.rate_bp / 120_000).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        principal = payment - interest
        if number == loan.duration_months or principal > remaining:
            principal = remaining
        remaining -= principal
        rows.append({
            "number": number, "date": _add_months(start, number - 1), "payment": principal + interest,
            "interest": interest, "principal": principal, "insurance": insurance, "remaining": remaining,
        })
        if remaining <= 0:
            break
    return rows


def by_year(rows: list[dict]) -> list[dict]:
    years: dict[int, dict] = {}
    for row in rows:
        entry = years.setdefault(row["date"].year, {"year": row["date"].year, "payment": 0, "interest": 0,
                                                     "principal": 0, "insurance": 0, "remaining": 0, "months": 0})
        for key in ("payment", "interest", "principal", "insurance"):
            entry[key] += row[key]
        entry["remaining"] = row["remaining"]
        entry["months"] += 1
    return list(years.values())


def totals(rows: list[dict]) -> dict:
    interest = sum(row["interest"] for row in rows)
    insurance = sum(row["insurance"] for row in rows)
    return {"interest": interest, "insurance": insurance, "cost": interest + insurance,
            "payment": rows[0]["payment"] if rows else 0, "months": len(rows),
            "end": rows[-1]["date"] if rows else None}


def schedule_csv(rows: list[dict]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(["Échéance", "Date", "Mensualité", "Intérêts", "Capital", "Assurance", "Capital restant dû"])
    euros = lambda cents: f"{cents / 100:.2f}".replace(".", ",")  # noqa: E731
    for row in rows:
        writer.writerow([row["number"], row["date"].strftime("%d/%m/%Y"), euros(row["payment"]), euros(row["interest"]),
                         euros(row["principal"]), euros(row["insurance"]), euros(row["remaining"])])
    return out.getvalue()
