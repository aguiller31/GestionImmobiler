from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlmodel import Session, select
from sqlalchemy import func
from starlette.datastructures import UploadFile as StarletteUploadFile
from starlette.templating import Jinja2Templates

from app.config import settings
from app.db import get_session
from app.inventory_enums import (
    INVENTORY_CATEGORY_LABELS,
    INVENTORY_CONDITION_ICONS,
    INVENTORY_CONDITION_LABELS,
    InventoryCategory,
    InventoryCondition,
)
from app.models import (
    Contact,
    ContactProperty,
    Document,
    DocumentCategory,
    DocumentTag,
    Inspection,
    InspectionIssue,
    InspectionIssueResponsibility,
    InspectionIssueSeverity,
    InspectionIssueStatus,
    InspectionItem,
    InspectionKind,
    InspectionMeter,
    InspectionMeterKind,
    InspectionPhoto,
    InspectionStatus,
    InspectionRoom,
    Photo,
    Property,
    Tag,
    Tenant,
    User,
)
from app.services.documents import content_type_for, upload_document
from app.services.folders import ensure_path
from app.services.inspections import (
    add_item,
    add_issue,
    add_meter,
    apply_to_inventory,
    attach_source_document,
    compare,
    create_entry,
    create_exit,
    create_legacy,
    cost_cents_to_euros,
    delete_meter,
    finalize,
    blank_form,
    get_inspection_bundle,
    issue_deposit_summary,
    inventory_photo_counts,
    inventory_photos_for_item,
    link_photo,
    list_inspections,
    reopen,
    update_header,
    update_issue,
    update_item,
    update_room,
    unlink_photo,
)
from app.services.photos import upload_photo
from app.services.properties import get_property_for_member
from app.services.tenancy import list_tenants
from app.services.users import list_users
from app.services.formatting import register_filters


APP_DIR = Path(__file__).parent.parent
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
register_filters(templates.env)
router = APIRouter()

KIND_LABELS = {
    InspectionKind.ENTRY: "État des lieux d’entrée",
    InspectionKind.EXIT: "État des lieux de sortie",
}
STATUS_LABELS = {
    "identical": "Identique",
    "degraded": "Dégradé",
    "missing": "Manquant / incomplet",
    "improved": "Amélioré",
    "added": "Ajouté",
    "unchecked": "À vérifier",
}
SEVERITY_LABELS = {
    "minor": "Mineur",
    "moderate": "Modéré",
    "major": "Majeur",
}
RESPONSIBILITY_LABELS = {
    "tenant": "Locataire",
    "owner": "Propriétaire",
    "wear": "Vétusté",
    "unknown": "À déterminer",
}
ISSUE_STATUS_LABELS = {
    "open": "Ouvert",
    "resolved": "Résolu",
    "deducted": "Retenu",
    "dismissed": "Écarté",
}
METER_LABELS = {
    "electricity": "Électricité",
    "water_cold": "Eau froide",
    "water_hot": "Eau chaude",
    "gas": "Gaz",
    "other": "Autre",
}


def _current_user(request: Request, session: Session) -> User:
    raw_id = request.cookies.get("current_user_id")
    if not raw_id or not raw_id.isdigit():
        raise HTTPException(status_code=303, headers={"Location": "/users"})
    user = session.get(User, int(raw_id))
    if user is None:
        raise HTTPException(status_code=303, headers={"Location": "/users"})
    return user


