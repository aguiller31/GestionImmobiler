"""Amortization schedule of a loan application, and its yearly interest as an expense."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlmodel import Session, select

from app.db import get_session
from app.models import Expense, ExpenseCategory, LoanApplication
from app.routes.web import _editable_property, _member_property, _render, _require_user
from app.services import loans as loans_svc
from app.services.activity import log_activity

router = APIRouter()


def _loan(session: Session, property_id: int, loan_id: int) -> LoanApplication:
    loan = session.get(LoanApplication, loan_id)
    if loan is None or loan.property_id != property_id:
        raise HTTPException(status_code=404, detail="Demande de prêt introuvable")
    if not loans_svc.can_schedule(loan):
        raise HTTPException(status_code=400, detail="Indiquez le montant, le taux et la durée du prêt.")
    return loan


def _label(loan: LoanApplication, year: int) -> str:
    return f"Intérêts d’emprunt {year} — {loan.bank_name}"[:200]


@router.get("/properties/{property_id}/applications/{loan_id}/schedule", response_class=HTMLResponse)
def schedule_page(property_id: int, loan_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    loan = _loan(session, property_id, loan_id)
    rows = loans_svc.schedule(loan)
    years = loans_svc.by_year(rows)
    recorded = {
        expense.label for expense in session.exec(select(Expense).where(
            Expense.property_id == property_id, Expense.category == ExpenseCategory.LOAN_INTEREST)).all()
    }
    return _render(
        request, "loan_schedule.html", session, property=property_, loan=loan, rows=rows, years=years,
        totals=loans_svc.totals(rows), recorded={y["year"] for y in years if _label(loan, y["year"]) in recorded},
        computed_payment=loans_svc.monthly_payment(loan.amount_cents, loan.rate_bp, loan.duration_months),
        this_year=date.today().year,
    )


@router.get("/properties/{property_id}/applications/{loan_id}/schedule.csv")
def schedule_csv(property_id: int, loan_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    loan = _loan(session, property_id, loan_id)
    return Response("﻿" + loans_svc.schedule_csv(loans_svc.schedule(loan)), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="tableau-amortissement.csv"'})


@router.post("/properties/{property_id}/applications/{loan_id}/interest/{year}")
def record_interest(property_id: int, loan_id: int, year: int, request: Request, session: Session = Depends(get_session)):
    """Add the year's interest and insurance to the property's expenses (deductible, line 250)."""
    user = _require_user(request, session)
    _editable_property(session, property_id, user.id)
    loan = _loan(session, property_id, loan_id)
    entry = next((y for y in loans_svc.by_year(loans_svc.schedule(loan)) if y["year"] == year), None)
    if entry is None:
        raise HTTPException(status_code=404, detail="Aucune échéance cette année-là.")
    label = _label(loan, year)
    exists = session.exec(select(Expense).where(Expense.property_id == property_id, Expense.label == label)).first()
    if exists is None:
        session.add(Expense(
            property_id=property_id, spent_on=date(year, 12, 31), category=ExpenseCategory.LOAN_INTEREST,
            label=label, amount_cents=entry["interest"] + entry["insurance"],
            notes="Intérêts et assurance emprunteur, d’après le tableau d’amortissement.",
        ))
        session.commit()
        log_activity(session, property_id, user.id, "expense", label)
    return RedirectResponse(f"/properties/{property_id}/applications/{loan_id}/schedule", status_code=303)
