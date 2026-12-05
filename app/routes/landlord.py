"""Landlord tools: rent receipts, rent revisions, expenses and yearly summary,
tasks and the agenda of deadlines (with an .ics export)."""

import calendar
from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlmodel import Session, select

from app.db import get_session
from app.models import Document, RentPayment
from app.routes.web import (
    _member_property,
    _member_tenant,
    _render,
    _render_tenant_list_update,
    _require_user,
    euros,
    templates,
)
from app.services import agenda as agenda_svc
from app.services import finances as finances_svc
from app.services import rent as rent_svc
from app.services import revisions as revisions_svc
from app.services.activity import log_activity
from app.services.properties import list_user_properties

router = APIRouter()

MIN_YEAR = 1990
MAX_YEAR = 2100


def _year(raw: str | None) -> int:
    today = date.today()
    if raw and raw.isdigit() and MIN_YEAR <= int(raw) <= MAX_YEAR:
        return int(raw)
    return today.year


def _safe_next(raw, default: str) -> str:
    target = str(raw or "").strip()
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        return default
    return target


# ------------------------------------------------------------- rent receipts


@router.get("/properties/{property_id}/tenants/{tenant_id}/receipts/{month}", response_class=HTMLResponse)
def rent_receipt(
    property_id: int, tenant_id: int, month: str, request: Request,
    session: Session = Depends(get_session),
):
    """Printable rent receipt (quittance) for a month checked as paid."""
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    try:
        first_day = rent_svc.parse_month(month)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    payment = session.exec(
        select(RentPayment).where(
            RentPayment.tenant_id == tenant.id,
            RentPayment.month == month,
            RentPayment.is_paid.is_(True),
        )
    ).first()
    if payment is None:
        raise HTTPException(
            status_code=404,
            detail="Ce mois n’est pas marqué comme payé : cochez-le d’abord pour éditer la quittance.",
        )
    rent_cents, charges_cents = rent_svc.paid_amounts(payment, tenant)
    last_day = date(first_day.year, first_day.month, calendar.monthrange(first_day.year, first_day.month)[1])
    return _render(
        request, "rent_receipt.html", session,
        property=property_, tenant=tenant, payment=payment, landlord=user,
        month_label=rent_svc.month_label(first_day), first_day=first_day, last_day=last_day,
        rent_cents=rent_cents, charges_cents=charges_cents,
        issued_on=date.today(),
    )


# ------------------------------------------------------------ rent revision


