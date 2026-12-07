"""Keys, badges and remotes of a property (section of the property page)."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session

from app.db import get_session
from app.routes.web import _editable_property, _require_user
from app.services import access_items as access_items_svc
from app.services.activity import log_activity

router = APIRouter()


def _back(property_id: int) -> RedirectResponse:
    return RedirectResponse(f"/properties/{property_id}#sec-access", status_code=303)


@router.post("/properties/{property_id}/access-items")
async def add_access_item(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _editable_property(session, property_id, user.id)
    try:
        values = access_items_svc.parse_form(session, property_id, await request.form())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    item = access_items_svc.add(session, property_id, values)
    label = access_items_svc.KINDS[item.kind] + (f" {item.label}" if item.label else "")
    log_activity(session, property_id, user.id, "access_add", f"Ajouté : {label}", "access_item", item.id)
    return _back(property_id)


@router.post("/properties/{property_id}/access-items/{item_id}")
async def edit_access_item(property_id: int, item_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _editable_property(session, property_id, user.id)
    try:
        item = access_items_svc.get(session, property_id, item_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    try:
        values = access_items_svc.parse_form(session, property_id, await request.form())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    access_items_svc.update(session, item, values)
    label = access_items_svc.KINDS[item.kind] + (f" {item.label}" if item.label else "")
    log_activity(session, property_id, user.id, "access_edit", f"Modifié : {label}", "access_item", item.id)
    return _back(property_id)


@router.post("/properties/{property_id}/access-items/{item_id}/returned")
def return_access_item(property_id: int, item_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _editable_property(session, property_id, user.id)
    try:
        item = access_items_svc.get(session, property_id, item_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    access_items_svc.mark_returned(session, item)
    return _back(property_id)


@router.post("/properties/{property_id}/access-items/{item_id}/delete")
def delete_access_item(property_id: int, item_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _editable_property(session, property_id, user.id)
    try:
        item = access_items_svc.get(session, property_id, item_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    access_items_svc.delete(session, item)
    return _back(property_id)
