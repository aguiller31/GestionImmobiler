"""« Mes listes »: what to do and bring for each kind of appointment, and the lists ticked on the
agenda (services/checklists.py)."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlmodel import Session

from app.db import get_session
from app.routes.landlord import _safe_next
from app.routes.web import _render, _require_user
from app.services import checklists

router = APIRouter()
BASE = "/settings/checklists"


@router.get(BASE, response_class=HTMLResponse)
def checklists_page(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    lists = checklists.lists(session, user.id)
    return _render(
        request, "checklists.html", session,
        kinds=checklists.KINDS, lists=lists, customised=checklists.customised(session, user.id),
        saved=request.query_params.get("saved"), error=request.query_params.get("error"),
    )


@router.post(BASE + "/{kind}")
async def save_checklist(kind: str, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    form = await request.form()
    try:
        if form.get("action") == "reset":
            checklists.reset(session, user, kind)
        else:
            checklists.save(session, user, kind, str(form.get("todo", "")), str(form.get("bring", "")))
    except ValueError as exc:
        return RedirectResponse(f"{BASE}?error={quote(str(exc))}#list-{quote(kind)}", status_code=303)
    return RedirectResponse(f"{BASE}?saved={quote(kind)}#list-{quote(kind)}", status_code=303)


@router.post("/checklists/{ref}")
async def tick_checklist(ref: str, request: Request, session: Session = Depends(get_session)):
    """Keep the ticked items of an appointment. HTMX sends it on each change (204), the
    « Enregistrer » button without JavaScript (back to the page)."""
    user = _require_user(request, session)
    form = await request.form()
    try:
        if "kind" in form:
            checklists.choose(session, user.id, ref, str(form.get("kind", "")))
        else:
            checklists.tick(session, user.id, ref, form.getlist("done"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if request.headers.get("HX-Request"):
        return Response(status_code=204)
    return RedirectResponse(_safe_next(form.get("next"), "/agenda") + f"#{ref}", status_code=303)
