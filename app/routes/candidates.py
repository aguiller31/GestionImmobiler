"""Rental candidates of a property (« Candidats »)."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlmodel import Session, select

from app.db import get_session
from app.models import Listing, Tenant
from app.routes.web import _editable_property, _member_property, _render, _require_user
from app.services import candidate_docs
from app.services import candidates as candidates_svc
from app.services.activity import log_activity
from app.services.identity import display_name, gmail_address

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


def _page(request, session, user, property_, error=None, status_code=200, draft=None):
    from app.services import candidate_contacts, sharing  # noqa: PLC0415

    if sharing.can_edit(sharing.member_role(session, property_.id, user.id)):
        candidate_contacts.sync_missing(session, property_.id, user.id)
    cost = _monthly_cost(session, property_.id)
    owner = candidate_docs.owner_of(session, property_.id, user)
    tenant, guarantor = candidate_docs.lists(owner)
    tenant_text, guarantor_text = draft or candidate_docs.texts(owner)
    sign = candidate_docs.signature(display_name(user, property_), user.phone, user.email or gmail_address(user))
    response = _render(
        request, "candidates.html", session, property=property_, error=error, monthly_cost_cents=cost,
        rows=candidates_svc.list_for(session, property_, cost, tenant, guarantor), statuses=candidates_svc.STATUSES,
        guarantees=candidates_svc.GUARANTEES, retention_days=candidates_svc.RETENTION_DAYS,
        lease_defaults=candidates_svc.lease_defaults(session, property_),
        docs_tenant=tenant, docs_guarantor=guarantor, docs_text=candidate_docs.full_text(owner),
        guarantor_letter=candidate_docs.GUARANTOR_LETTER, min_ratio=candidate_docs.MIN_RATIO,
        occupations=candidate_docs.OCCUPATIONS, occupations_of=candidate_docs.occupations_of,
        occupation_label=candidate_docs.occupation_label, guarantor_allowed=candidate_docs.guarantor_allowed,
        guarantor_request=lambda row: candidate_docs.guarantor_request(
            row["candidate"], candidate_docs.place(property_), cost, guarantor, row["tenant"], row["checked"], sign),
        missing_request=lambda row: candidate_docs.missing_request(row["candidate"], candidate_docs.place(property_), row["docs"]["missing"], sign),
        docs_mail="Bonjour,\n\nVoici les pièces à me transmettre pour votre dossier de location.\n\n"
                  + candidate_docs.full_text(owner) + "\n\n" + candidate_docs.GUARANTEE_NOTE + "\n\n" + sign,
        docs_tenant_text=tenant_text, docs_guarantor_text=guarantor_text,
        docs_forbidden=candidate_docs.forbidden(tenant_text + "\n" + guarantor_text),
        docs_editable=owner.id == user.id, docs_draft=draft is not None, docs_custom=bool(owner.candidate_docs_tenant or owner.candidate_docs_guarantor),
    )
    response.status_code = status_code
    return response


@router.get("/properties/{property_id}/candidates", response_class=HTMLResponse)
def candidates_page(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    return _page(request, session, user, _member_property(session, property_id, user.id))


@router.post("/properties/{property_id}/candidates/reply-days")
async def candidate_reply_days(property_id: int, request: Request, session: Session = Depends(get_session)):
    """The user's delay before the agenda reminds them to answer a candidate (0: never)."""
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    form = await request.form()
    try:
        days = int(str(form.get("days", "")).strip())
    except ValueError:
        days = -1
    if not 0 <= days <= 60:
        raise HTTPException(status_code=400, detail="Indiquez un nombre de jours entre 0 et 60.")
    user.candidate_reply_days = days
    session.add(user)
    session.commit()
    return RedirectResponse(f"/properties/{property_id}/candidates?reply_days=saved", status_code=303)


