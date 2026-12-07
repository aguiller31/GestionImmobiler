"""Service administration pages: backups (and, later, data export and privacy)."""

from fastapi import APIRouter, Depends, Request
from datetime import date

from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from starlette.background import BackgroundTask
from sqlmodel import Session

from app.config import settings
from app.db import get_session
from app.routes.web import _render, _require_user
from app.services import backups, export_all

router = APIRouter()


@router.get("/settings/backups", response_class=HTMLResponse)
def backups_page(request: Request, session: Session = Depends(get_session)):
    _require_user(request, session)
    return _render(request, "backups.html", session, backup=backups.overview(settings))


@router.post("/settings/backups/run")
def backup_now(request: Request, session: Session = Depends(get_session)):
    _require_user(request, session)
    if settings.backup_dir is None:
        return RedirectResponse("/settings/backups", status_code=303)
    backups.run_backup_in_background(settings)
    return RedirectResponse("/settings/backups?started=1", status_code=303)


@router.post("/settings/export")
def export_everything(request: Request, session: Session = Depends(get_session)):
    """ZIP of the database and the whole file library, deleted once sent."""
    _require_user(request, session)
    archive = export_all.build_export(settings.data_dir, settings.library_path, settings.tmp_path)
    return FileResponse(
        archive,
        media_type="application/zip",
        filename=f"gestion-immobiliere-{date.today().isoformat()}.zip",
        background=BackgroundTask(archive.unlink, missing_ok=True),
    )
