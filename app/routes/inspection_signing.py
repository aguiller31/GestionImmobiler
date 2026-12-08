"""Electronic check-in/out report (services/inspection_signing.py): signing on the landlord's device,
the copy to the tenant, the signing link, and the tenant's pages behind that link."""

from __future__ import annotations

import base64

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from sqlmodel import Session, select

from app.config import settings
from app.db import get_session
from app.models import (
    Inspection,
    InspectionPhoto,
    InspectionStatus,
    Photo,
    Property,
    PropertyMember,
    Tenant,
)
from app.routes.inspections import (
    KIND_LABELS,
    _context,
    _current_user,
    _inspection,
    _property,
    templates,
)
from app.services import inspection_signing as signing
from app.services import mailer
from app.services import portal as portal_svc
from app.services import signature as signature_svc
from app.services.activity import log_activity
from app.services.inspections import get_inspection_bundle
from app.services.photos import photo_derivative_path

router = APIRouter()
MAX_DATA_URL = 3_000_000


def _image(form) -> bytes:
    """The drawing sent by static/js/signature_pad.js (a PNG data URL)."""
    value = str(form.get("image", ""))
    if not value.startswith("data:image/") or "," not in value or len(value) > MAX_DATA_URL:
        raise ValueError("Signez dans le cadre avant de valider.")
    try:
        return base64.b64decode(value.split(",", 1)[1], validate=True)
    except ValueError as exc:
        raise ValueError("Signature illisible : recommencez.") from exc


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _base(property_id: int, inspection_id: int) -> str:
    return f"/properties/{property_id}/inspections/{inspection_id}/signatures"


def _archive_if_complete(session: Session, inspection: Inspection, user_id: int | None, was_signed: bool) -> None:
    if not was_signed and signing.is_signed(signing.signatures(session, inspection.id)):
        signing.archive(session, inspection, user_id, settings.data_dir, settings.max_upload_size_bytes,
                        settings.library_path)
        log_activity(session, inspection.property_id, user_id, "document",
                     f"{KIND_LABELS[inspection.kind]} signé électroniquement", "inspection", inspection.id)


def _page(request: Request, session: Session, property_id: int, inspection_id: int, **extra):
    property_ = _property(request, session, property_id)
    inspection = _inspection(session, property_id, inspection_id)
    user = _current_user(request, session)
    rows = signing.signatures(session, inspection_id)
    tenant = session.get(Tenant, inspection.tenant_id) if inspection.tenant_id else None
    context = _context(request, session, property_)
    context.update(
        inspection=inspection, tenant=tenant, signatures=rows, signed=signing.is_signed(rows),
        valid=signing.is_valid(session, inspection, rows), roles=signing.ROLES,
        landlord_name=_landlord_name(user, property_), has_saved=signature_svc.get(session, user.id) is not None,
        links=signing.links(session, inspection_id), remarks=signing.remarks(session, inspection_id),
        window=signing.can_remark(inspection, rows), now=signing.utcnow(),
        error=request.query_params.get("error"), done=request.query_params.get("done"), b64=_b64, **extra,
    )
    return templates.TemplateResponse(request=request, name="inspection_signatures.html", context=context)


def _landlord_name(user, property_) -> str:
    from app.services.identity import display_name

    return display_name(user, property_)


@router.get("/properties/{property_id}/inspections/{inspection_id}/signatures", response_class=HTMLResponse)
def signatures_page(property_id: int, inspection_id: int, request: Request, session: Session = Depends(get_session)):
    return _page(request, session, property_id, inspection_id)


