"""Landlord tools: rent receipts, partial payments, rent revisions, expenses,
yearly summary, charge regularisation, tasks and the agenda of deadlines (with an .ics export)."""

from datetime import date
from html import escape
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlmodel import Session, select

from app.db import get_session
from app.models import Document, EventKind, ExpenseCategory, RentPayment
from app.routes.web import (
    EVENT_LABELS,
    _editable_property,
    _member_property,
    _member_tenant,
    _render,
    _render_tenant_list_update,
    _require_user,
    euros,
    templates,
)
from app.config import settings
from app.services import agenda as agenda_svc
from app.services import checklists
from app.services import file_pack, rent_mail
from app.services import calendar_sync
from app.services import charges as charges_svc
from app.services import finances as finances_svc
from app.services import rent as rent_svc
from app.services import revision_letter
from app.services import revisions as revisions_svc
from app.services import signature as signature_svc
from app.services.activity import log_activity
from app.services.properties import list_user_properties
from app.services.tenancy import parse_event_form, save_event
from app.services.formatting import s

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
    return _render(request, "rent_receipt.html", session, **_receipt_data(session, property_, tenant, month, user))


def _receipt_data(session, property_, tenant, month, user) -> dict:
    try:
        return rent_mail.receipt_data(session, property_, tenant, month, user)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/properties/{property_id}/tenants/{tenant_id}/receipts/{month}/pdf")
