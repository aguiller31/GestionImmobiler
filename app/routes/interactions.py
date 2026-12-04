"""Routes for contact interactions, call-log import and Gmail (IMAP) sync."""

import uuid
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlmodel import Session, select

from app.config import settings
from app.db import engine, get_session
from app.models import (
    Contact,
    ContactProperty,
    Document,
    DocumentContact,
    DocumentContactStatus,
    Folder,
    Interaction,
    InteractionDocument,
    MailAccount,
    Property,
    PropertyMember,
)
from app.routes.contacts import _member_contact, _member_property, _require_user, templates
from app.services import call_import, interactions as svc, mail_imap
from app.services.contacts import (
    add_email,
    add_phone,
    list_contacts_for_property,
    list_contact_points,
    list_visible_contacts,
    remove_email,
    remove_phone,
)

router = APIRouter()
TMP_MAX_AGE = timedelta(days=1)


# ------------------------------------------------------------------- helpers


def _parse_when(value: str | None) -> datetime:
    value = (value or "").strip()
    if not value:
        return svc.utcnow()
    try:
        return svc.local_to_utc(datetime.fromisoformat(value))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Date invalide.") from exc


def _opt_int(value: str | None) -> int | None:
    value = (value or "").strip()
    if not value:
        return None
    if not value.isdigit():
        raise HTTPException(status_code=400, detail="Nombre invalide.")
    return int(value)


def _int_list(values) -> list[int]:
    return [int(item) for item in values if str(item).isdigit()]


def _properties(session: Session, user_id: int) -> list[Property]:
    return list(
        session.exec(
            select(Property)
            .join(PropertyMember, PropertyMember.property_id == Property.id)
            .where(PropertyMember.user_id == user_id)
            .order_by(Property.name)
        ).all()
    )


def _contact_documents(session: Session, user_id: int, contact_id: int) -> list[Document]:
    return list(
        session.exec(
            select(Document)
            .join(DocumentContact, DocumentContact.document_id == Document.id)
            .join(PropertyMember, PropertyMember.property_id == Document.property_id)
            .where(
                DocumentContact.contact_id == contact_id,
                DocumentContact.status != DocumentContactStatus.REJECTED,
                PropertyMember.user_id == user_id,
                Document.trashed_at.is_(None),
            )
            .order_by(Document.id.desc())
            .limit(200)
        ).all()
    )


def _folders(session: Session, property_id: int | None) -> list[Folder]:
    if property_id is None:
        return []
    return list(
        session.exec(
            select(Folder).where(Folder.property_id == property_id).order_by(Folder.name)
        ).all()
    )


def _accounts(session: Session, user_id: int) -> list[MailAccount]:
    return list(
        session.exec(
            select(MailAccount).where(MailAccount.user_id == user_id).order_by(MailAccount.label)
        ).all()
    )


def _timeline_context(
    session: Session,
    user_id: int,
    contact_id: int,
    kind: str,
    property_id: int | None,
    year: int | None,
    page: int,
) -> dict:
    result = svc.timeline(
        session, user_id, contact_id,
        kind=kind or None, property_id=property_id, year=year, page=page,
    )
    items = []
    for entry in result["items"]:
        row = svc.present(entry["interaction"], settings.gmail_account_index)
        row["property_name"] = entry["property_name"]
        row["documents"] = entry["documents"]
        items.append(row)
    return {
        "contact_id": contact_id,
        "items": items,
        "page": result["page"],
        "pages": result["pages"],
        "total": result["total"],
        "kind": kind,
        "property_id": property_id,
        "year": year,
        "kinds": svc.KIND_LABELS,
        "years": svc.years_for_contact(session, user_id, contact_id),
        "properties": _properties(session, user_id),
        "accounts": _accounts(session, user_id),
    }


def _timeline_response(request, session, user, contact_id, kind="", property_id=None, year=None, page=1):
    context = _timeline_context(session, user.id, contact_id, kind, property_id, year, page)
    return templates.TemplateResponse(
        request=request, name="partials/interaction_timeline.html", context=context
    )