@router.post("/properties/{property_id}/candidates", response_class=HTMLResponse)
async def add_candidate(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    try:
        candidate = candidates_svc.add(session, property_id, await request.form(), user.id)
    except ValueError as exc:
        return _page(request, session, user, property_, error=str(exc), status_code=400)
    log_activity(session, property_id, user.id, "candidate", f"Candidat ajouté : {candidate.name}")
    return RedirectResponse(f"/properties/{property_id}/candidates#candidate-{candidate.id}", status_code=303)


@router.post("/properties/{property_id}/candidate-documents", response_class=HTMLResponse)
async def save_documents_list(property_id: int, request: Request, session: Session = Depends(get_session)):
    """The list of documents asked: it is the owner's, shared by all their properties."""
    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    if candidate_docs.owner_of(session, property_id, user).id != user.id:
        raise HTTPException(status_code=403, detail="Seul le propriétaire du bien peut modifier cette liste.")
    form = await request.form()
    tenant_text, guarantor_text = str(form.get("tenant", "")), str(form.get("guarantor", ""))
    try:
        if form.get("reset"):
            user.candidate_docs_tenant = user.candidate_docs_guarantor = None
        else:
            candidate_docs.save(user, tenant_text, guarantor_text)
    except ValueError as exc:
        return _page(request, session, user, property_, error=str(exc), status_code=400, draft=(tenant_text, guarantor_text))
    session.add(user)
    session.commit()
    return RedirectResponse(f"/properties/{property_id}/candidates#documents", status_code=303)


@router.post("/properties/{property_id}/candidates/{candidate_id}/documents")
async def check_documents(property_id: int, candidate_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _editable_property(session, property_id, user.id)
    try:
        candidate = candidates_svc.get(session, property_id, candidate_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    tenant, guarantor = candidate_docs.lists(candidate_docs.owner_of(session, property_id, user))
    keys = [str(key) for key in (await request.form()).getlist("doc")]
    candidates_svc.set_documents(session, candidate, keys, tenant, guarantor)
    return RedirectResponse(f"/properties/{property_id}/candidates#docs-{candidate.id}", status_code=303)


@router.post("/properties/{property_id}/candidates/{candidate_id}/retain", response_class=HTMLResponse)
async def retain_candidate(property_id: int, candidate_id: int, request: Request, session: Session = Depends(get_session)):
    """The candidate is chosen: create the lease and open the page to prepare it."""
    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    try:
        candidate = candidates_svc.get(session, property_id, candidate_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    try:
        tenant = candidates_svc.retain(session, property_, candidate, await request.form(), user.id)
    except ValueError as exc:
        return _page(request, session, user, property_, error=str(exc), status_code=400)
    log_activity(session, property_id, user.id, "tenant_add", f"Candidat retenu, bail créé : {tenant.name}", "tenant", tenant.id)
    return RedirectResponse(f"/properties/{property_id}/tenants/{tenant.id}/lease?retained=1", status_code=303)


@router.post("/properties/{property_id}/candidates/{candidate_id}/guarantors", response_class=HTMLResponse)
async def add_guarantor(property_id: int, candidate_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    try:
        candidate = candidates_svc.get(session, property_id, candidate_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    try:
        candidates_svc.add_guarantor(session, candidate, await request.form())
    except ValueError as exc:
        session.rollback()
        return _page(request, session, user, property_, error=str(exc), status_code=400)
    return RedirectResponse(f"/properties/{property_id}/candidates#docs-{candidate_id}", status_code=303)


@router.post("/properties/{property_id}/candidates/{candidate_id}/guarantors/{guarantor_id}", response_class=HTMLResponse)
async def edit_guarantor(property_id: int, candidate_id: int, guarantor_id: int, request: Request,
                         session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    try:
        candidate = candidates_svc.get(session, property_id, candidate_id)
        candidates_svc.update_guarantor(session, candidate, guarantor_id, await request.form())
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        session.rollback()
        return _page(request, session, user, property_, error=str(exc), status_code=400)
    return RedirectResponse(f"/properties/{property_id}/candidates#docs-{candidate_id}", status_code=303)


@router.post("/properties/{property_id}/candidates/{candidate_id}/guarantors/{guarantor_id}/delete")
def delete_guarantor(property_id: int, candidate_id: int, guarantor_id: int, request: Request,
                     session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _editable_property(session, property_id, user.id)
    try:
        candidate = candidates_svc.get(session, property_id, candidate_id)
        candidates_svc.delete_guarantor(session, candidate, guarantor_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return RedirectResponse(f"/properties/{property_id}/candidates#docs-{candidate_id}", status_code=303)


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
            candidates_svc.update(session, candidate, form, user.id)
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
