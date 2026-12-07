"""Ownership entities (SCI, indivision) of the user."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlmodel import Session

from app.db import get_session
from app.routes.web import _render, _require_user
from app.services import entities as entities_svc
from app.services.properties import list_user_properties

router = APIRouter()


def _page(request, session, user, error=None, form=None, status_code=200):
    entities = entities_svc.list_for_user(session, user.id)
    properties = list_user_properties(session, user.id)
    response = _render(
        request, "entities.html", session, entities=entities, kinds=entities_svc.KINDS, error=error, form=form or {},
        properties_by_entity={item.id: [p for p in properties if p.entity_id == item.id] for item in entities},
    )
    response.status_code = status_code
    return response


def _own(session, user, entity_id: int):
    try:
        entity = entities_svc.get_for_user(session, user.id, entity_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if entity.user_id != user.id:
        raise HTTPException(status_code=403, detail="Seul le créateur de la structure peut la modifier.")
    return entity


@router.get("/entities", response_class=HTMLResponse)
def entities_page(request: Request, session: Session = Depends(get_session)):
    return _page(request, session, _require_user(request, session))


@router.post("/entities", response_class=HTMLResponse)
async def add_entity(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    form = await request.form()
    try:
        entity = entities_svc.save(session, user.id, entities_svc.parse_form(form))
    except ValueError as exc:
        return _page(request, session, user, error=str(exc), form=form, status_code=400)
    return RedirectResponse(f"/entities#entity-{entity.id}", status_code=303)


@router.post("/entities/{entity_id}", response_class=HTMLResponse)
async def update_entity(entity_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    entity = _own(session, user, entity_id)
    form = await request.form()
    try:
        entities_svc.save(session, user.id, entities_svc.parse_form(form), entity)
    except ValueError as exc:
        return _page(request, session, user, error=str(exc), status_code=400)
    return RedirectResponse(f"/entities#entity-{entity_id}", status_code=303)


@router.post("/entities/{entity_id}/delete")
def delete_entity(entity_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    entities_svc.delete(session, _own(session, user, entity_id))
    return RedirectResponse("/entities", status_code=303)
