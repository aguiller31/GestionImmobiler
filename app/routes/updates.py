"""« Mise à jour »: the administrator updates the application from its git repository."""

from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlmodel import Session

from app.config import settings
from app.db import get_session
from app.routes.web import _current_user, _render
from app.services import updates

router = APIRouter()
PAGE = "/settings/updates"


def _closed_reason(request: Request, session: Session) -> str | None:
    signed_in = getattr(request.state, "session_id", None) is not None
    return updates.available(settings, session, _current_user(request, session), signed_in)


def _require_updater(request: Request, session: Session) -> None:
    reason = _closed_reason(request, session)
    if reason is not None:
        raise HTTPException(status_code=403, detail=reason)


@router.get(PAGE, response_class=HTMLResponse)
def updates_page(request: Request, session: Session = Depends(get_session)):
    reason = _closed_reason(request, session)
    if reason is not None:
        return _render(request, "updates.html", session, closed=reason)
    error = request.query_params.get("error")
    try:
        state = updates.status()
    except updates.UpdateError as exc:
        return _render(request, "updates.html", session, closed=str(exc))
    branch = request.query_params.get("branch") or state.branch
    if branch not in state.branches:
        branch = state.branch if state.branch in state.branches else (state.branches[0] if state.branches else "")
    comparison = None
    if branch:
        try:
            comparison = updates.compare(branch)
        except updates.UpdateError as exc:
            error = error or str(exc)
    updates.take_notice(settings)  # seen here: no banner afterwards
    return _render(
        request, "updates.html", session, closed=None, state=state, branch=branch, comparison=comparison,
        news=updates.news(settings), watching=bool(settings.update_check_sec), config_check_sec=settings.update_check_sec,
        checked_at=updates.watch_state(settings).get("checked_at"),
        error=error, job=updates.current_job(), previous=updates.previous(settings),
        systemd=updates.under_systemd(), backup_configured=settings.backup_dir is not None,
    )


@router.post(f"{PAGE}/dismiss")
def dismiss(request: Request, session: Session = Depends(get_session)):
    """« Ignorer » the news found by the watcher (only the administrator sees them)."""
    from app.services.users import admin_user

    user = _current_user(request, session)
    admin = admin_user(session, settings.admin_username) if settings.admin_username else None
    if user is None or admin is None or user.id != admin.id:
        raise HTTPException(status_code=403, detail="Réservé à l’administrateur.")
    updates.dismiss(settings)
    if request.headers.get("HX-Request"):
        return HTMLResponse("")
    return RedirectResponse(PAGE, status_code=303)



@router.post(f"{PAGE}/fetch")
async def fetch(request: Request, session: Session = Depends(get_session)):
    _require_updater(request, session)
    branch = str((await request.form()).get("branch", ""))
    try:
        updates.fetch()
    except updates.UpdateError as exc:
        return RedirectResponse(f"{PAGE}?branch={quote(branch)}&error={quote(str(exc))}", status_code=303)
    return RedirectResponse(f"{PAGE}?branch={quote(branch)}&fetched=1", status_code=303)


@router.post(f"{PAGE}/apply")
async def apply(request: Request, session: Session = Depends(get_session)):
    _require_updater(request, session)
    form = await request.form()
    branch = str(form.get("branch", ""))
    checkout, pull = form.get("checkout") == "1", form.get("pull") == "1"
    backup = form.get("backup") == "1" and settings.backup_dir is not None
    install = True if form.get("install") == "1" else None
    restart = form.get("restart") == "1"
    try:
        updates.start("update", lambda log: updates.apply(settings, branch, checkout, pull, log, backup=backup,
                                                          install=install), restart)
    except updates.UpdateError as exc:
        return RedirectResponse(f"{PAGE}?branch={quote(branch)}&error={quote(str(exc))}", status_code=303)
    return RedirectResponse(f"{PAGE}?branch={quote(branch)}#journal", status_code=303)


@router.post(f"{PAGE}/rollback")
async def rollback(request: Request, session: Session = Depends(get_session)):
    _require_updater(request, session)
    restart = (await request.form()).get("restart") == "1"
    try:
        updates.start("rollback", lambda log: updates.rollback(settings, log), restart)
    except updates.UpdateError as exc:
        return RedirectResponse(f"{PAGE}?error={quote(str(exc))}", status_code=303)
    return RedirectResponse(f"{PAGE}#journal", status_code=303)


@router.post(f"{PAGE}/restart")
def restart(request: Request, session: Session = Depends(get_session)):
    _require_updater(request, session)
    if not updates.under_systemd():
        return RedirectResponse(f"{PAGE}?error={quote('Le service ne tourne pas sous systemd : redémarrez-le à la main.')}",
                                status_code=303)
    job = updates.current_job()
    if job is not None and job.running:
        return RedirectResponse(f"{PAGE}?error={quote('Une mise à jour est en cours.')}", status_code=303)
    updates.request_restart()
    return RedirectResponse(f"{PAGE}?restarting=1", status_code=303)


@router.get(f"{PAGE}/job", response_class=HTMLResponse)
def job_log(request: Request, session: Session = Depends(get_session)):
    _require_updater(request, session)
    return _render(request, "partials/update_job.html", session, job=updates.current_job())
