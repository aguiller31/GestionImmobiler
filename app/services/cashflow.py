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


def compute(session: Session, property_: Property, row: dict, expenses: list, year: int) -> dict:
    own = [e for e in expenses if e.property_id == property_.id and e.category != ExpenseCategory.LOAN_INTEREST]
    kept = sum(e.amount_cents for e in own if not e.recoverable)
    spent = sum(e.amount_cents for e in own)
    loan_payments = 0
    loans = session.exec(select(LoanApplication).where(
        LoanApplication.property_id == property_.id, LoanApplication.status == LoanStatus.ACCEPTED,
        LoanApplication.archived.is_(False),
    )).all()
    for loan in loans:
        for entry in loans_svc.by_year(loans_svc.schedule(loan)):
            if entry["year"] == year:
                loan_payments += entry["payment"] + entry["insurance"]
    price = property_.purchase_price_cents
    net = row["rent"] + row["stays"] - kept
    cash = row["income"] - spent - loan_payments
    return {
        "net_yield": round(net * 100 / price, 2) if price else None,
        "net_income": net,
        "loan_payments": loan_payments,
        "has_loans": bool(loans),
        "cash_flow": cash,
        "monthly": cash // 12,
    }
