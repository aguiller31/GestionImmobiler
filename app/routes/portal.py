"""Tenant portal pages (public, behind a secret link) and the landlord's link management."""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlmodel import Session, select

from app.config import settings
from app.db import get_session
from app.models import PropertyMember
from app.routes.web import _editable_property, _member_tenant, _render, _require_user, templates
from app.services import portal as portal_svc
from app.services import rent as rent_svc
from app.services import rent_mail
from app.services.activity import log_activity

router = APIRouter()


def _tenant(session: Session, token: str):
    tenant = portal_svc.find(session, token)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Ce lien n’est plus valable : demandez-en un nouveau à votre bailleur.")
    from app.models import Property

    return tenant, session.get(Property, tenant.property_id)


def _portal(request, session, token, message=None, error=None, status_code=200):
    tenant, property_ = _tenant(session, token)
    status = rent_svc.rent_status_for_tenants(session, [tenant]).get(tenant.id, {})
    months = [entry for entry in status.get("months", []) if entry.get("received_cents")][-24:][::-1]
    from app.services.inspection_signing import portal_reports
    return templates.TemplateResponse(
        request=request, name="portal.html", status_code=status_code,
        context={"tenant": tenant, "property": property_, "landlord": portal_svc.landlord(session, property_.id),
                 "status": status, "months": months, "token": token, "message": message, "error": error,
                 "inspection_reports": portal_reports(session, tenant)},
        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"},
    )


@router.get("/locataire/{token}", response_class=HTMLResponse)
def portal_page(token: str, request: Request, session: Session = Depends(get_session)):
    query = request.query_params
    message = {"edl": "Merci, votre demande a été ajoutée à l’état des lieux et transmise au bailleur."}.get(
        query.get("sent", ""), "Merci, votre message a été transmis." if query.get("sent") else None)
    return _portal(request, session, token, message=message, error=query.get("edl_error"))


@router.get("/locataire/{token}/quittances/{month}.pdf")
def portal_receipt(token: str, month: str, session: Session = Depends(get_session)):
    tenant, property_ = _tenant(session, token)
    owner = portal_svc.landlord(session, property_.id)
    try:
        data = rent_mail.receipt_data(session, property_, tenant, month, owner)
    except (LookupError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="Aucun paiement enregistré ce mois-là.") from exc
    kind = "recu" if data["partial"] else "quittance"
    return Response(rent_mail.receipt_pdf(data), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{kind}-{month}.pdf"',
                             "Cache-Control": "no-store"})


@router.post("/locataire/{token}/signalement", response_class=HTMLResponse)
async def portal_report(token: str, request: Request, background: BackgroundTasks, session: Session = Depends(get_session)):
    tenant, property_ = _tenant(session, token)
    form = await request.form()
    try:
        task = portal_svc.report(session, tenant, property_, str(form.get("text", "")))
    except ValueError as exc:
        return _portal(request, session, token, error=str(exc), status_code=400)
    log_activity(session, property_.id, None, "portal", f"Signalement de {tenant.name} via l’espace locataire", "task", task.id)
    members = session.exec(select(PropertyMember.user_id).where(PropertyMember.property_id == property_.id)).all()

    def notify(user_ids=list(members)):
        from app.db import engine
        from app.services.push import notify_user
        from sqlmodel import Session as DbSession

        with DbSession(engine) as db:
            for user_id in user_ids:
                try:
                    notify_user(db, settings, user_id, f"Signalement — {property_.name}", task.title,
                                f"/properties/{property_.id}#sec-tasks")
                except Exception:  # a push failure must not bother the tenant
                    pass

    background.add_task(notify)
    return RedirectResponse(f"/locataire/{token}?sent=1", status_code=303)


# ------------------------------------------------------------ landlord side


@router.post("/properties/{property_id}/tenants/{tenant_id}/portal", response_class=HTMLResponse)
def create_portal_link(property_id: int, tenant_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    token = portal_svc.create_link(session, tenant)
    log_activity(session, property_id, user.id, "portal", f"Lien de l’espace locataire créé pour {tenant.name}")
    link = f"{str(request.base_url).rstrip('/')}/locataire/{token}"
    return _render(request, "portal_link.html", session, property=property_, tenant=tenant, link=link)


@router.post("/properties/{property_id}/tenants/{tenant_id}/portal/revoke")
def revoke_portal_link(property_id: int, tenant_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _editable_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    portal_svc.revoke(session, tenant)
    log_activity(session, property_id, user.id, "portal", f"Lien de l’espace locataire de {tenant.name} désactivé")
    return RedirectResponse(f"/properties/{property_id}#tenant-{tenant_id}", status_code=303)
