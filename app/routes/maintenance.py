"""Recurring maintenance contracts of a property, which create their tasks."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlmodel import Session

from app.db import get_session
from app.routes.web import _editable_property, _member_property, _render, _require_user
from app.services import maintenance as maintenance_svc
from app.services.activity import log_activity

router = APIRouter()


def _page(request, session, property_, error=None, form=None, status_code=200):
    response = _render(
        request, "maintenance.html", session, property=property_,
        contracts=maintenance_svc.list_for(session, property_.id), frequencies=maintenance_svc.FREQUENCIES,
        suggestions=maintenance_svc.SUGGESTIONS, lead_days=maintenance_svc.LEAD_DAYS, error=error, form=form or {},
    )
    response.status_code = status_code
    return response


@router.get("/properties/{property_id}/maintenance", response_class=HTMLResponse)
def maintenance_page(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    return _page(request, session, _member_property(session, property_id, user.id))


@router.post("/properties/{property_id}/maintenance", response_class=HTMLResponse)
async def add_contract(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    form = await request.form()
    try:
        contract = maintenance_svc.add(session, property_id, maintenance_svc.parse_form(form))
    except ValueError as exc:
        return _page(request, session, property_, error=str(exc), form=dict(form), status_code=400)
    log_activity(session, property_id, user.id, "maintenance", f"Contrat d’entretien : {contract.label}")
    maintenance_svc.create_due_tasks(session, property_id=property_id)
    return RedirectResponse(f"/properties/{property_id}/maintenance", status_code=303)


@router.post("/properties/{property_id}/maintenance/{contract_id}/delete")
def delete_contract(property_id: int, contract_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _editable_property(session, property_id, user.id)
    try:
        maintenance_svc.delete(session, maintenance_svc.get(session, property_id, contract_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return RedirectResponse(f"/properties/{property_id}/maintenance", status_code=303)
