"""Rental candidates of a property (« Candidats »)."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlmodel import Session, select

from app.db import get_session
from app.models import Listing, Tenant
from app.routes.web import _editable_property, _member_property, _render, _require_user
from app.services import candidates as candidates_svc
from app.services.activity import log_activity

router = APIRouter()


def _monthly_cost(session: Session, property_id: int) -> int:
    """Rent + charges asked: the latest listing, else the latest lease."""
    listing = session.exec(
        select(Listing).where(Listing.property_id == property_id, Listing.rent_cents.is_not(None)).order_by(Listing.id.desc())
    ).first()
    if listing is not None:
        return (listing.rent_cents or 0) + (listing.charges_cents or 0)
    tenant = session.exec(
        select(Tenant).where(Tenant.property_id == property_id).order_by(Tenant.lease_start.desc())
    ).first()
    return tenant.rent_cents + tenant.charges_cents if tenant else 0


def _page(request, session, user, property_, error=None, status_code=200):
    cost = _monthly_cost(session, property_.id)
    response = _render(
        request, "candidates.html", session, property=property_, error=error, monthly_cost_cents=cost,
        rows=candidates_svc.list_for(session, property_, cost), statuses=candidates_svc.STATUSES,
        checklist=candidates_svc.CHECKLIST, guarantees=candidates_svc.GUARANTEES,
        retention_days=candidates_svc.RETENTION_DAYS,
    )
    response.status_code = status_code
    return response


@router.get("/properties/{property_id}/candidates", response_class=HTMLResponse)
def candidates_page(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    return _page(request, session, user, _member_property(session, property_id, user.id))


@router.post("/properties/{property_id}/candidates", response_class=HTMLResponse)
async def add_candidate(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    try:
        candidate = candidates_svc.add(session, property_id, await request.form())
    except ValueError as exc:
        return _page(request, session, user, property_, error=str(exc), status_code=400)
    log_activity(session, property_id, user.id, "candidate", f"Candidat ajouté : {candidate.name}")
    return RedirectResponse(f"/properties/{property_id}/candidates#candidate-{candidate.id}", status_code=303)


@router.post("/properties/{property_id}/candidates/{candidate_id}", response_class=HTMLResponse)
async def edit_candidate(property_id: int, candidate_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    try:
        candidate = candidates_svc.get(session, property_id, candidate_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    form = await request.form()
    try:
        if set(form.keys()) == {"status"}:
            candidates_svc.set_status(session, candidate, str(form.get("status")))
        else:
            candidates_svc.update(session, candidate, form)
    except ValueError as exc:
        session.rollback()
        return _page(request, session, user, property_, error=str(exc), status_code=400)
    return RedirectResponse(f"/properties/{property_id}/candidates#candidate-{candidate.id}", status_code=303)


@router.post("/properties/{property_id}/candidates/{candidate_id}/delete")
def delete_candidate(property_id: int, candidate_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _editable_property(session, property_id, user.id)
    try:
        candidate = candidates_svc.get(session, property_id, candidate_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    candidates_svc.delete(session, candidate)
    return RedirectResponse(f"/properties/{property_id}/candidates", status_code=303)
