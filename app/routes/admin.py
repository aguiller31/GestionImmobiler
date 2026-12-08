"""Service administration pages: backups (and, later, data export and privacy)."""

import json

from fastapi import APIRouter, Depends, HTTPException, Request
from datetime import date

from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from starlette.background import BackgroundTask
from sqlmodel import Session

from app.config import settings
from app.db import get_session
from app.routes.web import _render, _require_user
from app.models import Tenant
from app.routes.contacts import _member_contact
from app.routes.web import _editable_property
from app.services import backups, export_all, privacy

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


# ------------------------------------------------------------- personal data


@router.get("/settings/privacy", response_class=HTMLResponse)
def privacy_page(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    years = settings.privacy_retention_years
    return _render(
        request, "privacy.html", session,
        years=years, expired=privacy.expired_tenants(session, user.id, years),
        done=request.query_params.get("done"),
    )


@router.post("/settings/privacy/tenants/{tenant_id}/anonymize")
def anonymize_tenant(tenant_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    tenant = session.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Locataire introuvable")
    _editable_property(session, tenant.property_id, user.id)
    privacy.anonymize_tenant(session, tenant)
    return RedirectResponse("/settings/privacy?done=1", status_code=303)


@router.get("/contacts/{contact_id}/personal-data.json")
def contact_personal_data(contact_id: int, request: Request, session: Session = Depends(get_session)):
    """Everything known about a person, for a right-of-access request."""
    user = _require_user(request, session)
    contact = _member_contact(session, contact_id, user.id)
    body = json.dumps(privacy.person_export(session, contact), ensure_ascii=False, indent=2)
    return Response(
        body, media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="donnees-contact-{contact.id}.json"'},
    )