def _cleanup_tmp() -> Path:
    tmp = settings.data_dir / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    limit = datetime.now().timestamp() - TMP_MAX_AGE.total_seconds()
    for path in tmp.glob("call_*.upload"):
        if path.stat().st_mtime < limit:
            path.unlink(missing_ok=True)
    return tmp


# ------------------------------------------------------- contact coordinates


@router.post("/contacts/{contact_id}/emails")
def contact_add_email(
    contact_id: int, request: Request, email: str = Form(""), session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    _member_contact(session, contact_id, user.id)
    try:
        add_email(session, contact_id, email)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(f"/contacts/{contact_id}", status_code=303)


@router.post("/contacts/{contact_id}/emails/{email_id}/delete")
def contact_remove_email(
    contact_id: int, email_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    _member_contact(session, contact_id, user.id)
    try:
        remove_email(session, contact_id, email_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return RedirectResponse(f"/contacts/{contact_id}", status_code=303)


@router.post("/contacts/{contact_id}/phones")
def contact_add_phone(
    contact_id: int, request: Request, phone: str = Form(""), session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    _member_contact(session, contact_id, user.id)
    try:
        add_phone(session, contact_id, phone)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(f"/contacts/{contact_id}", status_code=303)


@router.post("/contacts/{contact_id}/phones/{phone_id}/delete")
def contact_remove_phone(
    contact_id: int, phone_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    _member_contact(session, contact_id, user.id)
    try:
        remove_phone(session, contact_id, phone_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return RedirectResponse(f"/contacts/{contact_id}", status_code=303)


@router.get("/contacts/{contact_id}/points", response_class=HTMLResponse)
def contact_points(contact_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    contact = _member_contact(session, contact_id, user.id)
    emails, phones = list_contact_points(session, contact_id)
    return templates.TemplateResponse(
        request=request,
        name="partials/contact_points.html",
        context={"contact": contact, "emails": emails, "phones": phones},
    )


# ------------------------------------------------------------- timeline & CRUD


@router.get("/contacts/{contact_id}/interactions", response_class=HTMLResponse)
def contact_interactions(
    contact_id: int,
    request: Request,
    kind: str = "",
    property_id: str = "",
    year: str = "",
    page: int = 1,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_contact(session, contact_id, user.id)
    return _timeline_response(
        request, session, user, contact_id, kind, _opt_int(property_id), _opt_int(year), page
    )


@router.get("/contacts/{contact_id}/interactions/panel", response_class=HTMLResponse)
def contact_interactions_panel(
    contact_id: int, request: Request, session: Session = Depends(get_session)
):
    """The whole 'Échanges' section (quick-add forms, sync buttons, timeline)."""
    user = _require_user(request, session)
    contact = _member_contact(session, contact_id, user.id)
    context = _timeline_context(session, user.id, contact_id, "", None, None, 1)
    emails, _ = list_contact_points(session, contact_id)
    context.update(
        {
            "contact": contact,
            "documents": _contact_documents(session, user.id, contact_id),
            "accounts": _accounts(session, user.id),
            "has_emails": bool(emails),
            "now_input": svc.utc_to_local(svc.utcnow()).strftime("%Y-%m-%dT%H:%M"),
            "sync": mail_imap.sync_status(),
        }
    )
    return templates.TemplateResponse(
        request=request, name="partials/interaction_panel.html", context=context
    )


@router.post("/contacts/{contact_id}/interactions", response_class=HTMLResponse)
async def create_contact_interaction(
    contact_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    _member_contact(session, contact_id, user.id)
    form = await request.form()
    minutes = _opt_int(str(form.get("duration_minutes", "")))
    try:
        svc.create_interaction(
            session,
            contact_id=contact_id,
            user_id=user.id,
            kind=str(form.get("kind", "note")),
            occurred_at=_parse_when(str(form.get("occurred_at", ""))),
            direction=str(form.get("direction", "none")),
            duration_seconds=minutes * 60 if minutes is not None else None,
            subject=str(form.get("subject", "")),
            summary=str(form.get("summary", "")),
            property_id=_opt_int(str(form.get("property_id", ""))),
            document_ids=_int_list(form.getlist("document_ids")),
        )
    except (ValueError, LookupError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _timeline_response(request, session, user, contact_id)


@router.post("/properties/{property_id}/interactions")
async def create_property_interaction(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    form = await request.form()
    contact_id = _opt_int(str(form.get("contact_id", "")))
    if contact_id is None:
        raise HTTPException(status_code=400, detail="Choisissez un contact.")
    _member_contact(session, contact_id, user.id)
    minutes = _opt_int(str(form.get("duration_minutes", "")))
    try:
        svc.create_interaction(
            session,
            contact_id=contact_id,
            user_id=user.id,
            kind=str(form.get("kind", "note")),
            occurred_at=_parse_when(str(form.get("occurred_at", ""))),
            direction=str(form.get("direction", "none")),
            duration_seconds=minutes * 60 if minutes is not None else None,
            summary=str(form.get("summary", "")),
            property_id=property_id,
        )
    except (ValueError, LookupError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(f"/properties/{property_id}", status_code=303)


@router.get("/properties/{property_id}/interactions/recent", response_class=HTMLResponse)
def property_recent_interactions(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    rows = svc.recent_for_property(session, property_id, 10)
    items = []
    for entry in rows:
        row = svc.present(entry["interaction"], settings.gmail_account_index)
        row["contact_name"] = entry["contact_name"]
        items.append(row)
    contacts = list_contacts_for_property(session, property_id)
    return templates.TemplateResponse(
        request=request,
        name="partials/recent_interactions.html",
        context={
            "property": property_,
            "items": items,
            "contacts": contacts,
            "kinds": svc.KIND_LABELS,
            "now_input": svc.utc_to_local(svc.utcnow()).strftime("%Y-%m-%dT%H:%M"),
            "accounts": _accounts(session, user.id),
            "sync": mail_imap.sync_status(),
        },
    )


def _row_response(request, session, user, interaction, template="partials/interaction_row.html", extra=None):
    row = svc.present(interaction, settings.gmail_account_index)
    row["property_name"] = None
    if interaction.property_id:
        prop = session.get(Property, interaction.property_id)
        row["property_name"] = prop.name if prop else None
    row["documents"] = list(
        session.exec(
            select(Document)
            .join(InteractionDocument, InteractionDocument.document_id == Document.id)
            .where(InteractionDocument.interaction_id == interaction.id, Document.trashed_at.is_(None))
        ).all()
    )
    context = {
        "item": row,
        "kinds": svc.KIND_LABELS,
        "properties": _properties(session, user.id),
        "documents": _contact_documents(session, user.id, interaction.contact_id),
        "accounts": _accounts(session, user.id),
    }
    context.update(extra or {})
    return templates.TemplateResponse(request=request, name=template, context=context)


def _interaction_or_404(session, interaction_id, user_id) -> Interaction:
    try:
        return svc.get_interaction(session, interaction_id, user_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/interactions/{interaction_id}", response_class=HTMLResponse)
def interaction_row(interaction_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    interaction = _interaction_or_404(session, interaction_id, user.id)
    return _row_response(request, session, user, interaction)


@router.get("/interactions/{interaction_id}/edit", response_class=HTMLResponse)
def interaction_edit_form(interaction_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    interaction = _interaction_or_404(session, interaction_id, user.id)
    return _row_response(request, session, user, interaction, "partials/interaction_edit.html")


@router.post("/interactions/{interaction_id}", response_class=HTMLResponse)
async def interaction_update(interaction_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _interaction_or_404(session, interaction_id, user.id)
    form = await request.form()
    minutes = _opt_int(str(form.get("duration_minutes", "")))
    when = str(form.get("occurred_at", "")).strip()
    try:
        interaction = svc.update_interaction(
            session,
            interaction_id,
            user.id,
            kind=str(form.get("kind")) if form.get("kind") else None,
            direction=str(form.get("direction")) if form.get("direction") else None,
            occurred_at=_parse_when(when) if when else None,
            duration_seconds=minutes * 60 if minutes is not None else None,
            subject=str(form.get("subject")) if form.get("subject") is not None else None,
            summary=str(form.get("summary", "")),
            property_id=_opt_int(str(form.get("property_id", ""))),
            set_property=True,
        )
    except (ValueError, LookupError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _row_response(request, session, user, interaction)


@router.post("/interactions/{interaction_id}/delete", response_class=HTMLResponse)
def interaction_delete(interaction_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _interaction_or_404(session, interaction_id, user.id)
    svc.delete_interaction(session, interaction_id, user.id)
    return HTMLResponse("")


@router.post("/interactions/{interaction_id}/documents", response_class=HTMLResponse)
def interaction_link_document(
    interaction_id: int, request: Request, document_id: int = Form(...), session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    interaction = _interaction_or_404(session, interaction_id, user.id)
    try:
        svc.link_document(session, interaction_id, document_id, user.id)
    except (ValueError, LookupError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _row_response(request, session, user, interaction)


@router.post("/interactions/{interaction_id}/documents/{document_id}/delete", response_class=HTMLResponse)
def interaction_unlink_document(
    interaction_id: int, document_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    interaction = _interaction_or_404(session, interaction_id, user.id)
    svc.unlink_document(session, interaction_id, document_id, user.id)
    return _row_response(request, session, user, interaction)


# ---------------------------------------------------------------- call import


def _call_page(request, session, user, **extra):
    files = [path.name for path in call_import.list_call_files(
        settings.call_import_dir, settings.call_import_max_bytes
    )]
    context = {
        "users": [], "current_user": user,
        "directory_enabled": settings.call_import_dir is not None,
        "directory": str(settings.call_import_dir) if settings.call_import_dir else "",
        "files": files, "auto": settings.call_import_auto,
        "preview": None, "token": None, "result": None, "error": None,
    }
    context.update(extra)
    from app.services.users import list_users

    context["users"] = list_users(session)
    return templates.TemplateResponse(request=request, name="calls_settings.html", context=context)


@router.get("/settings/calls", response_class=HTMLResponse)
def calls_settings(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    return _call_page(request, session, user)


@router.post("/settings/calls/preview", response_class=HTMLResponse)
async def calls_preview(request: Request, file: UploadFile = File(...), session: Session = Depends(get_session)):
    user = _require_user(request, session)
    tmp = _cleanup_tmp()
    token = uuid.uuid4().hex
    target = tmp / f"call_{token}.upload"
    size = 0
    try:
        with target.open("wb") as handle:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > settings.call_import_max_bytes:
                    raise HTTPException(status_code=413, detail="Fichier trop volumineux.")
                handle.write(chunk)
        ids = [contact.id for contact in list_visible_contacts(session, user.id)]
        preview = call_import.preview_file(
            session, target, ids, call_import.parse_columns(settings.call_import_columns)
        )
    except call_import.CallFormatError as exc:
        target.unlink(missing_ok=True)
        return _call_page(request, session, user, error=str(exc))
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return _call_page(request, session, user, preview=preview, token=token)


@router.post("/settings/calls/confirm", response_class=HTMLResponse)
def calls_confirm(request: Request, token: str = Form(...), session: Session = Depends(get_session)):
    user = _require_user(request, session)
    if not token.isalnum() or len(token) != 32:
        raise HTTPException(status_code=400, detail="Jeton invalide.")
    target = settings.data_dir / "tmp" / f"call_{token}.upload"
    if not target.is_file():
        return _call_page(request, session, user, error="Le fichier a expiré, rechargez-le.")
    try:
        ids = [contact.id for contact in list_visible_contacts(session, user.id)]
        result = call_import.import_file(
            session, target, ids, user.id, call_import.parse_columns(settings.call_import_columns)
        )
    except call_import.CallFormatError as exc:
        return _call_page(request, session, user, error=str(exc))
    finally:
        target.unlink(missing_ok=True)
    return _call_page(request, session, user, result=result)


@router.post("/settings/calls/cancel")
def calls_cancel(request: Request, token: str = Form(...), session: Session = Depends(get_session)):
    _require_user(request, session)
    if token.isalnum() and len(token) == 32:
        (settings.data_dir / "tmp" / f"call_{token}.upload").unlink(missing_ok=True)
    return RedirectResponse("/settings/calls", status_code=303)


@router.post("/settings/calls/directory", response_class=HTMLResponse)
def calls_directory(
    request: Request, name: str = Form(""), session: Session = Depends(get_session)
):
    """Import (and delete) the files of CALL_IMPORT_DIR, optionally only one."""
    user = _require_user(request, session)
    if settings.call_import_dir is None:
        raise HTTPException(status_code=400, detail="CALL_IMPORT_DIR n’est pas configuré.")
    result = call_import.process_directory(
        session,
        settings.call_import_dir,
        max_bytes=settings.call_import_max_bytes,
        columns=call_import.parse_columns(settings.call_import_columns),
        only=name or None,
    )
    return _call_page(request, session, user, result=result)


# ------------------------------------------------------------- mail accounts


def _mail_page(request, session, user, message=None, error=None):
    from app.services.users import list_users

    return templates.TemplateResponse(
        request=request,
        name="mail_settings.html",
        context={
            "users": list_users(session),
            "current_user": user,
            "accounts": _accounts(session, user.id),
            "message": message,
            "error": error,
            "index": settings.gmail_account_index,
        },
    )


def _account_fields(label, imap_host, username, password_env, folder) -> dict:
    label, imap_host = label.strip(), imap_host.strip() or "imap.gmail.com"
    username, password_env, folder = username.strip(), password_env.strip(), folder.strip()
    folder = folder or "[Gmail]/All Mail"
    if not label or not username or "@" not in username:
        raise HTTPException(status_code=400, detail="Nom et adresse du compte obligatoires.")
    if not password_env.replace("_", "").isalnum() or password_env[0].isdigit():
        raise HTTPException(
            status_code=400,
            detail="Indiquez le NOM d’une variable d’environnement (ex. GMAIL_APP_PASSWORD), pas le mot de passe.",
        )
    if len(label) > 100 or len(imap_host) > 255 or len(username) > 254 or len(folder) > 255:
        raise HTTPException(status_code=400, detail="Champ trop long.")
    return {
        "label": label, "imap_host": imap_host, "username": username,
        "password_env": password_env, "folder": folder,
    }


@router.get("/settings/mail", response_class=HTMLResponse)
def mail_settings(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    return _mail_page(request, session, user)


@router.post("/settings/mail")
def mail_add(
    request: Request,
    label: str = Form(""), imap_host: str = Form("imap.gmail.com"), username: str = Form(""),
    password_env: str = Form(""), folder: str = Form("[Gmail]/All Mail"),
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    session.add(MailAccount(user_id=user.id, **_account_fields(label, imap_host, username, password_env, folder)))
    session.commit()
    return RedirectResponse("/settings/mail", status_code=303)


def _own_account(session: Session, account_id: int, user_id: int) -> MailAccount:
    account = session.get(MailAccount, account_id)
    if account is None or account.user_id != user_id:
        raise HTTPException(status_code=404, detail="Compte introuvable.")
    return account


@router.post("/settings/mail/{account_id}")
def mail_edit(
    account_id: int, request: Request,
    label: str = Form(""), imap_host: str = Form("imap.gmail.com"), username: str = Form(""),
    password_env: str = Form(""), folder: str = Form("[Gmail]/All Mail"),
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    account = _own_account(session, account_id, user.id)
    for key, value in _account_fields(label, imap_host, username, password_env, folder).items():
        setattr(account, key, value)
    session.add(account)
    session.commit()
    return RedirectResponse("/settings/mail", status_code=303)


@router.post("/settings/mail/{account_id}/delete")
def mail_delete(account_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    session.delete(_own_account(session, account_id, user.id))
    session.commit()
    return RedirectResponse("/settings/mail", status_code=303)


@router.post("/settings/mail/{account_id}/test", response_class=HTMLResponse)
def mail_test(account_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    account = _own_account(session, account_id, user.id)
    ok, message = mail_imap.check_connection(account, settings.mail_timeout_sec)
    return _mail_page(request, session, user, message=message if ok else None, error=None if ok else message)


# ------------------------------------------------------------------ mail sync


def _sync_partial(request, user_id=None):
    return templates.TemplateResponse(
        request=request, name="partials/mail_sync_status.html", context={"sync": mail_imap.sync_status()}
    )


def _parse_start(value: str) -> datetime | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Date de départ invalide.") from exc


@router.post("/contacts/{contact_id}/mail-sync", response_class=HTMLResponse)
def mail_sync_contact(
    contact_id: int, request: Request,
    account_id: int = Form(...), start_date: str = Form(""),
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_contact(session, contact_id, user.id)
    account = _own_account(session, account_id, user.id)
    mail_imap.start_sync(
        engine, account.id, [contact_id], user.id,
        timeout=settings.mail_timeout_sec, start_date=_parse_start(start_date),
    )
    return _sync_partial(request)


@router.post("/properties/{property_id}/mail-sync", response_class=HTMLResponse)
def mail_sync_property(
    property_id: int, request: Request,
    account_id: int = Form(...), start_date: str = Form(""),
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    account = _own_account(session, account_id, user.id)
    contact_ids = [contact.id for contact in list_contacts_for_property(session, property_id)]
    mail_imap.start_sync(
        engine, account.id, contact_ids, user.id,
        timeout=settings.mail_timeout_sec, start_date=_parse_start(start_date),
    )
    return _sync_partial(request)


@router.get("/mail-sync/status", response_class=HTMLResponse)
def mail_sync_status(request: Request, session: Session = Depends(get_session)):
    _require_user(request, session)
    return _sync_partial(request)


# ---------------------------------------------------------------- attachments


@router.get("/interactions/{interaction_id}/attachments", response_class=HTMLResponse)
def attachments_list(
    interaction_id: int, request: Request, account_id: int, session: Session = Depends(get_session)
):
    """Explicit click only: reads ONE message from the mailbox to list its files."""
    user = _require_user(request, session)
    interaction = _interaction_or_404(session, interaction_id, user.id)
    account = _own_account(session, account_id, user.id)
    if interaction.source != "gmail" or not interaction.external_id:
        raise HTTPException(status_code=400, detail="Cet échange n’est pas un e-mail.")
    error, items = None, []
    try:
        imap = mail_imap.open_mailbox(account, settings.mail_timeout_sec)
        try:
            items = mail_imap.list_attachments(
                imap, interaction.external_id, settings.mail_attachment_max_bytes
            )
        finally:
            mail_imap.close_mailbox(imap)
    except Exception as exc:
        error = mail_imap.friendly_error(exc)
    properties = _properties(session, user.id)
    folders = _folders(session, interaction.property_id)
    return templates.TemplateResponse(
        request=request,
        name="partials/attachment_picker.html",
        context={
            "interaction": interaction, "account": account, "items": items, "error": error,
            "properties": properties, "folders": folders,
            "max_mb": settings.mail_attachment_max_bytes // (1024 * 1024),
        },
    )


@router.post("/interactions/{interaction_id}/attachments", response_class=HTMLResponse)
async def attachments_import(interaction_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    interaction = _interaction_or_404(session, interaction_id, user.id)
    form = await request.form()
    account = _own_account(session, int(str(form.get("account_id", "0")) or 0), user.id)
    property_id = _opt_int(str(form.get("property_id", ""))) or interaction.property_id
    if property_id is None:
        raise HTTPException(status_code=400, detail="Choisissez le bien de destination.")
    _member_property(session, property_id, user.id)
    folder_id = _opt_int(str(form.get("folder_id", "")))
    selection = {
        index: {"folder_id": folder_id, "sensitive": form.get(f"sensitive_{index}") == "1"}
        for index in _int_list(form.getlist("attachment"))
    }
    if not selection:
        raise HTTPException(status_code=400, detail="Aucune pièce jointe sélectionnée.")
    report, error = None, None
    try:
        imap = mail_imap.open_mailbox(account, settings.mail_timeout_sec)
        try:
            report = mail_imap.import_attachments(
                session, imap, interaction, interaction.external_id, selection,
                property_id=property_id, user_id=user.id,
                data_dir=settings.data_dir, library_root=settings.library_path,
                max_bytes=settings.mail_attachment_max_bytes,
                max_upload_bytes=settings.max_upload_size_bytes,
            )
        finally:
            mail_imap.close_mailbox(imap)
    except Exception as exc:
        error = mail_imap.friendly_error(exc)
    return templates.TemplateResponse(
        request=request, name="partials/attachment_report.html",
        context={"report": report, "error": error},
    )