@router.post("/properties/{property_id}/inspections/{inspection_id}/signatures")
async def add_signature(property_id: int, inspection_id: int, request: Request, session: Session = Depends(get_session)):
    """Step 1: a signature drawn on this device (landlord or tenant), or the landlord's saved one."""
    from urllib.parse import quote

    _property(request, session, property_id)
    inspection = _inspection(session, property_id, inspection_id)
    user = _current_user(request, session)
    form = await request.form()
    role = str(form.get("role", ""))
    was_signed = signing.is_signed(signing.signatures(session, inspection_id))
    try:
        if role == "landlord" and form.get("use_saved"):
            saved = signature_svc.get(session, user.id)
            if saved is None:
                raise ValueError("Aucune signature enregistrée dans « Mon compte ».")
            signing.sign(session, inspection, role, str(form.get("name", "")), image=(saved.jpeg, saved.width, saved.height))
        else:
            signing.sign(session, inspection, role, str(form.get("name", "")), _image(form))
    except ValueError as exc:
        return RedirectResponse(f"{_base(property_id, inspection_id)}?error={quote(str(exc))}", status_code=303)
    _archive_if_complete(session, inspection, user.id, was_signed)
    return RedirectResponse(f"{_base(property_id, inspection_id)}?done=signed", status_code=303)


@router.post("/properties/{property_id}/inspections/{inspection_id}/signatures/link", response_class=HTMLResponse)
async def create_signing_link(property_id: int, inspection_id: int, request: Request,
                              session: Session = Depends(get_session)):
    """Step 4: a link for the tenant to read and sign from home, sent by e-mail if asked."""
    property_ = _property(request, session, property_id)
    inspection = _inspection(session, property_id, inspection_id)
    user = _current_user(request, session)
    form = await request.form()
    name, email = str(form.get("name", "")), str(form.get("email", "")).strip()
    try:
        token = signing.create_link(session, inspection, name, email)
    except ValueError as exc:
        return _page(request, session, property_id, inspection_id, link_error=str(exc))
    link = f"{str(request.base_url).rstrip('/')}/locataire/edl/{token}"
    sent, send_error = False, None
    if email and form.get("send"):
        body = (f"Bonjour,\n\nVoici l’{KIND_LABELS[inspection.kind].lower()} du logement {property_.address or property_.name}, "
                f"du {inspection.inspection_date.strftime('%d/%m/%Y')}. Vous pouvez le relire, avec ses photos, "
                f"puis le signer en ligne :\n\n{link}\n\nCe lien personnel est valable {signing.LINK_DAYS} jours. "
                "Une copie signée vous sera ensuite remise.\n\nBien cordialement,\n" + _landlord_name(user, property_))
        try:
            mailer.send_as_user(session, user, [email], f"État des lieux à signer — {property_.address or property_.name}", body)
            sent = True
        except ValueError as exc:
            send_error = str(exc)
    log_activity(session, property_id, user.id, "inspection", f"Lien de signature de l’état des lieux créé pour {name}",
                 "inspection", inspection.id)
    return _page(request, session, property_id, inspection_id, new_link=link, link_sent=sent, send_error=send_error)


