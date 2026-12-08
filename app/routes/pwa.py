"""Progressive Web App endpoints: manifest, service worker, offline page,
app badge, and the page that receives files shared to (or opened with) the app."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlmodel import Session
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.config import settings
from app.db import get_session
from app.routes.web import _current_user, _editable_property, _render, _require_user, templates
from app.services import pwa
from app.services.activity import log_activity
from app.services.documents import upload_document
from app.services.properties import list_user_properties

router = APIRouter()

NO_CACHE = {"Cache-Control": "no-cache"}
MAX_SHARED_FILES = 100


@router.get("/manifest.webmanifest", include_in_schema=False)
def web_manifest():
    return JSONResponse(pwa.manifest(), media_type="application/manifest+json", headers=NO_CACHE)


@router.get("/sw.js", include_in_schema=False)
def service_worker():
    source = pwa.service_worker_source(templates.env.globals["asset_version"])
    return Response(
        source,
        media_type="text/javascript; charset=utf-8",
        headers={**NO_CACHE, "Service-Worker-Allowed": "/"},
    )


@router.get("/offline", response_class=HTMLResponse, include_in_schema=False)
def offline_page(request: Request):
    """Shown by the service worker when a page is not available offline.
    Depends on nothing (no user, no database) so that it can be cached."""
    return templates.TemplateResponse(request=request, name="offline.html", context={})


@router.get("/pwa/badge", include_in_schema=False)
def app_badge(request: Request, session: Session = Depends(get_session)):
    user = _current_user(request, session)
    if user is None:
        return JSONResponse({"count": 0}, headers=NO_CACHE)
    properties = [item for item in list_user_properties(session, user.id) if not item.archived]
    return JSONResponse({"count": pwa.badge_count(session, properties)}, headers=NO_CACHE)


@router.get("/share", response_class=HTMLResponse)
def share_page(request: Request, session: Session = Depends(get_session)):
    """Files shared from another app (share target), opened with the app
    (file handlers) or picked here: choose the property and the folder."""
    user = _require_user(request, session)
    properties = [item for item in list_user_properties(session, user.id) if not item.archived]
    return _render(
        request, "share.html", session,
        properties=properties,
        folders=pwa.folder_choices(session, properties),
        max_files=MAX_SHARED_FILES,
        max_size_mb=settings.max_upload_size_bytes // (1024 * 1024),
        error=request.query_params.get("error"),
    )


@router.post("/share-target", include_in_schema=False)
def share_target_without_worker():
    """The service worker normally answers this POST (it keeps the files and
    opens /share). Reaching the server means the worker is not running."""
    return RedirectResponse("/share?error=worker", status_code=303)


@router.post("/share/upload")
async def share_upload(request: Request, session: Session = Depends(get_session)):
    """JSON upload used by the share page; same rules as the documents page."""
    user = _require_user(request, session)
    form = await request.form()
    raw_property = str(form.get("property_id", "")).strip()
    if not raw_property.isdigit():
        return JSONResponse({"ok": False, "errors": ["Choisissez le bien."]}, status_code=400)
    property_ = _editable_property(session, int(raw_property), user.id)
    folders = {item["id"] for item in pwa.folder_choices(session, [property_]).get(property_.id, [])}
    raw_folder = str(form.get("folder_id", "")).strip()
    if raw_folder and (not raw_folder.isdigit() or int(raw_folder) not in folders):
        return JSONResponse({"ok": False, "errors": ["Dossier invalide."]}, status_code=400)
    folder_id = int(raw_folder) if raw_folder else None
    files = [item for item in form.getlist("files") if isinstance(item, StarletteUploadFile) and item.filename]
    if not files:
        return JSONResponse({"ok": False, "errors": ["Aucun fichier reçu."]}, status_code=400)
    if len(files) > MAX_SHARED_FILES:
        return JSONResponse(
            {"ok": False, "errors": [f"{MAX_SHARED_FILES} fichiers au maximum à la fois."]}, status_code=400
        )
    messages, errors, added = [], [], 0
    for uploaded in files:
        try:
            if uploaded.size is not None and uploaded.size > settings.max_upload_size_bytes:
                raise ValueError("Le fichier dépasse la taille maximale autorisée.")
            document, message = upload_document(
                session, property_.id, user.id, uploaded.filename, uploaded.file,
                settings.data_dir, settings.max_upload_size_bytes,
                folder_id=folder_id, library_root=settings.library_path,
            )
            messages.append(message)
            if document is not None:
                added += 1
                log_activity(session, property_.id, user.id, "document_upload",
                             f"Document ajouté : {document.display_name}", "document", document.id)
        except ValueError as exc:
            errors.append(f"{uploaded.filename} : {exc}")
        finally:
            await uploaded.close()
    return JSONResponse({
        "ok": not errors,
        "added": added,
        "messages": messages,
        "errors": errors,
        "redirect": f"/properties/{property_.id}/documents" + (f"?folder={folder_id}" if folder_id else ""),
    })
