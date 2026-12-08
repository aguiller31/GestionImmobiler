"""Insurance claims of a property."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlmodel import Session

from app.db import get_session
from app.routes.web import _editable_property, _member_property, _render, _require_user
from app.services import claims as claims_svc
from app.services.activity import log_activity

router = APIRouter()


def _page(request, session, property_, error=None, form=None, status_code=200):
    response = _render(
        request, "claims.html", session, property=property_, claims=claims_svc.list_for(session, property_.id),
        kinds=claims_svc.KINDS, statuses=claims_svc.STATUSES, done=claims_svc.DONE,
        deadline=claims_svc.declaration_deadline, today=date.today(), error=error, form=form or {},
    )
    response.status_code = status_code
    return response


@router.get("/properties/{property_id}/claims", response_class=HTMLResponse)
def claims_page(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    return _page(request, session, _member_property(session, property_id, user.id))


@router.post("/properties/{property_id}/claims", response_class=HTMLResponse)
async def add_claim(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    form = await request.form()
    try:
        claim = claims_svc.add(session, property_id, claims_svc.parse_form(form))
    except ValueError as exc:
        return _page(request, session, property_, error=str(exc), form=dict(form), status_code=400)
    log_activity(session, property_id, user.id, "claim",
                 f"Sinistre : {claim.title} ({claim.occurred_on.strftime('%d/%m/%Y')})")
    return RedirectResponse(f"/properties/{property_id}/claims", status_code=303)


@router.post("/properties/{property_id}/claims/{claim_id}", response_class=HTMLResponse)
async def update_claim(property_id: int, claim_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    try:
        claim = claims_svc.get(session, property_id, claim_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    try:
        claims_svc.update(session, claim, await request.form())
    except ValueError as exc:
        session.rollback()
        return _page(request, session, property_, error=str(exc), status_code=400)
    log_activity(session, property_id, user.id, "claim", f"Sinistre « {claim.title} » : {claims_svc.STATUSES[claim.status]}")
    return RedirectResponse(f"/properties/{property_id}/claims", status_code=303)


@router.post("/properties/{property_id}/claims/{claim_id}/delete")
def delete_claim(property_id: int, claim_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _editable_property(session, property_id, user.id)
    try:
        claims_svc.delete(session, claims_svc.get(session, property_id, claim_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return RedirectResponse(f"/properties/{property_id}/claims", status_code=303)
