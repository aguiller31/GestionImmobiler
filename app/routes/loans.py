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


def _euros(cents: int) -> str:
    return f"{cents / 100:.2f}".replace(".", ",") + " €"


def _notes(entry: dict) -> str:
    parts = [f"intérêts {_euros(entry['interest'])}", f"assurance {_euros(entry['insurance'])}"]
    if entry["fees"]:
        parts.append(f"frais de dossier et de garantie {_euros(entry['fees'])}")
    return "D’après le tableau d’amortissement : " + ", ".join(parts) + "."


_label = loans_svc.expense_label


@router.get("/properties/{property_id}/applications/{loan_id}/schedule", response_class=HTMLResponse)
def schedule_page(property_id: int, loan_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    loan = _loan(session, property_id, loan_id)
    rows = loans_svc.schedule(loan)
    years = loans_svc.by_year(rows)
    recorded = {
        expense.label: expense.amount_cents for expense in session.exec(select(Expense).where(
            Expense.property_id == property_id, Expense.category == ExpenseCategory.LOAN_INTEREST)).all()
    }
    return _render(
        request, "loan_schedule.html", session, property=property_, loan=loan, rows=rows, years=years,
        table=loans_svc.with_year_totals(rows), totals=loans_svc.totals(rows),
        recorded={y["year"]: recorded[_label(loan, y["year"])] == y["deductible"]
                  for y in years if _label(loan, y["year"]) in recorded},
        payment_check=loans_svc.check_payment(loan), on_remaining=loans_svc.on_remaining(loan),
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
    """Add the year's interest, insurance and fees to the property's expenses (deductible, line 250)."""
    user = _require_user(request, session)
    _editable_property(session, property_id, user.id)
    loan = _loan(session, property_id, loan_id)
    entry = loans_svc.year_entry(loan, year)
    if entry is None:
        raise HTTPException(status_code=404, detail="Aucune échéance cette année-là.")
    label = _label(loan, year)
    exists = session.exec(select(Expense).where(Expense.property_id == property_id, Expense.label == label)).first()
    if exists is not None and exists.amount_cents != entry["deductible"]:
        # Recorded before the loan's details changed (rate, insurance, fees): bring it up to date.
        exists.amount_cents, exists.notes = entry["deductible"], _notes(entry)
        session.add(exists)
        session.commit()
        log_activity(session, property_id, user.id, "expense", f"{label} (mis à jour)")
    if exists is None:
        session.add(Expense(
            property_id=property_id, spent_on=date(year, 12, 31), category=ExpenseCategory.LOAN_INTEREST,
            label=label, amount_cents=entry["deductible"],
            notes=_notes(entry),
        ))
        session.commit()
        log_activity(session, property_id, user.id, "expense", label)
    back = request.query_params.get("next", "")
    if not back.startswith(f"/properties/{property_id}/"):
        back = f"/properties/{property_id}/applications/{loan_id}/schedule"
    return RedirectResponse(back, status_code=303)
