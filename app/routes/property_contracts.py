"""Insurances and utility subscriptions of a property (« Assurances et abonnements »)."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlmodel import Session, select

from app.db import get_session
from app.models import Document, Tenant
from app.routes.web import _editable_property, _member_property, _render, _require_user
from app.services import property_contracts as contracts_svc
from app.services.activity import log_activity
from app.services.tenancy import current_tenant

router = APIRouter()


def _page(request, session, property_, error=None, form=None, status_code=200, editing=None):
    contracts = contracts_svc.list_for(session, property_.id)
    tenants = list(session.exec(select(Tenant).where(Tenant.property_id == property_.id)).all())
    documents = list(session.exec(
        select(Document).where(Document.property_id == property_.id, Document.trashed_at.is_(None))
        .order_by(Document.id.desc()).limit(300)
    ).all())
    vacant = current_tenant(tenants) is None
    response = _render(
        request, "property_contracts.html", session, property=property_, contracts=contracts,
        documents=documents, document_names={doc.id: doc.display_name for doc in documents},
        kinds=contracts_svc.KINDS, periods=contracts_svc.PERIODS, payers=contracts_svc.PAYERS,
        hints=contracts_svc.KEY_INFO_HINTS, vacant=vacant,
        summary=contracts_svc.summary(contracts, vacant), is_active=contracts_svc.is_active,
        next_renewal=contracts_svc.next_renewal, editing=editing, error=error, form=form or {},
        payments=contracts_svc.payments_by_contract(session, property_.id),
        free_invoices=contracts_svc.free_invoices(session, property_.id),
    )
    response.status_code = status_code
    return response


def _form_of(contract) -> dict:
    values = {key: getattr(contract, key) for key in (
        "kind", "provider", "contract_number", "cost_period", "paid_by", "phone", "website", "key_info")}
    for key in ("start_on", "renewal_on", "end_on"):
        values[key] = getattr(contract, key).isoformat() if getattr(contract, key) else ""
    values["cost"] = f"{contract.cost_cents / 100:.2f}".replace(".", ",") if contract.cost_cents else ""
    values["vacancy_only"] = "on" if contract.vacancy_only else ""
    values["document_id"] = str(contract.document_id or "")
    return {key: value or "" for key, value in values.items()}


@router.get("/properties/{property_id}/contracts", response_class=HTMLResponse)
def contracts_page(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    raw = request.query_params.get("edit", "")
    if raw.isdigit():
        try:
            contract = contracts_svc.get(session, property_id, int(raw))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return _page(request, session, property_, form=_form_of(contract), editing=contract)
    return _page(request, session, property_)


@router.post("/properties/{property_id}/contracts", response_class=HTMLResponse)
async def add_contract(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    form = await request.form()
    try:
        contract = contracts_svc.add(session, property_id, contracts_svc.parse_form(session, property_id, form))
    except ValueError as exc:
        return _page(request, session, property_, error=str(exc), form=dict(form), status_code=400)
    log_activity(session, property_id, user.id, "contract_add",
                 f"Contrat ajouté : {contracts_svc.KINDS[contract.kind]} — {contract.provider}", "property_contract", contract.id)
    return RedirectResponse(f"/properties/{property_id}/contracts#contract-{contract.id}", status_code=303)


@router.post("/properties/{property_id}/contracts/{contract_id}", response_class=HTMLResponse)
async def edit_contract(property_id: int, contract_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    try:
        contract = contracts_svc.get(session, property_id, contract_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    form = await request.form()
    try:
        contracts_svc.update(session, contract, contracts_svc.parse_form(session, property_id, form))
    except ValueError as exc:
        return _page(request, session, property_, error=str(exc), form=dict(form), status_code=400, editing=contract)
    return RedirectResponse(f"/properties/{property_id}/contracts#contract-{contract.id}", status_code=303)


@router.post("/properties/{property_id}/contracts/{contract_id}/payment", response_class=HTMLResponse)
async def record_payment(property_id: int, contract_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    try:
        contract = contracts_svc.get(session, property_id, contract_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    try:
        expense = contracts_svc.record_payment(session, contract, await request.form(), user.id)
    except ValueError as exc:
        return _page(request, session, property_, error=str(exc), status_code=400)
    log_activity(session, property_id, user.id, "expense_add", f"Dépense : {expense.label}", "expense", expense.id)
    return RedirectResponse(f"/properties/{property_id}/contracts?paid={contract.id}#contract-{contract.id}", status_code=303)


@router.post("/properties/{property_id}/contracts/{contract_id}/payments/{expense_id}/invoice", response_class=HTMLResponse)
async def link_payment_invoice(property_id: int, contract_id: int, expense_id: int, request: Request,
                               session: Session = Depends(get_session)):
    """Attach the bill of a payment, so it is not counted a second time as an expense."""
    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    try:
        contract = contracts_svc.get(session, property_id, contract_id)
        contracts_svc.link_invoice(session, contract, expense_id, str((await request.form()).get("invoice_id", "")))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        return _page(request, session, property_, error=str(exc), status_code=400)
    return RedirectResponse(f"/properties/{property_id}/contracts#contract-{contract_id}", status_code=303)


@router.post("/properties/{property_id}/contracts/{contract_id}/delete")
def delete_contract(property_id: int, contract_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _editable_property(session, property_id, user.id)
    try:
        contracts_svc.delete(session, contracts_svc.get(session, property_id, contract_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return RedirectResponse(f"/properties/{property_id}/contracts", status_code=303)
