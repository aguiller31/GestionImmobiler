"""Read-only JSON API (bearer key) and the « API et webhooks » settings page."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlmodel import Session, select

from app.db import get_session
from app.models import Tenant
from app.routes.web import _render, _require_user
from app.services import agenda as agenda_svc
from app.services import api as api_svc
from app.services import finances as finances_svc
from app.services.properties import list_user_properties

router = APIRouter()


def _api_user(request: Request, session: Session):
    user = api_svc.authenticate(session, request.headers.get("authorization"))
    if user is None:
        raise HTTPException(status_code=401, detail="Clé d’API manquante ou invalide.",
                            headers={"WWW-Authenticate": "Bearer"})
    return user


def _property_json(item) -> dict:
    return {"id": item.id, "name": item.name, "kind": item.kind.value, "address": item.address,
            "surface_m2": item.surface_m2, "furnished": bool(item.is_furnished), "archived": item.archived}


@router.get("/api/v1/properties")
def api_properties(request: Request, session: Session = Depends(get_session)):
    user = _api_user(request, session)
    return {"properties": [_property_json(item) for item in list_user_properties(session, user.id)]}


@router.get("/api/v1/properties/{property_id}/tenants")
def api_tenants(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _api_user(request, session)
    if property_id not in {item.id for item in list_user_properties(session, user.id)}:
        raise HTTPException(status_code=404, detail="Bien introuvable")
    tenants = session.exec(select(Tenant).where(Tenant.property_id == property_id).order_by(Tenant.lease_start.desc())).all()
    return {"tenants": [{
        "id": t.id, "name": t.name, "email": t.email, "phone": t.phone, "rent_cents": t.rent_cents,
        "charges_cents": t.charges_cents, "deposit_cents": t.deposit_cents, "lease_start": t.lease_start,
        "lease_end": t.lease_end, "rent_due_day": t.rent_due_day,
    } for t in tenants]}


@router.get("/api/v1/agenda")
def api_agenda(request: Request, days: int = 90, session: Session = Depends(get_session)):
    user = _api_user(request, session)
    items = agenda_svc.upcoming(session, list_user_properties(session, user.id), horizon_days=max(1, min(days, 730)),
                                 reply_days=agenda_svc.reply_days(user))
    keys = ("date", "kind", "title", "detail", "property_id", "property_name", "overdue")
    return {"items": [{key: item[key] for key in keys} for item in items]}


@router.get("/api/v1/finances/{year}")
def api_finances(year: int, request: Request, session: Session = Depends(get_session)):
    user = _api_user(request, session)
    if not 1990 <= year <= 2100:
        raise HTTPException(status_code=400, detail="Année invalide")
    summary = finances_svc.yearly_summary(session, list_user_properties(session, user.id), year)
    fields = ("rent", "charges", "stays", "income", "expenses", "result")
    return JSONResponse({
        "year": year, "currency": "EUR", "unit": "cents",
        "totals": {key: summary["totals"][key] for key in fields},
        "properties": [{"id": row["property"].id, "name": row["property"].name, **{key: row[key] for key in fields}}
                       for row in summary["rows"]],
    })


# ------------------------------------------------------------- settings page


def _settings(request, session, user, token=None, error=None, status_code=200):
    response = _render(request, "api_settings.html", session, tokens=api_svc.list_tokens(session, user.id),
                       webhooks=api_svc.list_webhooks(session, user.id), new_token=token, error=error,
                       base=str(request.base_url).rstrip("/"))
    response.status_code = status_code
    return response


@router.get("/settings/api", response_class=HTMLResponse)
def api_settings(request: Request, session: Session = Depends(get_session)):
    return _settings(request, session, _require_user(request, session))


@router.post("/settings/api/tokens", response_class=HTMLResponse)
async def api_token_create(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    form = await request.form()
    try:
        token = api_svc.create_token(session, user, str(form.get("label", "")))
    except ValueError as exc:
        return _settings(request, session, user, error=str(exc), status_code=400)
    return _settings(request, session, user, token=token)


@router.post("/settings/api/tokens/{token_id}/delete")
def api_token_delete(token_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    api_svc.revoke_token(session, user.id, token_id)
    return RedirectResponse("/settings/api", status_code=303)


@router.post("/settings/api/webhooks", response_class=HTMLResponse)
async def webhook_create(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    form = await request.form()
    try:
        api_svc.add_webhook(session, user, str(form.get("url", "")))
    except ValueError as exc:
        return _settings(request, session, user, error=str(exc), status_code=400)
    return RedirectResponse("/settings/api#webhooks", status_code=303)


@router.post("/settings/api/webhooks/{hook_id}/test")
def webhook_test(hook_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    hook = next((h for h in api_svc.list_webhooks(session, user.id) if h.id == hook_id), None)
    if hook is None:
        raise HTTPException(status_code=404)
    api_svc.deliver([(hook.id, hook.url, hook.secret)], "ping", {"sent_on": date.today()}, engine=session.get_bind())
    return RedirectResponse("/settings/api#webhooks", status_code=303)


@router.post("/settings/api/webhooks/{hook_id}/delete")
def webhook_delete(hook_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    api_svc.delete_webhook(session, user.id, hook_id)
    return RedirectResponse("/settings/api#webhooks", status_code=303)
