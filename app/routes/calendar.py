"""Nextcloud agenda and tasks: per-user settings and manual synchronization."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlmodel import Session

from app.config import settings
from app.db import get_session
from app.models import CalendarAccount
from app.routes.interactions import _mail_page
from app.routes.web import _require_user
from app.services import calendar_sync
from app.services.formatting import s

router = APIRouter()


def _app_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


@router.post("/settings/calendar", response_class=HTMLResponse)
async def save_calendar(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    account = calendar_sync.get_account(session, user.id)
    form = await request.form()
    try:
        values = calendar_sync.parse_account_form(form, account)
    except ValueError as exc:
        return _mail_page(request, session, user, error=str(exc), status_code=400)
    created = account is None
    if account is not None and (values.get("events_href", 1) is None or values.get("tasks_href", 1) is None):
        calendar_sync.forget_items(session, account)  # other calendars: everything is sent again
    account = account or CalendarAccount(user_id=user.id, server_url="", username="")
    for key, value in values.items():
        setattr(account, key, value)
    account.app_url = _app_url(request)
    account.last_error = None
    session.add(account)
    session.commit()
    try:
        summary = calendar_sync.sync_user_now(session, user.id, settings.caldav_timeout_sec)
    except calendar_sync.CalDavError as exc:
        return _mail_page(request, session, user, error=f"Réglages enregistrés, mais la synchronisation a échoué : {exc}")
    message = "Agenda Nextcloud connecté. " if created else "Réglages de l’agenda enregistrés. "
    return _mail_page(request, session, user, message=message + _summary(summary))


def _summary(summary: dict) -> str:
    parts = [f"{summary['sent']} élément{s(summary['sent'])} envoyé{s(summary['sent'])}"]
    if summary["deleted"]:
        parts.append(f"{summary['deleted']} retiré{s(summary['deleted'])}")
    if summary["from_nextcloud"]:
        parts.append(f"{summary['from_nextcloud']} tâche{s(summary['from_nextcloud'])} mise{s(summary['from_nextcloud'])} à jour depuis Nextcloud")
    return ", ".join(parts) + "."


@router.post("/settings/calendar/test", response_class=HTMLResponse)
def test_calendar(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    account = calendar_sync.get_account(session, user.id)
    if account is None:
        raise HTTPException(status_code=404, detail="Aucun agenda Nextcloud configuré.")
    try:
        message = calendar_sync.check_connection(account, timeout=settings.caldav_timeout_sec)
    except calendar_sync.CalDavError as exc:
        return _mail_page(request, session, user, error=str(exc))
    return _mail_page(request, session, user, message=message)


@router.post("/settings/calendar/sync", response_class=HTMLResponse)
async def sync_calendar(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    form = await request.form()
    try:
        summary = calendar_sync.sync_user_now(session, user.id, settings.caldav_timeout_sec)
    except calendar_sync.CalDavError as exc:
        error = f"Synchronisation impossible : {exc}"
        if form.get("next") == "/agenda":
            return RedirectResponse("/agenda?sync_error=1", status_code=303)
        return _mail_page(request, session, user, error=error)
    if form.get("next") == "/agenda":
        return RedirectResponse("/agenda?synced=1", status_code=303)
    return _mail_page(request, session, user, message="Synchronisation terminée : " + _summary(summary))


@router.post("/settings/calendar/delete")
def delete_calendar(request: Request, session: Session = Depends(get_session)):
    """Disconnect: the app stops synchronizing (nothing is deleted in Nextcloud)."""
    user = _require_user(request, session)
    account = calendar_sync.get_account(session, user.id)
    if account is not None:
        session.delete(account)
        session.commit()
    return RedirectResponse("/settings/account#calendar", status_code=303)