def rent_receipt_pdf(
    property_id: int, tenant_id: int, month: str, request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    data = _receipt_data(session, property_, tenant, month, user)
    word = "recu" if data["partial"] else "quittance"
    return Response(
        rent_mail.receipt_pdf(data), media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{word}-{month}.pdf"'},
    )


@router.post("/properties/{property_id}/tenants/{tenant_id}/receipts/{month}/send", response_class=HTMLResponse)
def rent_receipt_send(
    property_id: int, tenant_id: int, month: str, request: Request,
    session: Session = Depends(get_session),
):
    """Send the receipt by e-mail to the tenant (HTMX: replaces the button)."""
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    try:
        row = rent_mail.send_receipt(session, user, property_, tenant, month, timeout=settings.mail_timeout_sec)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_activity(session, property_id, user.id, "rent_mail", f"Quittance {month} envoyée à {row.recipient}", "tenant", tenant.id)
    return HTMLResponse(f'<small class="muted">Envoyée à {escape(row.recipient)}</small>')


@router.post("/properties/{property_id}/tenants/{tenant_id}/notice/send", response_class=HTMLResponse)
async def rent_notice_send(
    property_id: int, tenant_id: int, request: Request,
    session: Session = Depends(get_session),
):
    """Send the payment notice of the next due month (or the « month » field)."""
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    form = await request.form()
    month = str(form.get("month", "")) or rent_mail.next_notice_month(tenant, date.today())
    try:
        row = rent_mail.send_notice(session, user, property_, tenant, month, timeout=settings.mail_timeout_sec)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    label = rent_svc.month_label(rent_svc.parse_month(month))
    log_activity(session, property_id, user.id, "rent_mail", f"Avis d’échéance {label} envoyé à {row.recipient}", "tenant", tenant.id)
    return HTMLResponse(f'<small class="muted">Avis d’échéance de {escape(label)} envoyé à {escape(row.recipient)}</small>')


@router.get("/properties/{property_id}/tenants/{tenant_id}/reminders/{level}/pdf")
def rent_reminder_pdf(
    property_id: int, tenant_id: int, level: str, request: Request,
    session: Session = Depends(get_session),
):
    """Printable reminder or formal notice for the overdue rents of a lease."""
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    if level not in rent_mail.REMINDER_LEVELS:
        raise HTTPException(status_code=404, detail="Type de relance inconnu.")
    try:
        data = rent_mail.reminder_data(session, property_, tenant, user)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    name = "mise-en-demeure" if level == "formal" else "rappel-loyer"
    return Response(
        rent_mail.reminder_pdf(level, data), media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{name}-{date.today().isoformat()}.pdf"'},
    )


@router.post("/properties/{property_id}/tenants/{tenant_id}/reminders/{level}/send", response_class=HTMLResponse)
def rent_reminder_send(
    property_id: int, tenant_id: int, level: str, request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    try:
        row = rent_mail.send_reminder(session, user, property_, tenant, level, timeout=settings.mail_timeout_sec)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    label = rent_mail.REMINDER_LEVELS[level]
    log_activity(session, property_id, user.id, "rent_mail", f"{label} envoyée à {row.recipient}", "tenant", tenant.id)
    return HTMLResponse(f'<small class="muted">{escape(label)} envoyée à {escape(row.recipient)}</small>')


# ------------------------------------------------------- partial payments


@router.post("/properties/{property_id}/tenants/{tenant_id}/rent-received")
async def record_rent_amount_form(
    property_id: int, tenant_id: int, request: Request,
    session: Session = Depends(get_session),
):
    """Same as below, with the month chosen in the form (``month`` field)."""
    form = await request.form()
    return _record_amount(property_id, tenant_id, str(form.get("month", "")), request, session, form)


@router.post("/properties/{property_id}/tenants/{tenant_id}/rent/{month}/amount")
async def record_rent_amount(
    property_id: int, tenant_id: int, month: str, request: Request,
    session: Session = Depends(get_session),
):
    """Record money received for a month: ``mode=add`` (default) adds one more
    transfer, ``mode=total`` sets the total received (0 clears the month)."""
    form = await request.form()
    return _record_amount(property_id, tenant_id, month, request, session, form)


def _record_amount(property_id, tenant_id, month, request, session, form):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    add = str(form.get("mode", "add")) != "total"
    try:
        amount = charges_svc.parse_amount(form.get("amount"), "montant reçu")
        if add and amount == 0:
            raise ValueError("Indiquez le montant reçu (supérieur à zéro).")
        row = rent_svc.set_received(session, tenant, month, amount, user.id, add=add)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    label = rent_svc.month_label(rent_svc.parse_month(month))
    due = rent_svc.total_due(row, tenant)
    state = "complet" if row.is_paid else f"{euros(row.received_cents or 0)} € reçus sur {euros(due)} €"
    log_activity(
        session, property_id, user.id, "rent_payment",
        f"Paiement de {label} enregistré ({state}) : {tenant.name}", "tenant", tenant.id,
    )
    if request.headers.get("HX-Request"):
        return _render_tenant_list_update(request, property_, session, user.id)
    return RedirectResponse(
        _safe_next(form.get("next"), f"/properties/{property_id}#tenant-{tenant.id}"), status_code=303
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
        irl_quarter, irl_year = revisions_svc.parse_quarter(str(form.get("irl_quarter", "")), str(form.get("irl_year", "")))
        raw_date = str(form.get("effective_date", "")).strip()
        try:
            effective = date.fromisoformat(raw_date) if raw_date else date.today()
        except ValueError as exc:
            raise ValueError("La date d’application est invalide.") from exc
        old_rent = tenant.rent_cents
        revision = revisions_svc.apply_revision(
            session, tenant, irl_old=irl_old, irl_new=irl_new,
            effective_date=effective, user_id=user.id, irl_quarter=irl_quarter, irl_year=irl_year,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_activity(
        session, property_id, user.id, "rent_revision",
        f"Loyer révisé pour {tenant.name} : {euros(old_rent)} € → {euros(revision.new_rent_cents)} €",
        "tenant", tenant.id,
    )
    if request.headers.get("HX-Request"):
        return _render_tenant_list_update(request, property_, session, user.id, just_revised=tenant.id)
    return RedirectResponse(f"/properties/{property_id}?revised={tenant.id}#tenant-{tenant.id}", status_code=303)


@router.get("/properties/{property_id}/tenants/{tenant_id}/revisions/{revision_id}/letter.pdf")
def revision_letter_pdf(property_id: int, tenant_id: int, revision_id: int, request: Request,
                        session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    try:
        revision = revisions_svc.get(session, tenant.id, revision_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    pdf = revision_letter.letter_pdf(property_, tenant, revision, user)
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": f'inline; filename="{revision_letter.filename(revision)}"'})


@router.post("/properties/{property_id}/tenants/{tenant_id}/revisions/{revision_id}/draft", response_class=HTMLResponse)
def revision_letter_draft(property_id: int, tenant_id: int, revision_id: int, request: Request,
                          session: Session = Depends(get_session)):
    """Save the e-mail with the letter attached in the user's drafts; answer with a link to them."""
    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    try:
        revision = revisions_svc.get(session, tenant.id, revision_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    try:
        url = revision_letter.save_draft(session, user, property_, tenant, revision)
    except ValueError as exc:
        return HTMLResponse(f'<span class="revision-draft error" role="alert">{escape(str(exc))}</span>')
    log_activity(session, property_id, user.id, "rent_revision",
                 f"Lettre de révision du loyer préparée en brouillon pour {tenant.name}", "tenant", tenant.id)
    link = (f' <a href="{escape(url)}" target="_blank" rel="noopener">Ouvrir le brouillon dans Gmail</a>'
            if url else " Ouvrez le dossier « Brouillons » de votre messagerie pour le relire et l’envoyer.")
    to = "" if tenant.email else " (sans destinataire : ajoutez l’adresse du locataire)"
    return HTMLResponse(f'<span class="revision-draft" role="status">Brouillon enregistré avec la lettre en pièce jointe{to}.{link}</span>')


@router.post("/properties/{property_id}/tenants/{tenant_id}/insurance")
async def tenant_insurance_received(
    property_id: int, tenant_id: int, request: Request,
    session: Session = Depends(get_session),
):
    """The tenant's home insurance certificate was received (today, or the date given)."""
    from app.services import tenant_insurance  # noqa: PLC0415

    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    form = await request.form()
    try:
        raw = str(form.get("received_on", "")).strip()
        tenant_insurance.record(session, tenant, date.fromisoformat(raw) if raw else date.today())
    except ValueError as exc:
        detail = str(exc) if "attestation" in str(exc) else "Date de réception invalide."
        raise HTTPException(status_code=400, detail=detail) from exc
    message = f"Attestation d’assurance de {tenant.name} reçue le {tenant.insurance_checked_on.strftime('%d/%m/%Y')}"
    log_activity(session, property_id, user.id, "tenant_insurance", message, "tenant", tenant.id)
    if request.headers.get("HX-Request"):
        return _render_tenant_list_update(request, property_, session, user.id)
    return RedirectResponse(
        _safe_next(form.get("next"), f"/properties/{property_id}#tenant-{tenant.id}"), status_code=303
    )


@router.post("/properties/{property_id}/tenants/{tenant_id}/revision/skip")
async def skip_revision(
    property_id: int, tenant_id: int, request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    form = await request.form()
    undo = str(form.get("undo", "")) == "1"
    if undo:
        if tenant.revision_skipped_on is None:
            raise HTTPException(status_code=400, detail="Aucune révision ignorée pour ce bail.")
        skipped = tenant.revision_skipped_on
        revisions_svc.undo_skip_revision(session, tenant)
        message = f"Révision du loyer du {skipped.strftime('%d/%m/%Y')} à nouveau proposée pour {tenant.name}"
    else:
        try:
            anniversary = date.fromisoformat(str(form.get("anniversary", "")).strip())
            revisions_svc.skip_revision(session, tenant, anniversary)
        except ValueError as exc:
            message = str(exc) if "révision" in str(exc) else "Date de révision invalide."
            raise HTTPException(status_code=400, detail=message) from exc
        message = f"Révision du loyer du {anniversary.strftime('%d/%m/%Y')} ignorée pour {tenant.name}"
    log_activity(session, property_id, user.id, "rent_revision_skip", message, "tenant", tenant.id)
    if request.headers.get("HX-Request"):
        return _render_tenant_list_update(request, property_, session, user.id)
    return RedirectResponse(
        _safe_next(form.get("next"), f"/properties/{property_id}#tenant-{tenant.id}"), status_code=303
    )


# --------------------------------------------------------- finances/expenses


def _properties_for(session: Session, user_id: int, entity: str | None = None):
    from app.services.entities import filter_properties

    return filter_properties(list_user_properties(session, user_id), entity)


def _summary_for(session: Session, user_id: int, year: int, property_id: int | None = None, entity: str | None = None):
    properties = _properties_for(session, user_id, entity)
    if property_id is not None:
        properties = [item for item in properties if item.id == property_id]
    return finances_svc.yearly_summary(session, properties, year)


def _entity_ctx(session: Session, user_id: int, entity: str | None) -> dict:
    """The « Détenteur » filter of the finances pages: all, personal ownership or one entity."""
    from app.services.entities import list_for_user

    entities = list_for_user(session, user_id)
    current = entity if entity in ("perso", *[str(item.id) for item in entities]) else ""
    return {"entities": entities, "entity": current,
            "entity_query": f"&entity={current}" if current else "",
            "entity_obj": next((item for item in entities if str(item.id) == current), None)}


@router.get("/finances", response_class=HTMLResponse)
def finances_page(request: Request, year: str | None = None, entity: str | None = None,
                  view: str | None = None, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    selected = _year(year)
    ctx = _entity_ctx(session, user.id, entity)
    summary = _summary_for(session, user.id, selected, entity=ctx["entity"])
    previous = _summary_for(session, user.id, selected - 1, entity=ctx["entity"])
    return _render(
        request, "finances.html", session,
        summary=summary, change=finances_svc.compare(summary, previous), year=selected, years=range(date.today().year, date.today().year - 8, -1),
        property=None, **_view_ctx(session, summary, view), **ctx,
    )


def _view_ctx(session: Session, summary: dict, view: str | None) -> dict:
    """« Vue fiscale » (default) or « Finances réelles » (``view=real``)."""
    from app.services import cashflow as cashflow_svc

    common = {"loan_interest": ExpenseCategory.LOAN_INTEREST}
    if view == "real":
        return {"view": "real", "real": cashflow_svc.real(session, summary), **common}
    return {"view": "tax", "real": None, **common}


@router.get("/finances/tax", response_class=HTMLResponse)
def tax_page(request: Request, year: str | None = None, entity: str | None = None,
             session: Session = Depends(get_session)):
    """Figures for the yearly tax return (form 2044, micro-foncier or réel)."""
    from app.services import tax as tax_svc

    user = _require_user(request, session)
    selected = _year(year) if year else date.today().year - 1  # the return is filed the following spring
    ctx = _entity_ctx(session, user.id, entity)
    summary = _summary_for(session, user.id, selected, entity=ctx["entity"])
    return _render(
        request, "tax.html", session, year=selected, years=range(date.today().year, date.today().year - 8, -1),
        foncier=tax_svc.unfurnished(summary), lmnp=tax_svc.furnished(summary), limits=tax_svc, **ctx,
    )


@router.get("/finances/fec")
def finances_fec(request: Request, year: str | None = None, entity: str | None = None,
                 session: Session = Depends(get_session)):
    """Accounting entries of the year in the FEC format, for an accountant."""
    from app.services import fec

    user = _require_user(request, session)
    selected = _year(year)
    current = _entity_ctx(session, user.id, entity)["entity"]
    content = fec.export(session, _properties_for(session, user.id, current), selected)
    return Response(content.encode("utf-8"), media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="FEC{selected}1231.txt"'})


@router.get("/finances.csv")
def finances_csv(request: Request, year: str | None = None, entity: str | None = None,
                 session: Session = Depends(get_session)):
    user = _require_user(request, session)
    selected = _year(year)
    current = _entity_ctx(session, user.id, entity)["entity"]
    content = "﻿" + finances_svc.summary_csv(_summary_for(session, user.id, selected, entity=current))
    return Response(
        content, media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="bilan-{selected}.csv"'},
    )


@router.get("/properties/{property_id}/finances", response_class=HTMLResponse)
def property_finances_page(
    property_id: int, request: Request, year: str | None = None, view: str | None = None,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    selected = _year(year)
    summary = finances_svc.yearly_summary(session, [property_], selected)
    change = finances_svc.compare(summary, finances_svc.yearly_summary(session, [property_], selected - 1))
    from app.services import cashflow as cashflow_svc

    cash = cashflow_svc.compute(session, property_, summary["rows"][0], summary["expenses"], selected)
    documents = session.exec(
        select(Document)
        .where(Document.property_id == property_id, Document.trashed_at.is_(None))
        .order_by(Document.doc_date.desc(), Document.id.desc())
        .limit(200)
    ).all()
    return _render(
        request, "finances.html", session,
        summary=summary, change=change, year=selected, years=range(date.today().year, date.today().year - 8, -1),
        property=property_, documents=documents, categories=finances_svc.CATEGORY_LABELS, cash=cash,
        **_view_ctx(session, summary, view),
        today=date.today(), error=request.query_params.get("error"),
        regularisation=charges_svc.property_statements(session, property_, selected),
        invoice_candidates=finances_svc.invoice_candidates(session, property_id, selected),
        companies=finances_svc.company_directory(session, user.id),
        edit_error=request.query_params.get("edit_error"),
        edit_id=request.query_params.get("edit"),
        invoice_error=request.query_params.get("invoice_error"),
        added_count=request.query_params.get("added"),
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
    finances_svc.fill_company_address(values, finances_svc.company_directory(session, user.id))
    expense = finances_svc.add_expense(session, property_id, user.id, values)
    log_activity(
        session, property_id, user.id, "expense_add",
        f"Dépense ajoutée : {expense.label} ({euros(expense.amount_cents)} €)", "expense", expense.id,
    )
    return RedirectResponse(
        f"/properties/{property_id}/finances?year={expense.spent_on.year}#expenses", status_code=303
    )


@router.post("/properties/{property_id}/expenses/from-invoices")
async def add_expenses_from_invoices(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    form = await request.form()
    year = _year(str(form.get("year", "")))
    try:
        expenses = finances_svc.add_expenses_from_invoices(
            session, property_id, user.id, year, form, finances_svc.company_directory(session, user.id)
        )
    except ValueError as exc:
        return RedirectResponse(
            f"/properties/{property_id}/finances?year={year}&invoice_error={quote(str(exc))}#from-invoices",
            status_code=303,
        )
    total = sum(expense.amount_cents for expense in expenses)
    log_activity(
        session, property_id, user.id, "expense_add",
        f"{len(expenses)} dépense{s(len(expenses))} ajoutée{s(len(expenses))} depuis les factures ({euros(total)} €)", "expense", expenses[0].id,
    )
    return RedirectResponse(
        f"/properties/{property_id}/finances?year={year}&added={len(expenses)}#expenses", status_code=303
    )


@router.post("/properties/{property_id}/expenses/{expense_id}/edit")
async def edit_expense(property_id: int, expense_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    try:
        expense = finances_svc.get_expense(session, property_id, expense_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    form = await request.form()
    year = expense.spent_on.year
    try:
        values = finances_svc.parse_expense_form(form, session, property_id)
    except ValueError as exc:
        return RedirectResponse(
            f"/properties/{property_id}/finances?year={year}&edit={expense_id}&edit_error={quote(str(exc))}"
            "#expense-edit",
            status_code=303,
        )
    finances_svc.fill_company_address(values, finances_svc.company_directory(session, user.id))
    finances_svc.update_expense(session, expense, values)
    log_activity(
        session, property_id, user.id, "expense_edit",
        f"Dépense modifiée : {expense.label} ({euros(expense.amount_cents)} €)", "expense", expense.id,
    )
    return RedirectResponse(
        f"/properties/{property_id}/finances?year={expense.spent_on.year}#expense-{expense_id}", status_code=303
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


# ------------------------------------------------- charge regularisation


def _statement(session, property_, tenant, year: int) -> dict:
    data = charges_svc.statement_for(session, property_, tenant.id, year)
    if data is None:
        raise HTTPException(status_code=404, detail="Ce locataire n’occupait pas le logement cette année-là.")
    return data


def _charges_url(property_id: int, tenant_id: int, year: int) -> str:
    return f"/properties/{property_id}/tenants/{tenant_id}/charges/{year}"


@router.get("/properties/{property_id}/tenants/{tenant_id}/charges/{year}", response_class=HTMLResponse)
def charge_statement(
    property_id: int, tenant_id: int, year: int, request: Request,
    session: Session = Depends(get_session),
):
    """Printable yearly statement of the recoverable charges of one lease."""
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    if not MIN_YEAR <= year <= MAX_YEAR:
        raise HTTPException(status_code=400, detail="Année invalide.")
    data = _statement(session, property_, tenant, year)
    return _render(
        request, "charge_statement.html", session,
        property=property_, tenant=tenant, landlord=user, year=year, data=data,
        statement=data["statement"], settlement=data["statement"]["settlement"],
        issued_on=date.today(), error=request.query_params.get("error"), mailed=request.query_params.get("mailed"),
        rib_accounts=_rib_accounts(session, user), rib_default=_rib_default(session, user),
    )


@router.post("/properties/{property_id}/tenants/{tenant_id}/charges/{year}")
async def record_charge_settlement(
    property_id: int, tenant_id: int, year: int, request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    if not MIN_YEAR <= year <= MAX_YEAR:
        raise HTTPException(status_code=400, detail="Année invalide.")
    statement = _statement(session, property_, tenant, year)["statement"]
    form = await request.form()
    url = _charges_url(property_id, tenant_id, year)
    try:
        share, provisions = charges_svc.parse_settlement_form(form, statement)
        row = charges_svc.record_settlement(session, tenant, year, share, provisions, user.id)
    except ValueError as exc:
        return RedirectResponse(f"{url}?error={quote(str(exc))}", status_code=303)
    balance = row.balance_cents
    outcome = (f"le locataire doit {euros(balance)} €" if balance > 0
               else f"à rembourser {euros(-balance)} €" if balance < 0 else "aucun solde")
    log_activity(
        session, property_id, user.id, "charge_settlement",
        f"Régularisation des charges {year} de {tenant.name} : {outcome}", "tenant", tenant.id,
    )
    return RedirectResponse(url, status_code=303)


@router.post("/properties/{property_id}/tenants/{tenant_id}/charges/{year}/mail")
async def charge_settlement_mail(
    property_id: int, tenant_id: int, year: int, request: Request,
    session: Session = Depends(get_session),
):
    """The regularisation in an e-mail draft to the tenant: the detail of the year, the balance and,
    if chosen (« rib »), the bank details and the RIB document."""
    from app.services import candidate_docs, mailer
    from app.services.identity import display_name, gmail_address

    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    url = _charges_url(property_id, tenant_id, year)
    row = charges_svc.get_settlement(session, tenant.id, year)
    if row is None or not MIN_YEAR <= year <= MAX_YEAR:
        raise HTTPException(status_code=404, detail="Enregistrez d’abord la régularisation.")
    statement = _statement(session, property_, tenant, year)["statement"]
    form = await request.form()
    balance = row.balance_cents
    lines = [f"Bonjour,", "", f"Voici la régularisation des charges {year} pour {property_.address or property_.name} "
             f"(du {statement['period_start'].strftime('%d/%m/%Y')} au {statement['period_end'].strftime('%d/%m/%Y')}).", ""]
    if statement["carried"]:
        before = statement["carried"]
        lines += [f"- Report de {year - 1} (du {before['period_start'].strftime('%d/%m/%Y')} au "
                  f"{before['period_end'].strftime('%d/%m/%Y')}) : {euros(before['share_cents'])} € de charges, "
                  f"{euros(before['provisions_cents'])} € de provisions"]
    lines += [f"- {item['label']} : {euros(item['share'])} €" for item in statement["categories"]]
    lines += ["", f"Charges réelles à votre charge : {euros(row.charges_share_cents)} €",
              f"Provisions versées : {euros(row.provisions_cents)} €", ""]
    if balance > 0:
        lines.append(f"Il reste donc {euros(balance)} € à régler. Merci de procéder au virement à réception.")
    elif balance < 0:
        lines.append(f"Vous avez trop versé : je vous rembourse {euros(-balance)} €.")
    else:
        lines.append("Les provisions couvrent exactement les charges : rien à régler.")
    lines += ["", "Les justificatifs des dépenses sont à votre disposition pendant six mois.", ""]
    sign = candidate_docs.signature(display_name(user, property_), user.phone, user.email or gmail_address(user))
    body = "\n".join(lines) + "\n" + sign
    body, attachments = _with_rib(session, user, property_, form, body, [])
    try:
        link = mailer.save_draft_as_user(session, user, [tenant.email] if tenant.email else [],
                                         f"Régularisation des charges {year} — {property_.name}", body, attachments)
    except ValueError as exc:
        return RedirectResponse(f"{url}?error={quote(str(exc))}", status_code=303)
    log_activity(session, property_id, user.id, "charge_settlement",
                 f"Régularisation des charges {year} préparée en brouillon pour {tenant.name}", "tenant", tenant.id)
    return RedirectResponse(f"{url}?mailed={quote(link or 'drafts')}", status_code=303)


@router.post("/properties/{property_id}/tenants/{tenant_id}/charges/{year}/settle")
async def settle_charge_settlement(
    property_id: int, tenant_id: int, year: int, request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    row = charges_svc.get_settlement(session, tenant.id, year)
    if row is None:
        raise HTTPException(status_code=404, detail="Enregistrez d’abord la régularisation.")
    form = await request.form()
    settled = str(form.get("settled", "1")) == "1"
    charges_svc.set_settled(session, row, settled)
    if settled:
        log_activity(
            session, property_id, user.id, "charge_settlement",
            f"Régularisation des charges {year} réglée : {tenant.name}", "tenant", tenant.id,
        )
    return RedirectResponse(
        _safe_next(form.get("next"), _charges_url(property_id, tenant_id, year)), status_code=303
    )


@router.post("/properties/{property_id}/tenants/{tenant_id}/charges/{year}/defer")
async def defer_charge_settlement(
    property_id: int, tenant_id: int, year: int, request: Request,
    session: Session = Depends(get_session),
):
    """« Reporter sur la régularisation de l’année suivante » (first year of a lease), or back
    (``undo``): the next year's regularisation then covers both periods."""
    user = _require_user(request, session)
    _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    form = await request.form()
    url = _safe_next(form.get("next"), _charges_url(property_id, tenant_id, year))
    try:
        if form.get("undo"):
            charges_svc.undefer(session, tenant, year)
            text = f"Régularisation des charges {year} de {tenant.name} : faite à part de nouveau"
        else:
            charges_svc.defer(session, tenant, year, user.id)
            text = f"Régularisation des charges {year} de {tenant.name} reportée sur {year + 1}"
    except ValueError as exc:
        return RedirectResponse(f"{_charges_url(property_id, tenant_id, year)}?error={quote(str(exc))}", status_code=303)
    log_activity(session, property_id, user.id, "charge_settlement", text, "tenant", tenant.id)
    return RedirectResponse(url, status_code=303)


@router.post("/properties/{property_id}/tenants/{tenant_id}/charges/{year}/delete")
def delete_charge_settlement(
    property_id: int, tenant_id: int, year: int, request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    row = charges_svc.get_settlement(session, tenant.id, year)
    if row is not None:
        charges_svc.delete_settlement(session, row)
    return RedirectResponse(_charges_url(property_id, tenant_id, year), status_code=303)


@router.post("/properties/{property_id}/tenants/{tenant_id}/charges/{year}/provision")
async def apply_charge_provision(
    property_id: int, tenant_id: int, year: int, request: Request,
    session: Session = Depends(get_session),
):
    """Set the tenant's monthly charge provision (suggested from the statement)."""
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    form = await request.form()
    url = _charges_url(property_id, tenant_id, year)
    try:
        amount = charges_svc.parse_amount(form.get("provision"), "provision mensuelle")
        old = tenant.charges_cents
        charges_svc.apply_provision(session, tenant, amount)
    except ValueError as exc:
        return RedirectResponse(f"{url}?error={quote(str(exc))}", status_code=303)
    log_activity(
        session, property_id, user.id, "tenant_edit",
        f"Provision pour charges de {tenant.name} : {euros(old)} € → {euros(amount)} € par mois",
        "tenant", tenant.id,
    )
    return RedirectResponse(f"{url}?provision=1", status_code=303)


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
    if form.get("next"):
        return RedirectResponse(_safe_next(form.get("next"), "/agenda"), status_code=303)
    return _task_response(request, session, property_)


@router.post("/properties/{property_id}/tasks/{task_id}/edit")
async def edit_task(property_id: int, task_id: int, request: Request, session: Session = Depends(get_session)):
    """Title, day and time, place, people and notes of a task."""
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    try:
        task = agenda_svc.get_task(session, property_id, task_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    form = await request.form()
    try:
        agenda_svc.update_task(session, task, agenda_svc.parse_task_form(form))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_activity(session, property_id, user.id, "task_edit", f"Tâche modifiée : {task.title}", "task", task.id)
    return _task_response(request, session, property_)


@router.post("/properties/{property_id}/tasks/{task_id}/postpone")
async def postpone_task(property_id: int, task_id: int, request: Request, session: Session = Depends(get_session)):
    """« Reporter » from the agenda or the dashboard: the task comes back 1, 7 or 30 days later."""
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    try:
        task = agenda_svc.get_task(session, property_id, task_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    form = await request.form()
    try:
        agenda_svc.postpone_task(session, task, int(str(form.get("days", "7")) or 7))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Report invalide.") from exc
    log_activity(session, property_id, user.id, "task_postpone",
                 f"Tâche reportée au {task.due_date.strftime('%d/%m/%Y')} : {task.title}", "task", task.id)
    if form.get("next"):
        return RedirectResponse(_safe_next(form.get("next"), "/agenda"), status_code=303)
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
    properties = list_user_properties(session, user.id)
    items = checklists.attach(session, user.id, agenda_svc.upcoming(session, properties, horizon_days=90, reply_days=agenda_svc.reply_days(user)))
    return _render(
        request, "agenda.html", session,
        items=items, kind_labels=agenda_svc.KIND_LABELS, today=date.today(),
        properties=[item for item in properties if not item.archived],
        event_kinds=list(EventKind), event_labels=EVENT_LABELS,
        calendar_account=calendar_sync.get_account(session, user.id),
        error=request.query_params.get("error"),
        added=request.query_params.get("added"),
    )


def _agenda_property(session, user_id: int, raw) -> int:
    try:
        property_id = int(str(raw))
    except (TypeError, ValueError) as exc:
        raise ValueError("Choisissez le bien concerné.") from exc
    _editable_property(session, property_id, user_id)
    return property_id


@router.post("/agenda/events")
async def agenda_add_event(request: Request, session: Session = Depends(get_session)):
    """Add an event to one of the user's properties from the agenda page."""
    user = _require_user(request, session)
    form = await request.form()
    try:
        property_id = _agenda_property(session, user.id, form.get("property_id"))
        event = save_event(session, property_id, parse_event_form(form))
    except ValueError as exc:
        return RedirectResponse(f"/agenda?error={quote(str(exc))}#add", status_code=303)
    log_activity(session, property_id, user.id, "event", f"Événement ajouté : {event.title}", "event", event.id)
    return RedirectResponse("/agenda?added=event", status_code=303)


@router.post("/agenda/tasks")
async def agenda_add_task(request: Request, session: Session = Depends(get_session)):
    """Add a task to one of the user's properties from the agenda page."""
    user = _require_user(request, session)
    form = await request.form()
    try:
        property_id = _agenda_property(session, user.id, form.get("property_id"))
        values = agenda_svc.parse_task_form(form)
    except ValueError as exc:
        return RedirectResponse(f"/agenda?error={quote(str(exc))}#add", status_code=303)
    task = agenda_svc.add_task(session, property_id, user.id, values)
    log_activity(session, property_id, user.id, "task_add", f"Tâche ajoutée : {task.title}", "task", task.id)
    return RedirectResponse("/agenda?added=task", status_code=303)


@router.get("/agenda.ics")
def agenda_ics(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    items = agenda_svc.upcoming(session, list_user_properties(session, user.id), horizon_days=365,
                                 reply_days=agenda_svc.reply_days(user))
    checklists.attach(session, user.id, items)
    return Response(
        agenda_svc.to_ics(items, str(request.base_url)),
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="echeances.ics"'},
    )


# ------------------------------------------------------ landlord address


@router.post("/settings/account/profile")
async def save_profile(request: Request, session: Session = Depends(get_session)):
    """Name, address, phone and e-mail printed on the documents sent to tenants."""
    user = _require_user(request, session)
    form = await request.form()
    limits = {"first_name": 100, "last_name": 100, "phone": 50, "email": 254, "postal_address": 300}
    values = {key: str(form.get(key, "")).strip() for key in limits}
    for key, limit in limits.items():
        if len(values[key]) > limit:
            raise HTTPException(status_code=400, detail=f"Champ trop long ({limit} caractères au plus).")
    if values["email"] and "@" not in values["email"]:
        raise HTTPException(status_code=400, detail="Adresse e-mail invalide.")
    for key, value in values.items():
        setattr(user, key, value or None)
    session.add(user)
    session.commit()
    return RedirectResponse(_safe_next(form.get("next"), "/settings/account?profile=1#profile-title"), status_code=303)


@router.post("/settings/account/digest")
async def save_digest(request: Request, session: Session = Depends(get_session)):
    """Weekly e-mail summary: on or off, or « M'envoyer le récapitulatif maintenant »."""
    from app.services import digest

    user = _require_user(request, session)
    form = await request.form()
    if form.get("action") == "send":
        try:
            sent = digest.send(session, user, date.today())
        except Exception as exc:  # noqa: BLE001 — shown to the user (mailbox refused, no account…)
            return RedirectResponse(f"/settings/account?digest=error&reason={quote(str(exc)[:200])}#notifications",
                                    status_code=303)
        return RedirectResponse(f"/settings/account?digest={'sent' if sent else 'empty'}#notifications", status_code=303)
    user.weekly_digest = str(form.get("weekly_digest", "")) in {"1", "on", "true"}
    if user.weekly_digest and not user.email:
        return RedirectResponse("/settings/account?digest=noemail#notifications", status_code=303)
    session.add(user)
    session.commit()
    return RedirectResponse("/settings/account?digest=saved#notifications", status_code=303)


@router.post("/settings/account/signature")
async def save_signature(request: Request, session: Session = Depends(get_session)):
    """Scanned signature printed on receipts, notices, leases and letters."""
    user = _require_user(request, session)
    form = await request.form()
    upload = form.get("signature")
    raw = await upload.read() if hasattr(upload, "read") else b""
    try:
        signature_svc.save(session, user.id, raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse("/settings/account?signature=1#signature-title", status_code=303)


@router.post("/settings/account/signature/delete")
def delete_signature(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    signature_svc.delete(session, user.id)
    return RedirectResponse("/settings/account#signature-title", status_code=303)


@router.get("/settings/account/signature.jpg")
def signature_image(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    row = signature_svc.get(session, user.id)
    if row is None:
        raise HTTPException(status_code=404, detail="Aucune signature enregistrée.")
    return Response(row.jpeg, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


# Older form (address only), kept for links and bookmarks.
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
    return RedirectResponse(_safe_next(form.get("next"), "/settings/account#profile-title"), status_code=303)


# ------------------------------------------------------ lease and amendments


def _lease_pdf_response(request, session, property_, user, pdf: bytes, filename: str, form):
    """Download the PDF, or keep a copy in the property's documents (« Enregistrer »)."""
    import re

    from app.services.text import normalize

    filename = re.sub(r"[^a-z0-9.]+", "-", normalize(filename)).strip("-")
    if form.get("action") != "save":
        return Response(pdf, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'})
    import io

    from app.models import DocumentCategory
    from app.services.documents import upload_document
    from app.services.folders import ensure_path

    folder = ensure_path(session, property_.id, "Locataires et baux", default_category=DocumentCategory.LEASE_TENANTS)
    document, message = upload_document(
        session, property_.id, user.id, filename, io.BytesIO(pdf), settings.data_dir,
        settings.max_upload_size_bytes, folder_id=folder.id, library_root=settings.library_path, add_duplicate=True,
    )
    if document is None:
        raise HTTPException(status_code=400, detail=message)
    log_activity(session, property_.id, user.id, "document", f"{filename} généré et enregistré", "document", document.id)
    return RedirectResponse(f"/properties/{property_.id}/documents?folder={folder.id}", status_code=303)


@router.get("/properties/{property_id}/lease-details", response_class=HTMLResponse)
def lease_details_page(property_id: int, request: Request, session: Session = Depends(get_session)):
    """« Descriptif pour le bail »: the home's description, typed once, reused by every lease."""
    from app.services import lease_doc

    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    if lease_doc.is_standalone(property_):
        raise HTTPException(status_code=404, detail="Un parking ou une cave loué seul n’a pas de descriptif de logement.")
    opts = {key: "" for key in lease_doc.PROPERTY_FIELDS}
    opts.update(lease_doc.property_details(property_), lot=property_.lot or "")
    opts["habitat"] = opts["habitat"] or "collectif"
    opts["regime"] = opts["regime"] or "copropriété"
    query = request.query_params
    from app.services import user_templates

    return _render(request, "property_lease_details.html", session, property=property_, opts=opts,
                   suggestions=user_templates.suggestions(user, opts.get("picks")), saved=query.get("saved") == "1", error=query.get("error"))


@router.post("/properties/{property_id}/lease-details")
async def lease_details_save(property_id: int, request: Request, session: Session = Depends(get_session)):
    from app.services import lease_doc

    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    if lease_doc.is_standalone(property_):
        raise HTTPException(status_code=404, detail="Un parking ou une cave loué seul n’a pas de descriptif de logement.")
    back = f"/properties/{property_id}/lease-details"
    try:
        from app.services import user_templates

        options = lease_doc.parse_property_details(await request.form(), property_, user_templates.lease_prefs(user))
    except ValueError as exc:
        return RedirectResponse(f"{back}?error={quote(str(exc))}", status_code=303)
    lease_doc.save_property_details(property_, options)
    session.add(property_)
    session.commit()
    return RedirectResponse(f"{back}?saved=1", status_code=303)


@router.get("/properties/{property_id}/tenants/{tenant_id}/lease", response_class=HTMLResponse)
def lease_page(property_id: int, tenant_id: int, request: Request, session: Session = Depends(get_session)):
    from app.services import charges_list, lease_bundle, lease_doc, lease_entry, surety_docs
    from app.services import letters as letters_svc

    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    standalone = lease_doc.is_standalone(property_)
    query = request.query_params
    from app.services import user_templates

    prefs = user_templates.lease_prefs(user)
    opts = None if standalone else lease_doc.load_options(property_, tenant, prefs)
    return _render(
        request, "lease.html", session, property=property_, tenant=tenant, annexes=lease_doc.ANNEXES,
        durations=lease_doc.DURATIONS, furnished=bool(property_.is_furnished), error=query.get("error"),
        standalone=standalone, parking_durations=lease_doc.PARKING_DURATIONS,
        notices=lease_doc.NOTICES, indexes=lease_doc.INDEXES,
        opts=opts,
        kinds=lease_doc.KINDS,
        clause_flags=user_templates.clause_flags(user, opts),
        own_clauses=user_templates.own_clauses(user, opts) if opts else [], mobility_reasons=lease_doc.MOBILITY_REASONS,
        obsolete=user_templates.obsolete(user), obsolete_ticked=user_templates.obsolete_ticked(opts, user) if opts else [],
        rib_accounts=_rib_accounts(session, user), rib_default=_rib_default(session, user),
        teom_modes=lease_doc.TEOM_MODES,
        first=lease_doc.first_period(tenant) if tenant.lease_start else None,
        entry_steps=[] if standalone else lease_entry.entry_titles(session, property_, tenant),
        signing=None if standalone or not tenant.lease_start else lease_entry.signing(session, property_, tenant, user),
        sureties=[] if standalone else surety_docs.sureties(session, tenant, opts),
        prefill_parts=surety_docs.PREFILL,
        prefill_saved=query.get("prefill") == "1",
        kept=query.get("kept") == "1", reset=query.get("reset") == "1",
        saved_at=bool(not standalone and tenant.lease_options),
        suggestions=user_templates.suggestions(user, (opts or {}).get("picks")),
        retained=query.get("retained") == "1", mailed=query.get("mailed"), tasks_created=query.get("tasks"),
        lease_templates=[] if standalone else letters_svc.templates_for(session, user.id, "lease"),
        template_done=query.get("template"),
        bundle=[] if standalone else lease_bundle.plan(session, property_, tenant),
        bundle_documents=[] if standalone else lease_bundle.usable_documents(session, property_id),
        bundle_kept=query.get("bundle") == "kept", bundle_mailed=query.get("bundle") == "mailed",
        charges_sections=charges_list.SECTIONS, charges_chosen=charges_list.settings(tenant),
        charges_saved=query.get("charges") == "saved",
        **({} if standalone or not tenant.lease_start else _after_signing_context(session, property_, tenant, query)),
    )


AFTER_SIGNING_INTRO = ("Bonjour,\n\nVous trouverez ci-joint le bail signé ainsi que ses annexes, "
                       "à conserver pendant toute la durée de la location.")


def _after_signing_context(session, property_, tenant, query) -> dict:
    from app.services import lease_bundle, lease_doc, surety_docs

    options = lease_doc.load_options(property_, tenant)  # the annexes only: no user preference involved
    sureties = surety_docs.sureties(session, tenant, options)
    saved = lease_doc.stored(tenant).get("after_signing") or {}
    return {
        "mail_pieces": lease_bundle.mail_plan(session, property_, tenant, options, sureties),
        "mail_documents": lease_bundle.mail_documents(session, property_.id),
        "mail_recipients": lease_bundle.mail_recipients(session, tenant, sureties),
        "mail_unchecked": set(saved.get("unchecked_people") or []),
        "mail_intro": saved.get("intro") or AFTER_SIGNING_INTRO,
        "mail_compress": bool(saved.get("compress")),
        "mail_as_zip": bool(saved.get("as_zip")),
        "after_signing_done": query.get("after") or None,
    }


@router.get("/properties/{property_id}/tenants/{tenant_id}/lease/inventory.pdf")
def lease_inventory_pdf(property_id: int, tenant_id: int, request: Request,
                        session: Session = Depends(get_session)):
    """The inventory with its photos, as attached to the e-mail after the signing."""
    from app.services import lease_bundle

    _user, property_, _tenant, _options = _housing_lease(session, request, property_id, tenant_id)
    pdf = lease_bundle.inventory_pdf(session, property_, settings.data_dir, settings.library_path)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="inventaire-{property_id}.pdf"'})


@router.get("/properties/{property_id}/tenants/{tenant_id}/lease/charges.pdf")
def lease_charges_pdf(property_id: int, tenant_id: int, request: Request,
                      session: Session = Depends(get_session)):
    """The list of recoverable charges (décret n° 87-713), printed as an annex of the lease."""
    from app.services import charges_list

    _user, property_, tenant, _options = _housing_lease(session, request, property_id, tenant_id)
    return Response(charges_list.pdf(property_, tenant), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="charges-recuperables-{property_id}.pdf"'})


@router.post("/properties/{property_id}/tenants/{tenant_id}/lease/charges")
async def lease_charges_settings(property_id: int, tenant_id: int, request: Request,
                                 session: Session = Depends(get_session)):
    """« Personnaliser la liste des charges »: the sections without object for the home, the notes,
    the landlord's précision (services/charges_list.py)."""
    from app.services import charges_list, lease_doc

    _user, _property, tenant, _options = _housing_lease(session, request, property_id, tenant_id)
    back = f"/properties/{property_id}/tenants/{tenant_id}/lease"
    try:
        chosen = charges_list.parse(await request.form())
    except ValueError as exc:
        return RedirectResponse(f"{back}?error={quote(str(exc))}#charges-list", status_code=303)
    saved = lease_doc.stored(tenant)
    saved["charges_list"] = chosen
    lease_doc.remember(tenant, saved)
    session.add(tenant)
    session.commit()
    return RedirectResponse(f"{back}?charges=saved#charges-list", status_code=303)


@router.post("/properties/{property_id}/tenants/{tenant_id}/lease/after-signing")
async def lease_after_signing(property_id: int, tenant_id: int, request: Request,
                              session: Session = Depends(get_session)):
    """« Envoi après la signature »: the signed lease, the guarantors' deeds and the annexes sent
    by e-mail, attached to one e-mail draft to the people the lease concerns (« mail »), or the
    choices kept (« keep »)."""
    from app.services import candidate_docs, lease_bundle, lease_doc, mailer, surety_docs
    from app.services.identity import display_name, gmail_address

    user, property_, tenant, options = _housing_lease(session, request, property_id, tenant_id)
    form = await request.form()
    back = f"/properties/{property_id}/tenants/{tenant_id}/lease"
    sureties = surety_docs.sureties(session, tenant, options)
    pieces = lease_bundle.mail_plan(session, property_, tenant, options, sureties)
    people = lease_bundle.mail_recipients(session, tenant, sureties)
    ticked = set(form.getlist("to"))
    intro = str(form.get("intro") or "").strip()[:5000] or AFTER_SIGNING_INTRO
    try:
        extras = lease_bundle.remember_mail_choices(tenant, form, pieces,
                                                    lease_bundle.mail_documents(session, property_id))
        others = lease_bundle.parse_addresses(str(form.get("to_other", "")))
    except ValueError as exc:
        return RedirectResponse(f"{back}?error={quote(str(exc))}#envoi", status_code=303)
    shrink, as_zip = form.get("compress") is not None, form.get("as_zip") is not None
    saved = lease_doc.stored(tenant)
    saved["after_signing"] = {**(saved.get("after_signing") or {}),
                              "unchecked_people": [person.key for person in people if person.key not in ticked],
                              "intro": intro if intro != AFTER_SIGNING_INTRO else "",
                              "compress": shrink, "as_zip": as_zip}
    lease_doc.remember(tenant, saved)
    session.add(tenant)
    session.commit()
    action = form.get("action")
    if action == "keep":
        return RedirectResponse(f"{back}?after=kept#envoi", status_code=303)
    to = [person.email for person in people if person.key in ticked and person.email] + others
    if action != "zip" and not to:
        return RedirectResponse(f"{back}?error={quote('Choisissez au moins un destinataire avec une adresse e-mail.')}#envoi",
                                status_code=303)
    try:
        attachments = _after_signing_files(session, property_, tenant, pieces, extras, shrink)
    except ValueError as exc:
        return RedirectResponse(f"{back}?error={quote(str(exc))}#envoi", status_code=303)
    zip_name = _ascii_name(f"Bail signe et annexes - {property_.name}") + ".zip"
    if action == "zip":
        log_activity(session, property_id, user.id, "document",
                     f"Bail signé et annexes téléchargés en zip pour {tenant.name} ({len(attachments)} fichiers)",
                     "tenant", tenant.id)
        return Response(file_pack.zip_files(attachments), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{zip_name}"'})
    if as_zip:
        attachments = [(zip_name, file_pack.zip_files(attachments))]
    try:
        lease_bundle.check_size(attachments)
    except ValueError as exc:
        return RedirectResponse(f"{back}?error={quote(str(exc))}#envoi", status_code=303)
    listed = [piece.label for piece in pieces if piece.send] + [document.display_name for document in extras
                                                                  if document not in [p.document for p in pieces if p.send]]
    joined = "Dans le fichier zip joint" if as_zip else "Pièces jointes"
    body = (intro + f"\n\n{joined} :\n" + "".join(f"- {label}\n" for label in listed) + "\n"
            + candidate_docs.signature(display_name(user, property_), user.phone, user.email or gmail_address(user)))
    subject = f"Bail signé et annexes — {property_.address or property_.name}"
    body, attachments = _with_rib(session, user, property_, form, body, attachments)
    try:
        url = mailer.save_draft_as_user(session, user, list(dict.fromkeys(to)), subject, body, attachments)
    except ValueError as exc:
        return RedirectResponse(f"{back}?error={quote(str(exc))}#envoi", status_code=303)
    log_activity(session, property_id, user.id, "document",
                 f"Bail signé et annexes préparés en brouillon pour {tenant.name} ({len(attachments)} fichiers)",
                 "tenant", tenant.id)
    return RedirectResponse(f"{back}?mailed={quote(url or 'drafts')}&after=mailed#envoi", status_code=303)


def _after_signing_files(session, property_, tenant, pieces, extras, shrink: bool) -> list[tuple[str, bytes]]:
    """The ticked files of « Envoi après la signature », generated ones printed, made lighter when
    asked; no size limit here (a download has none, an e-mail is checked after packing)."""
    from app.services import lease_bundle

    generated = {}
    printed = {piece.key for piece in pieces if piece.generated and piece.send}
    if "inventory" in printed:
        raw = lease_bundle.inventory_pdf(session, property_, settings.data_dir, settings.library_path)
        generated["inventory"] = (f"Inventaire avec photos — {property_.name}.pdf", raw)
    if "charges_list" in printed:
        raw = lease_bundle.printed_pdf(session, property_, "charges_list", tenant)
        generated["charges_list"] = (f"Liste des charges récupérables — {property_.name}.pdf", raw)
    files = lease_bundle.mail_attachments(pieces, extras, settings.library_path, limit=None, generated=generated)
    return file_pack.compress(files) if shrink else files


def _ascii_name(text: str) -> str:
    """A file name safe in a Content-Disposition header."""
    import re
    import unicodedata

    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9 ._-]+", "", text).strip()[:120] or "documents"


def _rib_accounts(session, user):
    from app.services import bank_accounts

    return bank_accounts.accounts(session, user.id)


def _rib_default(session, user) -> str:
    from app.services import bank_accounts

    account = bank_accounts.default(session, user.id)
    return str(account.id) if account else ""


def _with_rib(session, user, property_, form, body: str, attachments: list, before: str | None = None):
    """The e-mail with the bank details of the account chosen on the form (« rib ») and its RIB
    document, inserted before the signature."""
    from app.services import bank_accounts, candidate_docs
    from app.services.identity import display_name, gmail_address

    account = bank_accounts.get(session, user.id, form.get("rib"))
    if before is None:
        before = candidate_docs.signature(display_name(user, property_), user.phone, user.email or gmail_address(user))
    return bank_accounts.add_to_mail(body, attachments, account, before=before)


def _lease_mail(user, property_, signing: dict) -> tuple[str, str]:
    from app.services import candidate_docs
    from app.services.identity import display_name, gmail_address

    sign = candidate_docs.signature(display_name(user, property_), user.phone, user.email or gmail_address(user))
    subject = f"Projet de bail — {property_.address}"
    body = (
        "Bonjour,\n\n"
        "Vous trouverez ci-joint le projet de bail du logement, à relire avant la signature. "
        "N’hésitez pas à me signaler toute erreur ou question.\n\n"
        "Sont également joints, pré-remplis avec les informations dont je dispose, à vérifier, compléter et signer "
        "avant la signature du bail : la fiche de renseignements de chaque locataire"
        + (" ainsi que, pour la caution (" + ", ".join(signing["sureties"]) + "), sa fiche de renseignements et "
           "l’acte de cautionnement.\n\nIMPORTANT : l’acte de cautionnement doit être SIGNÉ À LA MAIN par la "
           "caution (signature manuscrite sur papier, pas de signature électronique ni de copie), et l’original "
           "m’être remis au plus tard le jour de la signature. Il reprend le modèle officiel de "
           "service-public.gouv.fr : https://www.service-public.gouv.fr/simulateur/calcul/ActeCautionnement\n\n"
           if signing.get("sureties") else ".\n\n")
        + "À prévoir pour la signature :\n"
        + "".join(f"- {item}\n" for item in signing["items"])
        + "\nDéroulé de la signature :\n"
        + "".join(f"{number}. {step}\n" for number, step in enumerate(signing["steps"], start=1))
        + "\n" + sign
    )
    return subject, body


@router.post("/properties/{property_id}/tenants/{tenant_id}/lease")
async def lease_generate(property_id: int, tenant_id: int, request: Request, session: Session = Depends(get_session)):
    """« draft »: the draft to send before signing; « mail »: that draft attached to an e-mail
    saved in the user's drafts; otherwise the lease to sign, downloaded or saved (« save »)."""
    from app.services import lease_doc, lease_entry, mailer, user_templates
    from app.services.cotenants import names as cotenant_names
    from app.services.guarantees import guarantor_names

    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    form = await request.form()
    back = f"/properties/{property_id}/tenants/{tenant_id}/lease"
    standalone = lease_doc.is_standalone(property_)
    action = str(form.get("action", ""))
    htmx = request.headers.get("HX-Request") == "true"
    if action == "reset" and not standalone:
        blank = lease_doc.stored(tenant).get("surety_blank")
        tenant.lease_options = None
        if blank:
            lease_doc.remember(tenant, {"surety_blank": blank})
        session.add(tenant)
        session.commit()
        return RedirectResponse(f"{back}?reset=1", status_code=303)
    try:
        options = lease_doc.parse_parking_form(form) if standalone else \
            lease_doc.parse_form(form, property_, tenant, user_templates.lease_prefs(user))
    except ValueError as exc:
        if htmx:
            return HTMLResponse(f"<span class=\"error\">Non enregistré : {escape(str(exc))}</span>")
        return RedirectResponse(f"{back}?error={quote(str(exc))}", status_code=303)
    guarantors, cotenants = guarantor_names(session, tenant), cotenant_names(session, tenant)
    if standalone:
        pdf = lease_doc.parking_lease_pdf(user, property_, tenant, options, guarantors, cotenants)
        filename = f"bail-{tenant.lease_start.isoformat()}-{tenant.name}.pdf"
        return _lease_pdf_response(request, session, property_, user, pdf, filename, form)
    lease_doc.remember(tenant, options)
    lease_doc.save_property_details(property_, options)  # the home's description lives on the property
    session.add(tenant)
    session.add(property_)
    session.commit()
    if action == "keep":
        if htmx:
            from datetime import datetime

            return HTMLResponse(f"Brouillon enregistré à {datetime.now().strftime('%H:%M')}.")
        return RedirectResponse(f"{back}?kept=1", status_code=303)
    draft = action in ("draft", "mail")
    signing = lease_entry.signing(session, property_, tenant, user) if draft else None
    pdf = lease_doc.lease_pdf(user, property_, tenant, options, guarantors, cotenants, final=not draft,
                              signing=signing)
    filename = f"{'projet-bail' if draft else 'bail'}-{tenant.lease_start.isoformat()}-{tenant.name}.pdf"
    if action != "mail":
        return _lease_pdf_response(request, session, property_, user, pdf, filename, form)
    import re

    from app.services.text import normalize

    subject, body = _lease_mail(user, property_, signing)
    clean = lambda name: re.sub(r"[^a-z0-9.]+", "-", normalize(name)).strip("-")  # noqa: E731
    attachments = [(clean(filename), pdf), *_signing_forms(session, user, property_, tenant, options, cotenants, clean)]
    body, attachments = _with_rib(session, user, property_, form, body, attachments)
    try:
        url = mailer.save_draft_as_user(session, user, [tenant.email] if tenant.email else [], subject, body,
                                        attachments)
    except ValueError as exc:
        return RedirectResponse(f"{back}?error={quote(str(exc))}", status_code=303)
    log_activity(session, property_id, user.id, "document", f"Projet de bail préparé en brouillon pour {tenant.name}",
                 "tenant", tenant.id)
    return RedirectResponse(f"{back}?mailed={quote(url or 'drafts')}", status_code=303)


@router.post("/properties/{property_id}/tenants/{tenant_id}/lease/bundle")
async def lease_bundle_generate(property_id: int, tenant_id: int, request: Request,
                                session: Session = Depends(get_session)):
    """« Dossier du bail »: the lease to sign and the files of its ticked annexes in one PDF,
    downloaded, saved in the documents (« save ») or attached to an e-mail draft (« mail »)."""
    import re

    from app.services import lease_bundle, lease_doc, mailer
    from app.services.cotenants import names as cotenant_names
    from app.services.guarantees import guarantor_names
    from app.services.identity import display_name
    from app.services.text import normalize

    user, property_, tenant, options = _housing_lease(session, request, property_id, tenant_id)
    form = await request.form()
    back = f"/properties/{property_id}/tenants/{tenant_id}/lease"
    if not tenant.lease_start:
        return RedirectResponse(f"{back}?error={quote('Indiquez la date de début du bail.')}#dossier", status_code=303)
    documents = lease_bundle.usable_documents(session, property_id)
    try:
        pieces = lease_bundle.remember_choices(tenant, form, lease_bundle.plan(session, property_, tenant, options),
                                               documents)
    except ValueError as exc:
        return RedirectResponse(f"{back}?error={quote(str(exc))}#dossier", status_code=303)
    session.add(tenant)
    session.commit()
    if form.get("action") == "keep":
        return RedirectResponse(f"{back}?bundle=kept#dossier", status_code=303)
    lease = lease_doc.lease_pdf(user, property_, tenant, options, guarantor_names(session, tenant),
                                cotenant_names(session, tenant), final=True)
    pdf, problems = lease_bundle.build(session, property_, pieces, lease, settings.library_path, tenant)
    if problems:
        return RedirectResponse(f"{back}?error={quote(' '.join(problems))}#dossier", status_code=303)
    filename = f"dossier-bail-{tenant.lease_start.isoformat()}-{tenant.name}.pdf"
    if form.get("action") != "mail":
        return _lease_pdf_response(request, session, property_, user, pdf, filename, form)
    clean = re.sub(r"[^a-z0-9.]+", "-", normalize(filename)).strip("-")
    joined = [piece.label for piece in pieces if not piece.missing and piece.key != "lease"]
    body = ("Bonjour,\n\nVous trouverez ci-joint le dossier du bail : le bail"
            + (" et ses annexes (" + " ; ".join(joined) + ")" if joined else "")
            + ", réunis dans un seul PDF avec un sommaire en première page.\n\nBien cordialement,\n"
            + display_name(user, property_))
    body, attachments = _with_rib(session, user, property_, form, body, [(clean, pdf)], before="Bien cordialement,")
    try:
        url = mailer.save_draft_as_user(session, user, [tenant.email] if tenant.email else [],
                                        f"Dossier du bail — {property_.address or property_.name}", body, attachments)
    except ValueError as exc:
        return RedirectResponse(f"{back}?error={quote(str(exc))}#dossier", status_code=303)
    log_activity(session, property_id, user.id, "document", f"Dossier du bail préparé en brouillon pour {tenant.name}",
                 "tenant", tenant.id)
    return RedirectResponse(f"{back}?mailed={quote(url or 'drafts')}&bundle=mailed#dossier", status_code=303)


def _signing_forms(session, user, property_, tenant, options, cotenants, clean) -> list[tuple[str, bytes]]:
    """The information sheets and each guarantor's deed, prefilled, as (file name, PDF)."""
    from app.services import surety_docs

    forms = [(clean(f"fiches-renseignements-{tenant.name}.pdf"),
              surety_docs.info_sheets_pdf(session, user, property_, tenant, options, cotenants))]
    for surety in surety_docs.sureties(session, tenant, options):
        forms.append((clean(f"acte-cautionnement-{surety.name}.pdf"),
                      surety_docs.surety_act_pdf(user, property_, tenant, options, surety, cotenants)))
    return forms


def _housing_lease(session, request, property_id: int, tenant_id: int):
    from app.services import lease_doc

    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    if lease_doc.is_standalone(property_):
        raise HTTPException(status_code=404)
    from app.services import user_templates

    return user, property_, tenant, lease_doc.load_options(property_, tenant, user_templates.lease_prefs(user))


def _pdf_download(pdf: bytes, filename: str) -> Response:
    import re

    from app.services.text import normalize

    filename = re.sub(r"[^a-z0-9.]+", "-", normalize(filename)).strip("-")
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/properties/{property_id}/tenants/{tenant_id}/lease/info-sheets")
def lease_info_sheets(property_id: int, tenant_id: int, request: Request, session: Session = Depends(get_session)):
    """Information sheets of the tenants and guarantors, prefilled, to fill in and sign."""
    from app.services import surety_docs
    from app.services.cotenants import names as cotenant_names

    user, property_, tenant, options = _housing_lease(session, request, property_id, tenant_id)
    pdf = surety_docs.info_sheets_pdf(session, user, property_, tenant, options, cotenant_names(session, tenant))
    return _pdf_download(pdf, f"fiches-renseignements-{tenant.name}.pdf")


@router.get("/properties/{property_id}/tenants/{tenant_id}/lease/surety/{key}")
def lease_surety_act(property_id: int, tenant_id: int, key: str, request: Request, session: Session = Depends(get_session)):
    """A guarantor's deed (acte de cautionnement), prefilled, to be signed by hand."""
    from app.services import surety_docs
    from app.services.cotenants import names as cotenant_names

    user, property_, tenant, options = _housing_lease(session, request, property_id, tenant_id)
    try:
        surety = surety_docs.find(session, tenant, key, options)
    except LookupError as exc:
        raise HTTPException(status_code=404) from exc
    pdf = surety_docs.surety_act_pdf(user, property_, tenant, options, surety, cotenant_names(session, tenant))
    return _pdf_download(pdf, f"acte-cautionnement-{surety.name}.pdf")


@router.post("/properties/{property_id}/tenants/{tenant_id}/lease/surety/{key}/prefill")
async def lease_surety_prefill(property_id: int, tenant_id: int, key: str, request: Request,
                               session: Session = Depends(get_session)):
    """Choose what is prefilled on a guarantor's sheet and deed; the rest is left blank."""
    from app.services import lease_doc, surety_docs

    _, property_, tenant, options = _housing_lease(session, request, property_id, tenant_id)
    try:
        surety = surety_docs.find(session, tenant, key)
    except LookupError as exc:
        raise HTTPException(status_code=404) from exc
    chosen = [str(part) for part in (await request.form()).getlist("prefill")]
    lease_doc.remember(tenant, surety_docs.set_prefill(options, surety.name, chosen))
    session.add(tenant)
    session.commit()
    return RedirectResponse(f"/properties/{property_id}/tenants/{tenant_id}/lease?prefill=1#entree", status_code=303)


@router.post("/properties/{property_id}/tenants/{tenant_id}/lease/entry-tasks")
def lease_entry_tasks(property_id: int, tenant_id: int, request: Request, session: Session = Depends(get_session)):
    """Add the tasks of the entry (transfer at signing, insurance, electricity, inspection)."""
    from app.services import lease_entry

    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    created = lease_entry.create_entry_tasks(session, property_, tenant, user.id)
    return RedirectResponse(f"/properties/{property_id}/tenants/{tenant_id}/lease?tasks={created}#entree", status_code=303)


@router.post("/properties/{property_id}/tenants/{tenant_id}/amendment")
async def amendment_generate(property_id: int, tenant_id: int, request: Request, session: Session = Depends(get_session)):
    from app.services import lease_doc

    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    form = await request.form()
    subject = str(form.get("subject", "")).strip()[:200]
    text = str(form.get("text", "")).strip()[:5000]
    raw_date = str(form.get("effective", "")).strip()
    back = f"/properties/{property_id}/tenants/{tenant_id}/lease"
    if not subject or not text:
        return RedirectResponse(f"{back}?error={quote('Indiquez l’objet et le texte de l’avenant.')}#avenant", status_code=303)
    try:
        effective = date.fromisoformat(raw_date) if raw_date else None
    except ValueError:
        return RedirectResponse(f"{back}?error={quote('Date d’effet invalide.')}#avenant", status_code=303)
    pdf = lease_doc.amendment_pdf(user, property_, tenant, subject, text, effective)
    filename = f"avenant-{(effective or date.today()).isoformat()}-{tenant.name}.pdf"
    return _lease_pdf_response(request, session, property_, user, pdf, filename, form)


# ------------------------------------------------------------- guarantees


@router.post("/properties/{property_id}/tenants/{tenant_id}/guarantees")
async def add_guarantee(property_id: int, tenant_id: int, request: Request, session: Session = Depends(get_session)):
    from app.services import guarantees as guarantees_svc

    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    form = await request.form()
    try:
        row = guarantees_svc.add(session, tenant, form)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_activity(session, property_id, user.id, "guarantee",
                 f"{guarantees_svc.KINDS[row.kind]} ajoutée au bail de {tenant.name} : {row.name}", "tenant", tenant.id)
    if row.kind == "person" and form.get("as_contact"):
        guarantees_svc.make_contact(session, tenant, row.id, user.id)
    if request.headers.get("HX-Request"):
        return _render_tenant_list_update(request, property_, session, user.id)
    return RedirectResponse(f"/properties/{property_id}#tenant-{tenant.id}", status_code=303)


@router.post("/properties/{property_id}/tenants/{tenant_id}/guarantees/{guarantee_id}")
async def edit_guarantee(
    property_id: int, tenant_id: int, guarantee_id: int, request: Request, session: Session = Depends(get_session),
):
    from app.services import guarantees as guarantees_svc

    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    from app.models import LeaseGuarantee
    from app.services import contact_sync

    before = session.get(LeaseGuarantee, guarantee_id)
    old_name = before.name if before is not None else None
    try:
        row = guarantees_svc.update(session, tenant, guarantee_id, await request.form())
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # The guarantor's contact card takes the change, and the other copies follow it.
    contact_sync.to_contact(session, row.contact_id, user.id, name=row.name, old_name=old_name, email=row.email,
                            phone=row.phone, address=row.address, same_person=True)
    log_activity(session, property_id, user.id, "guarantee", f"Garantie modifiée sur le bail de {tenant.name} : {row.name}",
                 "tenant", tenant.id)
    if request.headers.get("HX-Request"):
        return _render_tenant_list_update(request, property_, session, user.id)
    return RedirectResponse(f"/properties/{property_id}#tenant-{tenant.id}", status_code=303)


@router.post("/properties/{property_id}/tenants/{tenant_id}/guarantors-to-contacts")
def guarantees_to_contacts(property_id: int, tenant_id: int, request: Request, session: Session = Depends(get_session)):
    """Add every guarantor of the lease not yet in the contacts (merged with existing ones)."""
    from app.models import LeaseGuarantee
    from app.services import guarantees as guarantees_svc

    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    rows = session.exec(select(LeaseGuarantee).where(
        LeaseGuarantee.tenant_id == tenant.id, LeaseGuarantee.kind == "person",
        LeaseGuarantee.contact_id.is_(None))).all()
    names = []
    for row in rows:
        contact, merged = guarantees_svc.make_contact(session, tenant, row.id, user.id)
        names.append(f"{contact.display_name}{' (fusionné)' if merged else ''}")
    if names:
        log_activity(session, property_id, user.id, "guarantee",
                     f"Garants de {tenant.name} ajoutés aux contacts : {', '.join(names)}", "tenant", tenant.id)
    if request.headers.get("HX-Request"):
        return _render_tenant_list_update(request, property_, session, user.id)
    return RedirectResponse(f"/properties/{property_id}#tenant-{tenant.id}", status_code=303)


@router.post("/properties/{property_id}/tenants/{tenant_id}/guarantees/{guarantee_id}/contact")
def guarantee_to_contact(
    property_id: int, tenant_id: int, guarantee_id: int, request: Request, session: Session = Depends(get_session),
):
    from app.services import guarantees as guarantees_svc

    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    try:
        contact, merged = guarantees_svc.make_contact(session, tenant, guarantee_id, user.id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_activity(session, property_id, user.id, "guarantee",
                 f"Garant de {tenant.name} {'fusionné avec le contact' if merged else 'ajouté aux contacts'} : "
                 f"{contact.display_name}", "tenant", tenant.id)
    if request.headers.get("HX-Request"):
        return _render_tenant_list_update(request, property_, session, user.id)
    return RedirectResponse(f"/properties/{property_id}#tenant-{tenant.id}", status_code=303)


@router.post("/properties/{property_id}/tenants/{tenant_id}/guarantees/{guarantee_id}/delete")
def delete_guarantee(
    property_id: int, tenant_id: int, guarantee_id: int, request: Request, session: Session = Depends(get_session),
):
    from app.services import guarantees as guarantees_svc

    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    try:
        row = guarantees_svc.delete(session, tenant, guarantee_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    log_activity(session, property_id, user.id, "guarantee", f"Garantie retirée du bail de {tenant.name} : {row.name}", "tenant", tenant.id)
    if request.headers.get("HX-Request"):
        return _render_tenant_list_update(request, property_, session, user.id)
    return RedirectResponse(f"/properties/{property_id}#tenant-{tenant.id}", status_code=303)


# ------------------------------------------------------------ deposit return


def _deposit_context(session, tenant, values: dict | None = None, property_=None) -> dict:
    from app.services import deposit as deposit_svc
    from app.services.lease_doc import is_standalone

    if values is None:
        deductions = deposit_svc.saved_deductions(tenant) if tenant.deposit_deductions is not None \
            else deposit_svc.suggested_deductions(session, tenant)
        values = {"deductions": deductions, "conform": tenant.deposit_conform,
                  "keys_returned": tenant.deposit_keys_returned, "returned_on": tenant.deposit_returned_on}
    data = deposit_svc.statement(tenant, values["deductions"], values["conform"], values["keys_returned"], values["returned_on"],
                                 standalone=property_ is not None and is_standalone(property_))
    return {"values": values, "data": data, "max_lines": deposit_svc.MAX_LINES}


@router.get("/properties/{property_id}/tenants/{tenant_id}/deposit", response_class=HTMLResponse)
def deposit_page(property_id: int, tenant_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    return _render(request, "deposit.html", session, property=property_, tenant=tenant,
                   saved=request.query_params.get("saved"), error=request.query_params.get("error"),
                   **_deposit_context(session, tenant, property_=property_))


@router.get("/properties/{property_id}/tenants/{tenant_id}/deposit/pdf")
def deposit_pdf(property_id: int, tenant_id: int, request: Request, session: Session = Depends(get_session)):
    from app.services import deposit as deposit_svc

    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    data = _deposit_context(session, tenant, property_=property_)["data"]
    return Response(
        deposit_svc.statement_pdf(user, property_, tenant, data), media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="depot-de-garantie-{tenant.id}.pdf"'},
    )


@router.post("/properties/{property_id}/tenants/{tenant_id}/deposit")
async def deposit_save(property_id: int, tenant_id: int, request: Request, session: Session = Depends(get_session)):
    from app.services import deposit as deposit_svc

    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    form = await request.form()
    try:
        values = deposit_svc.parse_form(form)
    except ValueError as exc:
        return RedirectResponse(f"/properties/{property_id}/tenants/{tenant_id}/deposit?error={quote(str(exc))}", status_code=303)
    deposit_svc.save(session, tenant, values)
    if values["returned_on"]:
        data = deposit_svc.statement(tenant, values["deductions"], values["conform"], values["keys_returned"], values["returned_on"])
        log_activity(session, property_id, user.id, "deposit",
                     f"Dépôt de garantie de {tenant.name} restitué : {euros(data['total_to_pay_cents'])} €", "tenant", tenant.id)
    return RedirectResponse(f"/properties/{property_id}/tenants/{tenant_id}/deposit?saved=1", status_code=303)


# ------------------------------------------------------------- co-tenants


def _cotenant_response(request, session, property_, user, tenant):
    if request.headers.get("HX-Request"):
        return _render_tenant_list_update(request, property_, session, user.id)
    return RedirectResponse(f"/properties/{property_.id}#tenant-{tenant.id}", status_code=303)


@router.post("/properties/{property_id}/tenants/{tenant_id}/cotenants")
async def add_cotenant(property_id: int, tenant_id: int, request: Request, session: Session = Depends(get_session)):
    from app.services import cotenants as cotenants_svc

    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    try:
        row = cotenants_svc.add(session, tenant, await request.form())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_activity(session, property_id, user.id, "cotenant", f"Colocataire ajouté au bail de {tenant.name} : {row.name}", "tenant", tenant.id)
    return _cotenant_response(request, session, property_, user, tenant)


@router.post("/properties/{property_id}/tenants/{tenant_id}/cotenants/{cotenant_id}/leave")
async def cotenant_leaves(
    property_id: int, tenant_id: int, cotenant_id: int, request: Request, session: Session = Depends(get_session),
):
    from app.services import cotenants as cotenants_svc

    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    form = await request.form()
    try:
        row = cotenants_svc.get(session, tenant, cotenant_id)
        left_on = date.fromisoformat(str(form.get("left_on", "")).strip())
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Date de départ invalide.") from exc
    cotenants_svc.leave(session, row, left_on)
    log_activity(session, property_id, user.id, "cotenant", f"Départ de {row.name} le {left_on.strftime('%d/%m/%Y')}", "tenant", tenant.id)
    return _cotenant_response(request, session, property_, user, tenant)


@router.post("/properties/{property_id}/tenants/{tenant_id}/cotenants/{cotenant_id}/delete")
def delete_cotenant(
    property_id: int, tenant_id: int, cotenant_id: int, request: Request, session: Session = Depends(get_session),
):
    from app.services import cotenants as cotenants_svc

    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    try:
        cotenants_svc.delete(session, cotenants_svc.get(session, tenant, cotenant_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _cotenant_response(request, session, property_, user, tenant)


# ------------------------------------------------------------- end of a lease (protocol)


def _exit_values(session, property_, tenant, params) -> tuple[dict, str | None]:
    """Values of the protocol: the defaults, or what was typed (``params`` carries ``filled``)."""
    from app.services import exit_agreement as exit_svc

    base = exit_svc.defaults(session, property_, tenant)
    if not params.get("filled"):
        return base, None
    try:
        return exit_svc.parse_form(params, base), None
    except ValueError as exc:
        return base, str(exc)


def _exit_query(form) -> str:
    from urllib.parse import urlencode

    skip = {"action", "saved", "drafted", "drafts_url", "error"}
    return urlencode([(key, str(value)) for key, value in form.multi_items() if key not in skip])


@router.get("/properties/{property_id}/tenants/{tenant_id}/exit", response_class=HTMLResponse)
def exit_page(property_id: int, tenant_id: int, request: Request, session: Session = Depends(get_session)):
    from app.services import exit_agreement as exit_svc

    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    values, error = _exit_values(session, property_, tenant, request.query_params)
    return _render(request, "exit_agreement.html", session, property=property_, tenant=tenant,
                   values=values, data=exit_svc.compute(session, property_, tenant, values),
                   items=exit_svc.tenant_items(session, property_.id, tenant.id), kinds=exit_svc.access_svc.KINDS,
                   methods=exit_svc.PAYMENT_METHODS, error=error or request.query_params.get("error"),
                   saved=request.query_params.get("saved"), drafted=request.query_params.get("drafted"),
                   drafts_url=next((url for url in [request.query_params.get("drafts_url", "")]
                                    if url.startswith("https://mail.google.com/")), None),
                   query=_exit_query(request.query_params) if request.query_params.get("filled") else "")


@router.get("/properties/{property_id}/tenants/{tenant_id}/exit/pdf")
def exit_pdf(property_id: int, tenant_id: int, request: Request, session: Session = Depends(get_session)):
    from app.services import exit_agreement as exit_svc

    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    values, error = _exit_values(session, property_, tenant, request.query_params)
    if error:
        raise HTTPException(status_code=400, detail=error)
    data = exit_svc.compute(session, property_, tenant, values)
    return Response(exit_svc.pdf(user, property_, tenant, data), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{exit_svc.filename(tenant)}"'})


@router.post("/properties/{property_id}/tenants/{tenant_id}/exit")
async def exit_action(property_id: int, tenant_id: int, request: Request, session: Session = Depends(get_session)):
    """« Enregistrer la fin du bail » (dates, items handed back) or « Préparer l’e-mail » (a draft
    with the protocol attached); the page comes back with what was typed."""
    from app.services import exit_agreement as exit_svc
    from app.services import mailer
    from app.services.identity import person_name
    from app.services.revision_letter import person_name_of

    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    form = await request.form()
    back = f"/properties/{property_id}/tenants/{tenant_id}/exit?{_exit_query(form)}"
    try:
        values = exit_svc.parse_form(form, exit_svc.defaults(session, property_, tenant))
    except ValueError as exc:
        return RedirectResponse(f"{back}&error={quote(str(exc))}", status_code=303)
    action = str(form.get("action", ""))
    if action == "apply":
        exit_svc.apply(session, property_, tenant, values)
        log_activity(session, property_id, user.id, "tenant",
                     f"Fin de location de {tenant.name} enregistrée au {values['end_date'].strftime('%d/%m/%Y')}",
                     "tenant", tenant.id)
        return RedirectResponse(f"{back}&saved=1", status_code=303)
    if action == "draft":
        data = exit_svc.compute(session, property_, tenant, values)
        body = "\n".join([
            f"Bonjour {person_name_of(tenant)},", "",
            "Vous trouverez ci-joint le protocole de fin de location, qui reprend la date de fin convenue, "
            "les clés et badges rendus, le loyer du dernier mois au prorata et la restitution du dépôt de garantie.",
            "Merci de me le retourner signé, précédé de la mention « Lu et approuvé ».", "",
            "Bien cordialement,", "", person_name(user),
        ])
        try:
            url = mailer.save_draft_as_user(session, user, [tenant.email] if tenant.email else [],
                                            f"Fin de location — {property_.name}", body,
                                            [(exit_svc.filename(tenant), exit_svc.pdf(user, property_, tenant, data))])
        except (ValueError, OSError) as exc:
            return RedirectResponse(f"{back}&error={quote(str(exc))}", status_code=303)
        return RedirectResponse(f"{back}&drafted=1" + (f"&drafts_url={quote(url)}" if url else ""), status_code=303)
    raise HTTPException(status_code=400, detail="Action inconnue.")
