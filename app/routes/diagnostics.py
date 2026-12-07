"""Technical diagnostics of a property (DPE, electricity, gas, ERP…) and their validity."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlmodel import Session, select

from app.db import get_session
from app.models import Document
from app.routes.web import _editable_property, _member_property, _render, _require_user
from app.services import diagnostics as diagnostics_svc
from app.services.activity import log_activity

router = APIRouter()


def _page(request, session, property_, error=None, form=None, status_code=200, editing=None):
    rows = diagnostics_svc.list_for(session, property_.id)
    documents = list(session.exec(
        select(Document).where(Document.property_id == property_.id, Document.trashed_at.is_(None))
        .order_by(Document.id.desc()).limit(300)
    ).all())
    latest = diagnostics_svc.latest_by_kind(rows)
    response = _render(
        request, "diagnostics.html", session, property=property_, diagnostics=rows,
        latest_ids={row.id for row in latest.values()}, kinds=diagnostics_svc.KINDS, kind_hints=diagnostics_svc.KIND_HINTS,
        missing=[label for key, label in diagnostics_svc.KINDS.items() if key in ("dpe", "erp") and key not in latest],
        ban=diagnostics_svc.rental_ban(property_, latest), today=date.today(), status=diagnostics_svc.status,
        classes=diagnostics_svc.DPE_CLASSES, error=error, form=form or {}, editing=editing,
        documents=documents, document_names={doc.id: doc.display_name for doc in documents},
    )
    response.status_code = status_code
    return response


@router.get("/properties/{property_id}/diagnostics", response_class=HTMLResponse)
def diagnostics_page(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    raw = request.query_params.get("edit", "")
    if raw.isdigit():
        try:
            diagnostic = diagnostics_svc.get(session, property_id, int(raw))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return _page(request, session, property_, form=diagnostics_svc.form_of(diagnostic), editing=diagnostic)
    return _page(request, session, property_)


@router.post("/properties/{property_id}/diagnostics", response_class=HTMLResponse)
async def add_diagnostic(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    form = await request.form()
    try:
        diagnostic = diagnostics_svc.add(session, property_id, diagnostics_svc.parse_form(form, session, property_id))
    except ValueError as exc:
        return _page(request, session, property_, error=str(exc), form=dict(form), status_code=400)
    log_activity(session, property_id, user.id, "diagnostic",
                 f"Diagnostic {diagnostics_svc.KINDS[diagnostic.kind]} du {diagnostic.done_on.strftime('%d/%m/%Y')}")
    return RedirectResponse(f"/properties/{property_id}/diagnostics", status_code=303)


@router.post("/properties/{property_id}/diagnostics/{diagnostic_id}", response_class=HTMLResponse)
async def edit_diagnostic(property_id: int, diagnostic_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    try:
        diagnostic = diagnostics_svc.get(session, property_id, diagnostic_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    form = await request.form()
    try:
        diagnostics_svc.update(session, diagnostic, diagnostics_svc.parse_form(form, session, property_id))
    except ValueError as exc:
        return _page(request, session, property_, error=str(exc), form=dict(form), status_code=400, editing=diagnostic)
    log_activity(session, property_id, user.id, "diagnostic",
                 f"Diagnostic {diagnostics_svc.KINDS[diagnostic.kind]} du {diagnostic.done_on.strftime('%d/%m/%Y')} modifié")
    return RedirectResponse(f"/properties/{property_id}/diagnostics", status_code=303)


@router.post("/properties/{property_id}/diagnostics/{diagnostic_id}/delete")
def delete_diagnostic(property_id: int, diagnostic_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _editable_property(session, property_id, user.id)
    try:
        diagnostics_svc.delete(session, diagnostics_svc.get(session, property_id, diagnostic_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return RedirectResponse(f"/properties/{property_id}/diagnostics", status_code=303)
