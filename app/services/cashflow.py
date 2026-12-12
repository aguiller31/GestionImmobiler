"""Net yield and cash-flow of a property for a year.

Net yield: rents excluding charges, minus the expenses the landlord keeps (not recoverable,
loan interest excluded because it is financing), over the purchase price.
Cash-flow: everything received (rents, charges, short stays) minus every expense except loan
interest, minus the year's loan payments (capital, interest and insurance) of accepted loans.
"""

from __future__ import annotations

from sqlmodel import Session, select

from app.models import ExpenseCategory, LoanApplication, LoanStatus, Property
from app.services import loans as loans_svc
from app.services.properties import acquisition_cost


def compute(session: Session, property_: Property, row: dict, expenses: list, year: int) -> dict:
    own = [e for e in expenses if e.property_id == property_.id and e.category != ExpenseCategory.LOAN_INTEREST]
    kept = sum(e.amount_cents for e in own if not e.recoverable)
    spent = sum(e.amount_cents for e in own)
    loan_payments = 0
    loans = session.exec(select(LoanApplication).where(
        LoanApplication.property_id == property_.id, LoanApplication.status == LoanStatus.ACCEPTED,
        LoanApplication.archived.is_(False),
    )).all()
    labels = {e.label: e.amount_cents for e in expenses
              if e.property_id == property_.id and e.category == ExpenseCategory.LOAN_INTEREST}
    loan_years = []
    for loan in loans:
        entry = loans_svc.year_entry(loan, year)
        if entry is not None:
            loan_payments += entry["payment"]  # capital, interest, insurance and fees
            label = loans_svc.expense_label(loan, year)
            loan_years.append({"loan": loan, "entry": entry, "recorded": label in labels,
                               "outdated": label in labels and labels[label] != entry["deductible"]})
    price = acquisition_cost(property_)
    net = row["rent"] + row["stays"] - kept
    cash = row["income"] - spent - loan_payments
    return {
        "net_yield": round(net * 100 / price, 2) if price else None,
        "net_income": net,
        "loan_payments": loan_payments,
        "has_loans": bool(loans),
        "loans": loan_years,
        "cash_flow": cash,
        "monthly": cash // 12,
    }


def real(session: Session, summary: dict) -> dict:
    """« Finances réelles »: the money that came in and went out in the year, per property and in
    total (1 query).

    The tax view counts the loan interest (deductible) among the expenses and leaves out the
    capital repaid, which is not a charge. Here every payment to the lender counts, capital
    included, and the interest recorded as an expense is not counted a second time. A property
    without a loan in the application keeps its « Intérêts d’emprunt » expenses, the only trace of
    its loan.
    """
    year = summary["year"]
    rows = summary["rows"]
    ids = [row["property"].id for row in rows]
    entries: dict[int, list[dict]] = {}
    if ids:
        for loan in session.exec(select(LoanApplication).where(
            LoanApplication.property_id.in_(ids), LoanApplication.status == LoanStatus.ACCEPTED,
            LoanApplication.archived.is_(False),
        )).all():
            entry = loans_svc.year_entry(loan, year)
            entries.setdefault(loan.property_id, [])
            if entry is not None:
                entries[loan.property_id].append(entry)
    keys = ("income", "paid", "principal", "interest", "insurance", "fees", "loan", "cash_flow")
    totals = dict.fromkeys(keys, 0)
    out = []
    for row in rows:
        pid = row["property"].id
        has_loans = pid in entries
        paid = sum(e.amount_cents for e in summary["expenses"] if e.property_id == pid
                   and not (has_loans and e.category == ExpenseCategory.LOAN_INTEREST))
        item = {"property": row["property"], "income": row["income"], "paid": paid, "has_loans": has_loans}
        for key in ("principal", "interest", "insurance", "fees"):
            item[key] = sum(entry[key] for entry in entries.get(pid, []))
        item["loan"] = sum(entry["payment"] for entry in entries.get(pid, []))
        item["cash_flow"] = item["income"] - paid - item["loan"]
        for key in keys:
            totals[key] += item[key]
        out.append(item)
    totals["monthly"] = totals["cash_flow"] // 12
    return {"rows": out, "totals": totals}