def _property(request: Request, session: Session, property_id: int) -> Property:
    user = _current_user(request, session)
    try:
        return get_property_for_member(session, property_id, user.id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _inspection(
    session: Session, property_id: int, inspection_id: int
) -> Inspection:
    inspection = session.get(Inspection, inspection_id)
    if inspection is None or inspection.property_id != property_id:
        raise HTTPException(status_code=404, detail="État des lieux introuvable.")
    return inspection


def _service_error(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    raise exc


def _context(request: Request, session: Session, property_: Property) -> dict:
    tenants = list_tenants(session, property_.id)
    documents = list(
        session.exec(
            select(Document)
            .where(
                Document.property_id == property_.id,
                Document.mime == "application/pdf",
                Document.trashed_at.is_(None),
            )
            .order_by(Document.display_name.collate("NOCASE"))
            .limit(200)
        ).all()
    )
    contacts = list(
        session.exec(
            select(Contact)
            .join(ContactProperty, ContactProperty.contact_id == Contact.id)
            .where(ContactProperty.property_id == property_.id)
            .order_by(Contact.display_name.collate("NOCASE"))
        ).all()
    )
    return {
        "request": request,
        "property": property_,
        "tenants": tenants,
        "documents": documents,
        "contacts": contacts,
        "users": list_users(session),
        "current_user": _current_user(request, session),
        "kind_labels": KIND_LABELS,
        "status_labels": STATUS_LABELS,
        "condition_labels": INVENTORY_CONDITION_LABELS,
        "condition_icons": INVENTORY_CONDITION_ICONS,
        "conditions": list(InventoryCondition),
        "categories": list(InventoryCategory),
        "category_labels": INVENTORY_CATEGORY_LABELS,
        "meter_kinds": list(InspectionMeterKind),
        "meter_labels": METER_LABELS,
        "severity_labels": SEVERITY_LABELS,
        "severities": list(InspectionIssueSeverity),
        "responsibility_labels": RESPONSIBILITY_LABELS,
        "responsibilities": list(InspectionIssueResponsibility),
        "issue_status_labels": ISSUE_STATUS_LABELS,
        "issue_statuses": list(InspectionIssueStatus),
        "today": date.today().isoformat(),
    }


def _date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("La date est invalide.") from exc


def _progress_values(session: Session, inspection_id: int) -> dict[str, int]:
    totals = session.exec(
        select(
            func.count(InspectionItem.id),
            func.count(InspectionItem.id).filter(InspectionItem.checked.is_(True)),
        ).where(InspectionItem.inspection_id == inspection_id)
    ).one()
    return {"total": totals[0], "checked": totals[1]}


def _progress_response(
    request: Request,
    session: Session,
    inspection_id: int,
    item_id: int | None = None,
):
    item = session.get(InspectionItem, item_id) if item_id is not None else None
    return templates.TemplateResponse(
        request=request,
        name="partials/inspection_progress.html",
        context={
            "inspection": session.get(Inspection, inspection_id),
            "progress": _progress_values(session, inspection_id),
            "item": item,
            "conditions": list(InventoryCondition),
            "condition_labels": INVENTORY_CONDITION_LABELS,
            "condition_icons": INVENTORY_CONDITION_ICONS,
        },
    )


def _item_links(session: Session, inspection_id: int, item_id: int) -> list[InspectionPhoto]:
    return list(session.exec(
        select(InspectionPhoto)
        .where(InspectionPhoto.inspection_id == inspection_id, InspectionPhoto.item_id == item_id)
        .order_by(InspectionPhoto.id)
    ).all())


def _photos_of(session: Session, links: list[InspectionPhoto]) -> dict:
    ids = {link.photo_id for link in links}
    return {photo.id: photo for photo in session.exec(select(Photo).where(Photo.id.in_(ids))).all()} if ids else {}


def _strip_response(request: Request, session: Session, property_: Property, inspection_id: int, *,
                    item_id: int | None = None, room_id: int | None = None, meter: InspectionMeter | None = None):
    """The photos of one element, room or meter, sent alone in place of the old ones (HTMX)."""
    statement = select(InspectionPhoto).where(InspectionPhoto.inspection_id == inspection_id)
    if meter is not None:
        statement = statement.where(InspectionPhoto.caption == f"Compteur: {meter.label}")
        strip_id = f"meter-photos-{meter.id}"
    elif item_id is not None:
        statement = statement.where(InspectionPhoto.item_id == item_id)
        strip_id = f"item-photos-{item_id}"
    else:
        statement = statement.where(InspectionPhoto.room_id == room_id, InspectionPhoto.item_id.is_(None),
                                    InspectionPhoto.issue_id.is_(None))
        strip_id = f"room-photos-{room_id}"
    links = list(session.exec(statement.order_by(InspectionPhoto.id)).all())
    response = templates.TemplateResponse(request=request, name="partials/inspection_photo_strip.html", context={
        "property": property_, "links": links, "photos": _photos_of(session, links), "strip_id": strip_id,
    })
    response.headers["HX-Retarget"] = f"#{strip_id}"
    response.headers["HX-Reswap"] = "outerHTML"
    return response


def _item_card(request: Request, session: Session, property_: Property, inspection_id: int, item: InspectionItem):
    """One element's card, with the progress bar out of band (after a change in its panel)."""
    links = _item_links(session, inspection_id, item.id)
    context = _context(request, session, property_)
    context.update({
        "inspection": session.get(Inspection, inspection_id), "item": item,
        "photos_by_item": {item.id: links}, "photos": _photos_of(session, links),
        "inventory_photo_counts": inventory_photo_counts(session, inspection_id),
        "progress": _progress_values(session, inspection_id), "oob": True,
    })
    response = templates.TemplateResponse(request=request, name="partials/inspection_item_response.html", context=context)
    response.headers["HX-Retarget"] = f"#item-{item.id}"
    response.headers["HX-Reswap"] = "outerHTML"
    return response


def _money_to_cents(value: str) -> int:
    try:
        amount = Decimal(value.replace(",", "."))
        if not amount.is_finite() or amount < 0:
            raise ValueError
        cents = int((amount * 100).quantize(Decimal("1")))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Le montant doit être positif et valide.") from exc
    if cents > 9_223_372_036_854_775_807:
        raise ValueError("Le montant dépasse la limite autorisée.")
    return cents


@router.get(
    "/properties/{property_id}/inspections", response_class=HTMLResponse
)
def inspections_page(
    property_id: int,
    request: Request,
    tenant_id: int | None = None,
    session: Session = Depends(get_session),
):
    property_ = _property(request, session, property_id)
    if tenant_id is not None:
        tenant = session.get(Tenant, tenant_id)
        if tenant is None or tenant.property_id != property_id:
            raise HTTPException(status_code=404, detail="Locataire introuvable.")
    context = _context(request, session, property_)
    context.update(
        inspections=list_inspections(session, property_id, tenant_id),
        selected_tenant_id=tenant_id,
        selected_tenant=(
            session.get(Tenant, tenant_id) if tenant_id is not None else None
        ),
    )
    return templates.TemplateResponse(
        request=request, name="inspections.html", context=context
    )


@router.post(
    "/properties/{property_id}/inspections/entry",
    response_class=HTMLResponse,
)
async def new_entry(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    property_ = _property(request, session, property_id)
    form = await request.form()
    try:
        tenant_id = int(str(form.get("tenant_id"))) if form.get("tenant_id") else None
        inspection = create_entry(
            session,
            property_.id,
            tenant_id,
            _date(str(form.get("inspection_date", date.today().isoformat()))),
            _current_user(request, session).id,
        )
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return RedirectResponse(
        f"/properties/{property_id}/inspections/{inspection.id}", status_code=303
    )


@router.post(
    "/properties/{property_id}/inspections/{entry_id}/exit",
    response_class=HTMLResponse,
)
def new_exit(
    property_id: int,
    entry_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _property(request, session, property_id)
    entry = _inspection(session, property_id, entry_id)
    try:
        inspection = create_exit(session, entry.id, _current_user(request, session).id)
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return RedirectResponse(
        f"/properties/{property_id}/inspections/{inspection.id}", status_code=303
    )


@router.post(
    "/properties/{property_id}/inspections/legacy",
    response_class=HTMLResponse,
)
async def new_legacy(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    property_ = _property(request, session, property_id)
    form = await request.form()
    try:
        tenant_id = int(str(form.get("tenant_id"))) if form.get("tenant_id") else None
        if not str(form.get("document_id", "")).isdigit():
            raise ValueError("Choisissez le document PDF de l’état des lieux.")
        document_id = int(str(form.get("document_id")))
        inspection = create_legacy(
            session,
            property_.id,
            tenant_id,
            str(form.get("kind", "")),
            _date(str(form.get("inspection_date", date.today().isoformat()))),
            document_id,
            _current_user(request, session).id,
        )
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return RedirectResponse(
        f"/properties/{property_id}/inspections/{inspection.id}/report",
        status_code=303,
    )


@router.get("/properties/{property_id}/inspections/blank-form", response_class=HTMLResponse)
def inspection_blank_form(
    property_id: int,
    request: Request,
    kind: str = "",
    tenant_id: int | None = None,
    surfaces: bool = True,
    extra_lines: int = 2,
    layout: str = "boxes",
    session: Session = Depends(get_session),
):
    """A paper report to print and fill by hand: the inventory's rooms, items and quantities,
    observations and notes, meters, keys and signatures. ``layout`` « boxes »: one box per
    condition; « contradictory »: the landlord's condition from the inventory, a column for the
    tenant (left empty when they agree) and one for the final finding if they disagree."""
    property_ = _property(request, session, property_id)
    tenant = session.get(Tenant, tenant_id) if tenant_id is not None else None
    if tenant is not None and tenant.property_id != property_id:
        tenant = None
    context = _context(request, session, property_)
    from app.services.identity import display_name, landlord_lines  # noqa: PLC0415

    landlord = _current_user(request, session)
    address = [line for line in landlord_lines(landlord, property_)
               if not line.startswith(("Tél.", "SIREN")) and "@" not in line]
    context.update(
        landlord_name=display_name(landlord, property_), landlord_address=", ".join(address),
        rooms=blank_form(session, property_id, surfaces=surfaces),
        kind=kind if kind in ("entry", "exit") else "",
        tenant=tenant,
        surfaces=surfaces,
        extra_lines=max(0, min(extra_lines, 6)),
        layout="contradictory" if layout == "contradictory" else "boxes",
        short_conditions=BLANK_SHORT_CONDITIONS,
    )
    return templates.TemplateResponse(request=request, name="inspection_blank_form.html", context=context)


# Short names of the conditions on the paper form, written by hand in the tenant's and final columns.
BLANK_SHORT_CONDITIONS = {"new": "Neuf", "good": "Bon", "worn": "Usage", "poor": "Mauvais", "broken": "HS",
                          "missing": "Absent"}


@router.get(
    "/properties/{property_id}/inspections/{inspection_id}",
    response_class=HTMLResponse,
)
def inspection_fill(
    property_id: int,
    inspection_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    property_ = _property(request, session, property_id)
    inspection = _inspection(session, property_id, inspection_id)
    context = _context(request, session, property_)
    context.update(get_inspection_bundle(session, inspection.id))
    context["inventory_photo_counts"] = inventory_photo_counts(session, inspection.id)
    context["deposit_summary"] = issue_deposit_summary(session, inspection.id)
    context["cost_cents_to_euros"] = cost_cents_to_euros
    return templates.TemplateResponse(
        request=request, name="inspection_fill.html", context=context
    )


@router.get(
    "/properties/{property_id}/inspections/{inspection_id}/rooms/{room_id}/items",
    response_class=HTMLResponse,
)
def inspection_room_items(property_id: int, inspection_id: int, room_id: int, request: Request,
                          session: Session = Depends(get_session)):
    """The elements of one room, loaded when the room comes into view on the fill page."""
    property_ = _property(request, session, property_id)
    _inspection(session, property_id, inspection_id)
    room = session.get(InspectionRoom, room_id)
    if room is None or room.inspection_id != inspection_id:
        raise HTTPException(status_code=404, detail="Pièce introuvable.")
    context = _context(request, session, property_)
    context.update(get_inspection_bundle(session, inspection_id))
    context["inventory_photo_counts"] = inventory_photo_counts(session, inspection_id)
    context["room"] = room
    return templates.TemplateResponse(request=request, name="partials/inspection_room_items.html", context=context)


@router.post(
    "/properties/{property_id}/inspections/{inspection_id}/header",
    response_class=Response,
)
async def save_header(
    property_id: int,
    inspection_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _property(request, session, property_id)
    _inspection(session, property_id, inspection_id)
    form = await request.form()
    try:
        values = {}
        if "inspection_date" in form:
            values["inspection_date"] = _date(str(form.get("inspection_date")))
        for field in ("present_people", "keys_notes", "general_notes"):
            if field in form:
                values[field] = str(form.get(field, ""))
        contact_ids = form.getlist("present_contact_id")
        if contact_ids:
            ids = [int(value) for value in contact_ids if str(value).isdigit()]
            contacts = list(
                session.exec(
                    select(Contact)
                    .join(ContactProperty, ContactProperty.contact_id == Contact.id)
                    .where(ContactProperty.property_id == property_id, Contact.id.in_(ids))
                ).all()
            )
            people = [str(form.get("present_people", "")).strip()]
            people.extend(contact.display_name for contact in contacts)
            values["present_people"] = "\n".join(
                dict.fromkeys(person for person in people if person)
            )
        if "keys_count" in form:
            raw_count = str(form.get("keys_count", "")).strip()
            values["keys_count"] = int(raw_count) if raw_count else None
        if "is_furnished" in form:
            values["is_furnished"] = any(
                value == "on" for value in form.getlist("is_furnished")
            )
        update_header(session, inspection_id, **values)
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return Response(status_code=204)


@router.post(
    "/properties/{property_id}/inspections/{inspection_id}/items/{item_id}",
    response_class=Response,
)
async def save_item(
    property_id: int,
    inspection_id: int,
    item_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _property(request, session, property_id)
    _inspection(session, property_id, inspection_id)
    form = await request.form()
    try:
        values = {}
        if "condition" in form:
            raw = str(form.get("condition", ""))
            values["condition"] = raw or None
        if "quantity" in form:
            raw_quantity = str(form.get("quantity", "")).strip()
            if not raw_quantity.isdigit():
                raise ValueError("Quantité : saisissez un nombre entier (0 ou plus).")
            quantity = int(raw_quantity)
            if form.get("delta") is not None:
                current = session.get(InspectionItem, item_id)
                if current is None or current.inspection_id != inspection_id:
                    raise LookupError("Élément introuvable.")
                quantity = max(0, current.quantity + int(str(form.get("delta"))))
            values["quantity"] = quantity
        if "comment" in form:
            values["comment"] = str(form.get("comment", ""))
        if "checked" in form:
            values["checked"] = any(
                value in {"on", "true", "1"} for value in form.getlist("checked")
            )
        item = update_item(session, inspection_id, item_id, **values)
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    if form.get("panel") and request.headers.get("HX-Request"):
        return _item_card(request, session, _property(request, session, property_id), inspection_id, item)
    return _progress_response(request, session, inspection_id)


@router.post(
    "/properties/{property_id}/inspections/{inspection_id}/rooms/{room_id}",
    response_class=Response,
)
async def save_room(
    property_id: int,
    inspection_id: int,
    room_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _property(request, session, property_id)
    _inspection(session, property_id, inspection_id)
    form = await request.form()
    values = {}
    if "general_condition" in form:
        values["general_condition"] = str(form.get("general_condition")) or None
    if "notes" in form:
        values["notes"] = str(form.get("notes", ""))
    try:
        update_room(session, inspection_id, room_id, **values)
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return Response(status_code=204)


@router.post(
    "/properties/{property_id}/inspections/{inspection_id}/rooms/{room_id}/items"
)
async def create_inspection_item(
    property_id: int,
    inspection_id: int,
    room_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _property(request, session, property_id)
    _inspection(session, property_id, inspection_id)
    form = await request.form()
    try:
        item = add_item(
            session,
            inspection_id,
            room_id,
            str(form.get("label", "")),
            str(form.get("category", InventoryCategory.OTHER.value)),
            int(str(form.get("quantity", "1"))),
        )
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    if request.headers.get("HX-Request"):
        response = _item_card(request, session, _property(request, session, property_id), inspection_id, item)
        del response.headers["HX-Retarget"], response.headers["HX-Reswap"]  # appended to the room's list
        return response
    return RedirectResponse(
        f"/properties/{property_id}/inspections/{inspection_id}#item-{item.id}",
        status_code=303,
    )


@router.post(
    "/properties/{property_id}/inspections/{inspection_id}/meters"
)
async def create_inspection_meter(
    property_id: int,
    inspection_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _property(request, session, property_id)
    _inspection(session, property_id, inspection_id)
    form = await request.form()
    try:
        meter = add_meter(
            session,
            inspection_id,
            str(form.get("kind", "")),
            str(form.get("label", "")),
            str(form.get("reading", "")),
            str(form.get("unit", "")),
        )
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    if request.headers.get("HX-Request"):
        property_ = session.get(Property, property_id)
        return templates.TemplateResponse(
            request=request,
            name="partials/inspection_meter_row.html",
            context={
                "property": property_,
                "inspection": session.get(Inspection, inspection_id),
                "meter": meter,
                "meter_labels": METER_LABELS,
                "photos": {},
                "photos_by_meter": {},
            },
        )
    return RedirectResponse(
        f"/properties/{property_id}/inspections/{inspection_id}#meters",
        status_code=303,
    )


@router.post(
    "/properties/{property_id}/inspections/{inspection_id}/meters/{meter_id}/delete"
)
def remove_inspection_meter(
    property_id: int,
    inspection_id: int,
    meter_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _property(request, session, property_id)
    _inspection(session, property_id, inspection_id)
    try:
        delete_meter(session, inspection_id, meter_id)
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    if request.headers.get("HX-Request"):
        return Response(content="", status_code=200)
    return RedirectResponse(
        f"/properties/{property_id}/inspections/{inspection_id}#meters",
        status_code=303,
    )


@router.post(
    "/properties/{property_id}/inspections/{inspection_id}/issues"
)
async def create_inspection_issue(
    property_id: int,
    inspection_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    property_ = _property(request, session, property_id)
    _inspection(session, property_id, inspection_id)
    form = await request.form()
    try:
        room_id = int(str(form.get("room_id"))) if form.get("room_id") else None
        item_id = int(str(form.get("item_id"))) if form.get("item_id") else None
        issue = add_issue(
            session,
            inspection_id,
            str(form.get("description", "")),
            room_id=room_id,
            item_id=item_id,
        )
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    if request.headers.get("HX-Request"):
        if form.get("item_id"):
            return templates.TemplateResponse(
                request=request,
                name="partials/inspection_issue_feedback.html",
                context={
                    "property": property_,
                    "inspection": session.get(Inspection, inspection_id),
                    "issue": issue,
                },
            )
        return templates.TemplateResponse(
            request=request,
            name="partials/inspection_issue_row.html",
            context={
                "property": property_,
                "inspection": session.get(Inspection, inspection_id),
                "issue": issue,
                "severity_labels": SEVERITY_LABELS,
                "responsibility_labels": RESPONSIBILITY_LABELS,
                "issue_status_labels": ISSUE_STATUS_LABELS,
                "cost_cents_to_euros": cost_cents_to_euros,
            },
        )
    return RedirectResponse(
        f"/properties/{property_id}/inspections/{inspection_id}/issues#issue-{issue.id}",
        status_code=303,
    )


@router.post(
    "/properties/{property_id}/inspections/{inspection_id}/issues/{issue_id}"
)
async def save_inspection_issue(
    property_id: int,
    inspection_id: int,
    issue_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _property(request, session, property_id)
    _inspection(session, property_id, inspection_id)
    form = await request.form()
    values = {}
    try:
        for field in ("severity", "responsibility", "status", "note"):
            if field in form:
                values[field] = str(form.get(field, ""))
        if "estimated_cost" in form:
            raw = str(form.get("estimated_cost", "")).strip()
            values["estimated_cost_cents"] = _money_to_cents(raw) if raw else None
        update_issue(session, inspection_id, issue_id, **values)
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    if request.headers.get("HX-Request"):
        return Response(status_code=204)
    return RedirectResponse(
        f"/properties/{property_id}/inspections/{inspection_id}/issues#issue-{issue_id}",
        status_code=303,
    )


@router.get(
    "/properties/{property_id}/inspections/{inspection_id}/issues",
    response_class=HTMLResponse,
)
def inspection_issues(
    property_id: int,
    inspection_id: int,
    request: Request,
    item_id: int | None = None,
    session: Session = Depends(get_session),
):
    property_ = _property(request, session, property_id)
    inspection = _inspection(session, property_id, inspection_id)
    context = _context(request, session, property_)
    bundle = get_inspection_bundle(session, inspection.id)
    context.update(bundle)
    if item_id is not None and not any(item.id == item_id for item in bundle["items"]):
        raise HTTPException(status_code=404, detail="Élément introuvable.")
    context["selected_item_id"] = item_id
    context["deposit_summary"] = issue_deposit_summary(session, inspection.id)
    context["cost_cents_to_euros"] = cost_cents_to_euros
    return templates.TemplateResponse(
        request=request, name="inspection_issues.html", context=context
    )


@router.post(
    "/properties/{property_id}/inspections/{inspection_id}/finalize"
)
async def finalize_inspection(
    property_id: int,
    inspection_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _property(request, session, property_id)
    _inspection(session, property_id, inspection_id)
    form = await request.form()
    try:
        finalize(
            session, inspection_id, ignore_unchecked=form.get("ignore_unchecked") == "on"
        )
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    target = f"/properties/{property_id}/inspections/{inspection_id}"
    if request.headers.get("HX-Request"):
        # Background (HTMX) submission: let the browser load the finalized report.
        return Response(status_code=204, headers={"HX-Redirect": target})
    return RedirectResponse(target, status_code=303)


@router.post(
    "/properties/{property_id}/inspections/{inspection_id}/reopen"
)
async def reopen_inspection(
    property_id: int,
    inspection_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _property(request, session, property_id)
    _inspection(session, property_id, inspection_id)
    form = await request.form()
    try:
        reopen(session, inspection_id, confirmed=form.get("confirmed") == "yes")
        # The report will change: its signatures no longer stand (services/inspection_signing.py).
        from app.services.inspection_signing import clear as clear_signatures

        clear_signatures(session, inspection_id)
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return RedirectResponse(
        f"/properties/{property_id}/inspections/{inspection_id}", status_code=303
    )


@router.get(
    "/properties/{property_id}/inspections/{inspection_id}/items/{item_id}/panel",
    response_class=HTMLResponse,
)
def inspection_item_panel(property_id: int, inspection_id: int, item_id: int, request: Request,
                          session: Session = Depends(get_session)):
    """Details of one element: quantity, comment, its photos, the inventory's photos, a problem."""
    property_ = _property(request, session, property_id)
    inspection = _inspection(session, property_id, inspection_id)
    item = session.get(InspectionItem, item_id)
    if item is None or item.inspection_id != inspection_id:
        raise HTTPException(status_code=404, detail="Élément introuvable.")
    links = _item_links(session, inspection_id, item_id)
    context = _context(request, session, property_)
    context.update({
        "inspection": inspection, "item": item, "room": session.get(InspectionRoom, item.room_id),
        "links": links, "linked_ids": {link.photo_id for link in links},
        "inventory_photos": inventory_photos_for_item(session, item),
    })
    return templates.TemplateResponse(request=request, name="partials/inspection_item_panel.html", context=context)


@router.post("/properties/{property_id}/inspections/{inspection_id}/items/{item_id}/photos/link")
async def link_inventory_photo(property_id: int, inspection_id: int, item_id: int, request: Request,
                               session: Session = Depends(get_session)):
    """Reuse a photo of the property (one of the inventory) for an element, without a new shot."""
    property_ = _property(request, session, property_id)
    _inspection(session, property_id, inspection_id)
    raw = str((await request.form()).get("photo_id", ""))
    if not raw.isdigit():
        raise HTTPException(status_code=400, detail="Choisissez une photo.")
    item = session.get(InspectionItem, item_id)
    if item is None or item.inspection_id != inspection_id:
        raise HTTPException(status_code=404, detail="Élément introuvable.")
    try:
        link_photo(session, inspection_id, int(raw), room_id=item.room_id, item_id=item.id)
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    if request.headers.get("HX-Request"):
        return _strip_response(request, session, property_, inspection_id, item_id=item.id)
    return RedirectResponse(f"/properties/{property_id}/inspections/{inspection_id}#item-{item.id}", status_code=303)


@router.post("/properties/{property_id}/inspections/{inspection_id}/photos/{link_id}/delete")
def unlink_inspection_photo(property_id: int, inspection_id: int, link_id: int, request: Request,
                            session: Session = Depends(get_session)):
    """Remove a photo from the report; the photo stays in the property's gallery."""
    property_ = _property(request, session, property_id)
    _inspection(session, property_id, inspection_id)
    link = session.get(InspectionPhoto, link_id)
    if link is None or link.inspection_id != inspection_id:
        raise HTTPException(status_code=404, detail="Photo introuvable.")
    item_id, room_id = link.item_id, link.room_id
    try:
        unlink_photo(session, inspection_id, link_id)
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    if request.headers.get("HX-Request") and item_id is not None:
        return _strip_response(request, session, property_, inspection_id, item_id=item_id)
    if request.headers.get("HX-Request"):
        return _strip_response(request, session, property_, inspection_id, room_id=room_id)
    return RedirectResponse(f"/properties/{property_id}/inspections/{inspection_id}", status_code=303)


@router.get(
    "/properties/{property_id}/inspections/{inspection_id}/compare",
    response_class=HTMLResponse,
)
def inspection_comparison(
    property_id: int,
    inspection_id: int,
    request: Request,
    only_differences: bool = False,
    session: Session = Depends(get_session),
):
    property_ = _property(request, session, property_id)
    inspection = _inspection(session, property_id, inspection_id)
    try:
        rows = compare(session, inspection_id)
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    if only_differences:
        rows = [row for row in rows if row["status"] != "identical"]
    entry_bundle = get_inspection_bundle(session, inspection.linked_entry_id)
    exit_bundle = get_inspection_bundle(session, inspection_id)
    context = _context(request, session, property_)
    entry_rooms_by_norm = {
        room.name_norm: room for room in entry_bundle["rooms"]
    }
    exit_rooms_by_norm = {room.name_norm: room for room in exit_bundle["rooms"]}
    comparison_rooms = []
    for room_norm in dict.fromkeys(
        [room.name_norm for room in entry_bundle["rooms"]]
        + [room.name_norm for room in exit_bundle["rooms"]]
    ):
        entry_room = entry_rooms_by_norm.get(room_norm)
        exit_room = exit_rooms_by_norm.get(room_norm)
        comparison_rooms.append(
            {
                "label": exit_room.name if exit_room else entry_room.name,
                "entry": entry_room,
                "exit": exit_room,
            }
        )
    context.update(
        inspection=inspection,
        entry=entry_bundle["inspection"],
        rows=rows,
        comparison_rooms=comparison_rooms,
        only_differences=only_differences,
        entry_photos=entry_bundle["photos_by_item"],
        exit_photos=exit_bundle["photos_by_item"],
        entry_photo_records=entry_bundle["photos"],
        exit_photo_records=exit_bundle["photos"],
        issues_by_item={
            item_id: [issue for issue in exit_bundle["issues"] if issue.item_id == item_id]
            for item_id in {issue.item_id for issue in exit_bundle["issues"] if issue.item_id}
        },
        status_labels=STATUS_LABELS,
    )
    return templates.TemplateResponse(
        request=request, name="inspection_comparison.html", context=context
    )


@router.get(
    "/properties/{property_id}/inspections/{inspection_id}/report",
    response_class=HTMLResponse,
)
def inspection_report(
    property_id: int,
    inspection_id: int,
    request: Request,
    include_photos: bool = False,
    session: Session = Depends(get_session),
):
    property_ = _property(request, session, property_id)
    inspection = _inspection(session, property_id, inspection_id)
    context = _context(request, session, property_)
    context.update(get_inspection_bundle(session, inspection_id))
    context["include_photos"] = include_photos
    context["deposit_summary"] = issue_deposit_summary(session, inspection_id)
    context["cost_cents_to_euros"] = cost_cents_to_euros
    return templates.TemplateResponse(
        request=request, name="inspection_report.html", context=context
    )


@router.post(
    "/properties/{property_id}/inspections/{inspection_id}/photos"
)
async def add_inspection_photo(
    property_id: int,
    inspection_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    property_ = _property(request, session, property_id)
    inspection = _inspection(session, property_id, inspection_id)
    form = await request.form()
    uploaded = form.get("photo")
    if not isinstance(uploaded, StarletteUploadFile) or not uploaded.filename:
        raise HTTPException(status_code=400, detail="Sélectionnez une photo.")
    if inspection.status != InspectionStatus.DRAFT:
        raise HTTPException(status_code=400, detail="Cet état des lieux est verrouillé.")
    try:
        room_id = int(str(form.get("room_id"))) if form.get("room_id") else None
        item_id = int(str(form.get("item_id"))) if form.get("item_id") else None
        issue_id = int(str(form.get("issue_id"))) if form.get("issue_id") else None
        meter_id = int(str(form.get("meter_id"))) if form.get("meter_id") else None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Lien photo invalide.") from exc
    room_name = "État des lieux d’entrée" if inspection.kind == InspectionKind.ENTRY else "État des lieux de sortie"
    caption = str(form.get("caption", "")).strip()
    if meter_id is not None:
        meter = session.get(InspectionMeter, meter_id)
        if meter is None or meter.inspection_id != inspection_id:
            raise HTTPException(status_code=400, detail="Relevé de compteur introuvable.")
        caption = f"Compteur: {meter.label}"
        if room_id is None:
            room_name = "Compteurs"
    if room_id is not None:
        room = session.get(InspectionRoom, room_id)
        if room is None or room.inspection_id != inspection_id:
            raise HTTPException(status_code=400, detail="Pièce introuvable.")
        room_name = room.name
    for model, record_id, message in (
        (InspectionItem, item_id, "Élément introuvable."),
        (InspectionIssue, issue_id, "Problème introuvable."),
    ):
        if record_id is not None:
            record = session.get(model, record_id)
            if record is None or record.inspection_id != inspection_id:
                raise HTTPException(status_code=400, detail=message)
            if room_id is None and model is InspectionItem:
                room_id = record.room_id
            elif room_id is None and record.room_id is not None:
                room_id = record.room_id
            elif room_id is None and isinstance(record, InspectionIssue) and record.item_id:
                linked_item = session.get(InspectionItem, record.item_id)
                if linked_item is not None:
                    room_id = linked_item.room_id
    if room_id is not None:
        room = session.get(InspectionRoom, room_id)
        if room is None or room.inspection_id != inspection_id:
            raise HTTPException(status_code=400, detail="Pièce introuvable.")
        room_name = room.name
    try:
        photo, _message = upload_photo(
            session,
            property_.id,
            _current_user(request, session).id,
            uploaded.filename,
            uploaded.file,
            settings.data_dir,
            settings.max_upload_size_bytes,
            room=room_name[:50],
            caption=caption,
            library_root=settings.library_path,
        )
        if photo is None:
            raise ValueError("La photo n’a pas pu être créée.")
        link = link_photo(
            session,
            inspection_id,
            photo.id,
            room_id=room_id,
            item_id=item_id,
            issue_id=issue_id,
            caption=caption,
        )
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    if request.headers.get("HX-Request"):
        return _strip_response(request, session, property_, inspection_id, item_id=item_id,
                               room_id=room_id, meter=meter if meter_id is not None else None)
    return RedirectResponse(
        f"/properties/{property_id}/inspections/{inspection_id}", status_code=303
    )


@router.post(
    "/properties/{property_id}/inspections/{inspection_id}/signed-scan"
)
async def upload_signed_scan(
    property_id: int,
    inspection_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    property_ = _property(request, session, property_id)
    inspection = _inspection(session, property_id, inspection_id)
    form = await request.form()
    uploaded = form.get("document")
    selected_document_id = str(form.get("document_id", "")).strip()
    if not isinstance(uploaded, StarletteUploadFile) or not uploaded.filename:
        if not selected_document_id:
            raise HTTPException(status_code=400, detail="Sélectionnez le scan signé ou un document existant.")
    elif selected_document_id:
        raise HTTPException(
            status_code=400,
            detail="Choisissez un nouveau scan ou un document existant, pas les deux.",
        )
    if uploaded is not None and uploaded.filename:
        try:
            if content_type_for(uploaded.filename) != "application/pdf":
                raise ValueError("Le scan signé doit être un PDF.")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    category_tag = (
        "État des lieux d’entrée"
        if inspection.kind == InspectionKind.ENTRY
        else "État des lieux de sortie"
    )
    try:
        folder = ensure_path(
            session,
            property_.id,
            "Locataires et baux",
            default_category=DocumentCategory.LEASE_TENANTS,
        )
        if selected_document_id:
            try:
                document_id = int(selected_document_id)
            except ValueError as exc:
                raise ValueError("Document existant invalide.") from exc
            document = session.get(Document, document_id)
            if document is None or document.property_id != property_.id:
                raise ValueError("Document introuvable pour ce bien.")
            if document.mime != "application/pdf":
                raise ValueError("Le document associé doit être un PDF.")
            document.folder_id = folder.id
        else:
            if uploaded is None or not uploaded.filename:
                raise ValueError("Le scan signé doit être un PDF.")
            document, _message = upload_document(
                session,
                property_.id,
                _current_user(request, session).id,
                uploaded.filename,
                uploaded.file,
                settings.data_dir,
                settings.max_upload_size_bytes,
                folder_id=folder.id,
                library_root=settings.library_path,
            )
            if document is None:
                raise ValueError(
                    "Ce fichier existe déjà dans les documents. Choisissez-le dans la liste des documents existants."
                )
        document.category = DocumentCategory.LEASE_TENANTS
        tag = session.exec(select(Tag).where(Tag.name == category_tag)).first()
        if tag is None:
            tag = Tag(name=category_tag)
            session.add(tag)
            session.flush()
        existing_tag = session.get(DocumentTag, (document.id, tag.id))
        if existing_tag is None:
            session.add(DocumentTag(document_id=document.id, tag_id=tag.id))
        attach_source_document(session, inspection_id, document.id)
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return RedirectResponse(
        f"/properties/{property_id}/inspections/{inspection_id}/report",
        status_code=303,
    )


@router.post(
    "/properties/{property_id}/inspections/{inspection_id}/apply-inventory"
)
async def apply_inspection_to_inventory(
    property_id: int,
    inspection_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _property(request, session, property_id)
    _inspection(session, property_id, inspection_id)
    form = await request.form()
    preview = form.get("apply") != "yes"
    changes = apply_to_inventory(session, inspection_id, preview=preview)
    if preview:
        property_ = session.get(Property, property_id)
        context = _context(request, session, property_)
        context.update(inspection=session.get(Inspection, inspection_id), changes=changes)
        return templates.TemplateResponse(
            request=request,
            name="partials/inspection_inventory_diff.html",
            context=context,
        )
    return RedirectResponse(
        f"/properties/{property_id}/inventory", status_code=303
    )