@router.get("/properties/{property_id}/inspections/{inspection_id}/signed.pdf")
def signed_pdf(property_id: int, inspection_id: int, request: Request, session: Session = Depends(get_session)):
    _property(request, session, property_id)
    inspection = _inspection(session, property_id, inspection_id)
    return Response(signing.report_pdf(session, inspection), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{signing.filename(inspection)}"'})


@router.post("/properties/{property_id}/inspections/{inspection_id}/signatures/send-copy")
async def send_copy(property_id: int, inspection_id: int, request: Request, session: Session = Depends(get_session)):
    """Step 2: the signed report sent to the tenant by e-mail, as a PDF."""
    from urllib.parse import quote

    property_ = _property(request, session, property_id)
    inspection = _inspection(session, property_id, inspection_id)
    user = _current_user(request, session)
    form = await request.form()
    rows = signing.signatures(session, inspection_id)
    tenant = session.get(Tenant, inspection.tenant_id) if inspection.tenant_id else None
    email = str(form.get("email", "")).strip() or (tenant.email if tenant else "")
    try:
        if not signing.is_signed(rows):
            raise ValueError("L’état des lieux doit d’abord être signé par le bailleur et le locataire.")
        window = signing.can_remark(inspection, rows)
        extra = (f"Vous pouvez demander à le compléter jusqu’au {window['until'].strftime('%d/%m/%Y')}, et pour le "
                 f"chauffage jusqu’au {window['heating_until'].strftime('%d/%m/%Y')}, en répondant à ce message "
                 "ou depuis votre espace locataire.\n\n") if window else ""
        body = (f"Bonjour,\n\nVous trouverez ci-joint l’{KIND_LABELS[inspection.kind].lower()} signé du logement "
                f"{property_.address or property_.name}.\n\n{extra}Bien cordialement,\n{_landlord_name(user, property_)}")
        mailer.send_as_user(session, user, [email], f"{KIND_LABELS[inspection.kind]} signé — {property_.address or property_.name}",
                            body, [(signing.filename(inspection), signing.report_pdf(session, inspection))])
    except ValueError as exc:
        return RedirectResponse(f"{_base(property_id, inspection_id)}?error={quote(str(exc))}", status_code=303)
    log_activity(session, property_id, user.id, "inspection", f"Copie de l’état des lieux signé envoyée à {email}",
                 "inspection", inspection.id)
    return RedirectResponse(f"{_base(property_id, inspection_id)}?done=sent", status_code=303)


# ---------------------------------------------------------------- the tenant's side of the link


def _link(session: Session, token: str):
    found = signing.find_link(session, token)
    if found is None:
        raise HTTPException(status_code=404, detail="Ce lien n’est plus valable : demandez-en un nouveau à votre bailleur.")
    link, inspection = found
    return link, inspection, session.get(Property, inspection.property_id)


def _remote_page(request: Request, session: Session, token: str, message: str | None = None,
                 error: str | None = None, status_code: int = 200):
    link, inspection, property_ = _link(session, token)
    rows = signing.signatures(session, inspection.id)
    bundle = get_inspection_bundle(session, inspection.id)
    from app.inventory_enums import INVENTORY_CONDITION_LABELS
    from app.routes.inspections import METER_LABELS

    return templates.TemplateResponse(
        request=request, name="inspection_remote.html", status_code=status_code,
        context={**bundle, "link": link, "property": property_, "token": token, "signatures": rows,
                 "signed": signing.is_signed(rows), "roles": signing.ROLES, "kind_label": KIND_LABELS[inspection.kind],
                 "condition_labels": INVENTORY_CONDITION_LABELS, "meter_labels": METER_LABELS,
                 "window": signing.can_remark(inspection, rows), "remarks": signing.remarks(session, inspection.id),
                 "message": message, "error": error, "b64": _b64},
        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"},
    )


def _notify(background: BackgroundTasks, session: Session, property_: Property, title: str, body: str) -> None:
    members = list(session.exec(select(PropertyMember.user_id).where(PropertyMember.property_id == property_.id)).all())

    def notify(user_ids=members):
        from sqlmodel import Session as DbSession

        from app.db import engine
        from app.services.push import notify_user

        with DbSession(engine) as db:
            for user_id in user_ids:
                try:
                    notify_user(db, settings, user_id, title, body, f"/properties/{property_.id}/inspections")
                except Exception:  # noqa: BLE001 — a push failure must not bother the tenant
                    pass

    background.add_task(notify)


@router.get("/locataire/edl/{token}", response_class=HTMLResponse)
def remote_report(token: str, request: Request, session: Session = Depends(get_session)):
    query = request.query_params
    message = {"signed": "Merci, votre signature est enregistrée. Téléchargez votre copie ci-dessous.",
               "remark": "Merci, votre demande a été ajoutée à l’état des lieux et transmise au bailleur."}.get(query.get("ok", ""))
    return _remote_page(request, session, token, message=message)


@router.get("/locataire/edl/{token}/photos/{photo_id}.jpg")
def remote_photo(token: str, photo_id: int, request: Request, session: Session = Depends(get_session)):
    _link_, inspection, _property_ = _link(session, token)
    linked = session.exec(select(InspectionPhoto.id).where(InspectionPhoto.inspection_id == inspection.id,
                                                           InspectionPhoto.photo_id == photo_id)).first()
    photo = session.get(Photo, photo_id)
    if linked is None or photo is None:
        raise HTTPException(status_code=404)
    kind = "display" if request.query_params.get("large") else "thumb"
    path = photo_derivative_path(settings.data_dir, photo.sha256, kind)
    if not path.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@router.post("/locataire/edl/{token}/signer", response_class=HTMLResponse)
async def remote_sign(token: str, request: Request, background: BackgroundTasks, session: Session = Depends(get_session)):
    link, inspection, property_ = _link(session, token)
    form = await request.form()
    was_signed = signing.is_signed(signing.signatures(session, inspection.id))
    try:
        signing.sign_with_link(session, link, inspection, _image(form), bool(form.get("approved")),
                               request.client.host if request.client else None, str(form.get("name", "")))
    except ValueError as exc:
        return _remote_page(request, session, token, error=str(exc), status_code=400)
    owner = portal_svc.landlord(session, property_.id)
    _archive_if_complete(session, inspection, owner.id if owner else None, was_signed)
    log_activity(session, property_.id, None, "inspection", f"État des lieux signé à distance par {link.name}",
                 "inspection", inspection.id)
    _notify(background, session, property_, f"État des lieux signé — {property_.name}",
            f"{link.name} a signé l’état des lieux à distance.")
    return RedirectResponse(f"/locataire/edl/{token}?ok=signed", status_code=303)


@router.get("/locataire/edl/{token}/etat-des-lieux.pdf")
def remote_pdf(token: str, session: Session = Depends(get_session)):
    _link_, inspection, _property_ = _link(session, token)
    return Response(signing.report_pdf(session, inspection), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{signing.filename(inspection)}"',
                             "Cache-Control": "no-store"})