@router.post("/properties/{property_id}/tenants/{tenant_id}/revision")
async def revise_rent(
    property_id: int, tenant_id: int, request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    form = await request.form()
    try:
        irl_old = revisions_svc.parse_index(str(form.get("irl_old", "")), "Ancien indice")
        irl_new = revisions_svc.parse_index(str(form.get("irl_new", "")), "Nouvel indice")
        raw_date = str(form.get("effective_date", "")).strip()
        try:
            effective = date.fromisoformat(raw_date) if raw_date else date.today()
        except ValueError as exc:
            raise ValueError("La date d’application est invalide.") from exc
        old_rent = tenant.rent_cents
        revision = revisions_svc.apply_revision(
            session, tenant, irl_old=irl_old, irl_new=irl_new,
            effective_date=effective, user_id=user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_activity(
        session, property_id, user.id, "rent_revision",
        f"Loyer révisé pour {tenant.name} : {euros(old_rent)} € → {euros(revision.new_rent_cents)} €",
        "tenant", tenant.id,
    )
    if request.headers.get("HX-Request"):
        return _render_tenant_list_update(request, property_, session, user.id)
    return RedirectResponse(f"/properties/{property_id}#tenant-{tenant.id}", status_code=303)


# --------------------------------------------------------- finances/expenses


def _summary_for(session: Session, user_id: int, year: int, property_id: int | None = None):
    properties = list_user_properties(session, user_id)
    if property_id is not None:
        properties = [item for item in properties if item.id == property_id]
    return finances_svc.yearly_summary(session, properties, year)


@router.get("/finances", response_class=HTMLResponse)
def finances_page(request: Request, year: str | None = None, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    selected = _year(year)
    summary = _summary_for(session, user.id, selected)
    return _render(
        request, "finances.html", session,
        summary=summary, year=selected, years=range(date.today().year, date.today().year - 8, -1),
        property=None,
    )


@router.get("/finances.csv")
def finances_csv(request: Request, year: str | None = None, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    selected = _year(year)
    content = "﻿" + finances_svc.summary_csv(_summary_for(session, user.id, selected))
    return Response(
        content, media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="bilan-{selected}.csv"'},
    )


@router.get("/properties/{property_id}/finances", response_class=HTMLResponse)
def property_finances_page(
    property_id: int, request: Request, year: str | None = None,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    selected = _year(year)
    summary = finances_svc.yearly_summary(session, [property_], selected)
    documents = session.exec(
        select(Document)
        .where(Document.property_id == property_id, Document.trashed_at.is_(None))
        .order_by(Document.doc_date.desc(), Document.id.desc())
        .limit(200)
    ).all()
    return _render(
        request, "finances.html", session,
        summary=summary, year=selected, years=range(date.today().year, date.today().year - 8, -1),
        property=property_, documents=documents, categories=finances_svc.CATEGORY_LABELS,
        today=date.today(), error=request.query_params.get("error"),
    )


@router.post("/properties/{property_id}/expenses")
async def add_expense(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    form = await request.form()
    try:
        values = finances_svc.parse_expense_form(form, session, property_id)
    except ValueError as exc:
        return RedirectResponse(
            f"/properties/{property_id}/finances?error={quote(str(exc))}#expense-form", status_code=303
        )
    expense = finances_svc.add_expense(session, property_id, user.id, values)
    log_activity(
        session, property_id, user.id, "expense_add",
        f"Dépense ajoutée : {expense.label} ({euros(expense.amount_cents)} €)", "expense", expense.id,
    )
    return RedirectResponse(
        f"/properties/{property_id}/finances?year={expense.spent_on.year}#expenses", status_code=303
    )


@router.post("/properties/{property_id}/expenses/{expense_id}/delete")
def delete_expense(property_id: int, expense_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    try:
        expense = finances_svc.get_expense(session, property_id, expense_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    year, label = expense.spent_on.year, expense.label
    finances_svc.delete_expense(session, expense)
    log_activity(session, property_id, user.id, "expense_delete", f"Dépense supprimée : {label}", "expense", expense_id)
    return RedirectResponse(f"/properties/{property_id}/finances?year={year}#expenses", status_code=303)


# --------------------------------------------------------------------- tasks


def _task_list(request: Request, session: Session, property_):
    return templates.TemplateResponse(
        request=request, name="partials/task_list.html",
        context={"property": property_, "tasks": agenda_svc.list_tasks(session, property_.id),
                 "today": date.today()},
    )


def _task_response(request: Request, session: Session, property_):
    if request.headers.get("HX-Request"):
        return _task_list(request, session, property_)
    return RedirectResponse(f"/properties/{property_.id}#sec-tasks", status_code=303)


@router.post("/properties/{property_id}/tasks")
async def add_task(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    form = await request.form()
    try:
        values = agenda_svc.parse_task_form(form)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    task = agenda_svc.add_task(session, property_id, user.id, values)
    log_activity(session, property_id, user.id, "task_add", f"Tâche ajoutée : {task.title}", "task", task.id)
    return _task_response(request, session, property_)


@router.post("/properties/{property_id}/tasks/{task_id}/done")
async def toggle_task(property_id: int, task_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    try:
        task = agenda_svc.get_task(session, property_id, task_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    form = await request.form()
    done = str(form.get("done", "1")) in {"1", "true", "on"}
    agenda_svc.set_task_done(session, task, done)
    if done:
        log_activity(session, property_id, user.id, "task_done", f"Tâche terminée : {task.title}", "task", task.id)
    return _task_response(request, session, property_)


@router.post("/properties/{property_id}/tasks/{task_id}/delete")
def delete_task(property_id: int, task_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    try:
        task = agenda_svc.get_task(session, property_id, task_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    agenda_svc.delete_task(session, task)
    return _task_response(request, session, property_)


# -------------------------------------------------------------------- agenda


@router.get("/agenda", response_class=HTMLResponse)
def agenda_page(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    items = agenda_svc.upcoming(session, list_user_properties(session, user.id), horizon_days=90)
    return _render(
        request, "agenda.html", session,
        items=items, kind_labels=agenda_svc.KIND_LABELS, today=date.today(),
    )


@router.get("/agenda.ics")
def agenda_ics(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    items = agenda_svc.upcoming(session, list_user_properties(session, user.id), horizon_days=365)
    return Response(
        agenda_svc.to_ics(items, str(request.base_url)),
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="echeances.ics"'},
    )


# ------------------------------------------------------ landlord address


@router.post("/settings/account/address")
async def save_landlord_address(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    form = await request.form()
    address = str(form.get("postal_address", "")).strip()
    if len(address) > 300:
        raise HTTPException(status_code=400, detail="L’adresse ne peut pas dépasser 300 caractères.")
    user.postal_address = address or None
    session.add(user)
    session.commit()
    return RedirectResponse(
        _safe_next(form.get("next"), "/settings/account#landlord-title"), status_code=303
    )
