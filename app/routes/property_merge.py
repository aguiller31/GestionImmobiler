"""Merge two properties (preview, then confirm)."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlmodel import Session, select

from app.db import get_session
from app.models import MemberRole, Property, PropertyMember
from app.routes.web import _render, _require_user
from app.services import merge as merge_svc
from app.services.activity import log_activity
from app.services.properties import list_user_properties
from app.services.formatting import s

router = APIRouter()


def _owned(session: Session, property_id: int, user_id: int) -> Property:
    """Only an owner of a property may merge it (viewers get 404/403)."""
    member = session.get(PropertyMember, (user_id, property_id))
    property_ = session.get(Property, property_id) if member else None
    if property_ is None:
        raise HTTPException(status_code=404, detail="Bien introuvable")
    if member.role != MemberRole.OWNER:
        raise HTTPException(status_code=403, detail="Seul un propriétaire du bien peut le fusionner.")
    return property_


def _pair(session, user_id: int, property_id: int, other_raw, keep_raw) -> tuple[Property, Property, Property]:
    """(current, target, source) from the query/form values."""
    current = _owned(session, property_id, user_id)
    try:
        other_id = int(str(other_raw))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Choisissez le bien à fusionner.") from exc
    if other_id == property_id:
        raise HTTPException(status_code=400, detail="Choisissez deux biens différents.")
    other = _owned(session, other_id, user_id)
    keep_other = str(keep_raw or "") == str(other.id)
    target, source = (other, current) if keep_other else (current, other)
    return current, target, source


@router.get("/properties/{property_id}/merge", response_class=HTMLResponse)
def merge_page(
    property_id: int, request: Request, session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    current = _owned(session, property_id, user.id)
    owned_ids = set(session.exec(
        select(PropertyMember.property_id)
        .where(PropertyMember.user_id == user.id, PropertyMember.role == MemberRole.OWNER)
    ).all())
    candidates = [
        item for item in list_user_properties(session, user.id)
        if item.id in owned_ids and item.id != current.id
    ]
    other_raw = request.query_params.get("with")
    context = {"property": current, "candidates": candidates, "other": None}
    if other_raw:
        _, target, source = _pair(session, user.id, property_id, other_raw, request.query_params.get("keep"))
        context.update(
            other=source if target.id == current.id else target,
            target=target, source=source,
            preview=merge_svc.preview(session, target, source),
        )
    return _render(request, "property_merge.html", session, **context)


@router.post("/properties/{property_id}/merge")
async def merge_properties(
    property_id: int, request: Request, session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    form = await request.form()
    _, target, source = _pair(session, user.id, property_id, form.get("with"), form.get("keep"))
    if form.get("confirmed") != "1":
        raise HTTPException(status_code=400, detail="Cochez la case de confirmation pour fusionner.")
    choices = {
        field: str(form.get(f"choice_{field}"))
        for field, _ in merge_svc.FIELDS
        if form.get(f"choice_{field}") in {"target", "source", "both"}
    }
    try:
        summary = merge_svc.merge_properties(session, target, source, user.id, choices)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=f"La fusion a échoué, rien n’a été modifié : {exc}") from exc
    detail = f"{summary['files']} fichier{s(summary['files'])} déplacé{s(summary['files'])}"
    if summary["renamed"]:
        detail += f", dont {summary['renamed']} renommé{s(summary['renamed'])} pour éviter un doublon de nom"
    log_activity(
        session, target.id, user.id, "property_merge",
        f"Bien « {summary['source_name']} » fusionné dans ce bien ({detail})", "property", target.id,
    )
    return RedirectResponse(f"/properties/{target.id}?merged=1", status_code=303)