async def _remark(request: Request, background: BackgroundTasks, session: Session, inspection: Inspection,
                  property_: Property, author: str) -> str | None:
    form = await request.form()
    try:
        signing.add_remark(session, inspection, author, str(form.get("text", "")), bool(form.get("heating")))
    except ValueError as exc:
        return str(exc)
    log_activity(session, property_.id, None, "inspection", f"État des lieux complété par {author}", "inspection", inspection.id)
    _notify(background, session, property_, f"État des lieux complété — {property_.name}",
            f"{author} demande à compléter l’état des lieux.")
    return None


@router.post("/locataire/edl/{token}/remarques", response_class=HTMLResponse)
async def remote_remark(token: str, request: Request, background: BackgroundTasks, session: Session = Depends(get_session)):
    link, inspection, property_ = _link(session, token)
    error = await _remark(request, background, session, inspection, property_, link.name)
    if error:
        return _remote_page(request, session, token, error=error, status_code=400)
    return RedirectResponse(f"/locataire/edl/{token}?ok=remark", status_code=303)


# ---------------------------------------------------------------- in the tenant's portal


def _portal_inspection(session: Session, token: str, inspection_id: int):
    tenant = portal_svc.find(session, token)
    inspection = session.get(Inspection, inspection_id)
    if (tenant is None or inspection is None or inspection.tenant_id != tenant.id
            or inspection.status != InspectionStatus.FINALIZED
            or not signing.is_signed(signing.signatures(session, inspection_id))):
        raise HTTPException(status_code=404, detail="État des lieux introuvable.")
    return tenant, inspection, session.get(Property, inspection.property_id)


@router.get("/locataire/{token}/etats-des-lieux/{inspection_id}.pdf")
def portal_inspection_pdf(token: str, inspection_id: int, session: Session = Depends(get_session)):
    _tenant, inspection, _property_ = _portal_inspection(session, token, inspection_id)
    return Response(signing.report_pdf(session, inspection), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{signing.filename(inspection)}"',
                             "Cache-Control": "no-store"})


@router.post("/locataire/{token}/etats-des-lieux/{inspection_id}/remarques")
async def portal_inspection_remark(token: str, inspection_id: int, request: Request, background: BackgroundTasks,
                                   session: Session = Depends(get_session)):
    from urllib.parse import quote

    tenant, inspection, property_ = _portal_inspection(session, token, inspection_id)
    error = await _remark(request, background, session, inspection, property_, tenant.name)
    if error:
        return RedirectResponse(f"/locataire/{token}?edl_error={quote(error)}#etats-des-lieux", status_code=303)
    return RedirectResponse(f"/locataire/{token}?sent=edl#etats-des-lieux", status_code=303)

