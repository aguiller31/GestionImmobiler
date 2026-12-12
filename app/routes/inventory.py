import json
from datetime import date
from decimal import Decimal
from enum import Enum
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlmodel import Session, select
from starlette.concurrency import run_in_threadpool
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
from app.models import INVOICE_CATEGORIES, Document, DocumentCategory, InventoryItem, InventoryRoom, User
from app.services.inventory import (
    apply_room_template,
    attach_photo,
    bulk_set_condition,
    create_item,
    create_room,
    delete_item,
    delete_room,
    detach_photo,
    duplicate_item,
    export_inventory_csv,
    get_inventory,
    link_purchase_document,
    load_templates,
    move_item,
    photo_choices,
    photo_link,
    rename_room,
    reorder_room,
    reorder_item,
    set_item_photos,
    set_photo_edits,
    report_photos,
    unlink_purchase_document,
    update_item,
)
from app.routes.imports import apply_inventory, inventory_summary, record_batch
from app.services import inventory_import
from app.services.photos import upload_photo
from app.services.properties import get_property_for_member
from app.services.users import list_users
from app.services.text import normalize
from app.services.formatting import register_filters


APP_DIR = Path(__file__).parent.parent
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
register_filters(templates.env)
router = APIRouter()


def _current_user(request: Request, session: Session) -> User:
    raw_id = request.cookies.get("current_user_id")
    if not raw_id or not raw_id.isdigit():
        raise HTTPException(status_code=303, headers={"Location": "/users"})
    user = session.get(User, int(raw_id))
    if user is None:
        raise HTTPException(status_code=303, headers={"Location": "/users"})
    return user


def _property(request: Request, session: Session, property_id: int):
    user = _current_user(request, session)
    try:
        property_ = get_property_for_member(session, property_id, user.id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return user, property_


def _inventory_context(
    request: Request,
    session: Session,
    property_,
    *,
    condition: str = "",
    category: str = "",
    query: str = "",
    documents_query: str = "",
    include_photos: bool = False,
):
    inventory = get_inventory(session, property_.id)
    try:
        selected_condition = InventoryCondition(condition) if condition else None
        selected_category = InventoryCategory(category) if category else None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Filtre d’inventaire invalide.") from exc
    if len(query) > 100 or len(documents_query) > 100:
        raise HTTPException(status_code=400, detail="La recherche est trop longue.")
    normalized_query = normalize(query)
    items_by_room = {}
    for room in inventory["rooms"]:
        items = inventory["items_by_room"].get(room.id, [])
        items_by_room[room.id] = [
            item
            for item in items
            if (selected_condition is None or item.condition == selected_condition)
            and (selected_category is None or item.category == selected_category)
            and (
                not normalized_query
                or normalized_query
                in normalize(" ".join((item.label, item.brand_model or "", item.notes or "")))
            )
        ]
    linked_document_ids = {
        item.purchase_document_id
        for item in inventory["items"]
        if item.purchase_document_id is not None
    }
    documents_statement = (
        select(Document)
        .where(
            Document.property_id == property_.id,
            Document.trashed_at.is_(None),
        )
        .order_by(
            Document.category.not_in(INVOICE_CATEGORIES),
            Document.doc_date.desc().nullslast(),
            Document.id.desc(),
        )
    )
    documents = list(session.exec(documents_statement).all())
    if documents_query.strip():
        normalized_document_query = normalize(documents_query)
        documents = [
            document
            for document in documents
            if document.id in linked_document_ids
            or normalized_document_query in normalize(document.display_name)
        ]
    return {
        "request": request,
        "property": property_,
        "users": list_users(session),
        "current_user": _current_user(request, session),
        "rooms": inventory["rooms"],
        "items_by_room": items_by_room,
        "photo_counts": inventory["photo_counts"],
        "photos_by_item": inventory["photos_by_item"],
        "photo_views": inventory["photo_views"],
        "report_photos": report_photos(inventory["rooms"], items_by_room, inventory["photos_by_item"],
                                       inventory["photo_views"]) if include_photos else {},
        "totals": inventory["totals"],
        "conditions": list(InventoryCondition),
        "condition_labels": INVENTORY_CONDITION_LABELS,
        "condition_icons": INVENTORY_CONDITION_ICONS,
        "categories": list(InventoryCategory),
        "category_labels": INVENTORY_CATEGORY_LABELS,
        "templates": load_templates(),
        "documents": documents,
        "document_map": {document.id: document for document in documents},
        "selected_condition": condition,
        "selected_category": category,
        "query": query,
        "documents_query": documents_query,
        "include_photos": include_photos,
    }


def _render_inventory(
    request: Request,
    session: Session,
    property_,
    *,
    partial: bool = False,
    condition: str = "",
    category: str = "",
    query: str = "",
    documents_query: str = "",
    include_photos: bool = False,
):
    return templates.TemplateResponse(
        request=request,
        name="partials/inventory_content.html" if partial else "inventory.html",
        context=_inventory_context(
            request,
            session,
            property_,
            condition=condition,
            category=category,
            query=query,
            documents_query=documents_query,
            include_photos=include_photos,
        ),
    )


INVENTORY_FILTERS = ("condition", "category", "query", "documents_query")


def _filters_from(url: str, property_id: int) -> dict[str, str]:
    """Filters of the inventory page the action was made from, so they survive the refresh."""
    parsed = urlsplit(url or "")
    if parsed.path.rstrip("/") != f"/properties/{property_id}/inventory":
        return {}
    values = parse_qs(parsed.query)
    return {name: values[name][0][:100] for name in INVENTORY_FILTERS if values.get(name) and values[name][0]}


def _after_change(request: Request, session: Session, property_, message: str = ""):
    """Answer an inventory action without leaving the page.

    HTMX requests get the inventory block only (same filters as on screen) and a
    toast message; ui.js keeps the scroll position, the open panels and the
    focus. Without JavaScript, a redirect back to the page with its filters.
    """
    if request.headers.get("HX-Request"):
        filters = _filters_from(request.headers.get("HX-Current-URL", ""), property_.id)
        response = _render_inventory(request, session, property_, partial=True, **filters)
        if message:
            response.headers["HX-Trigger"] = json.dumps({"app-toast": message})  # ASCII-escaped
        return response
    filters = _filters_from(request.headers.get("referer", ""), property_.id)
    suffix = f"?{urlencode(filters)}" if filters else ""
    return RedirectResponse(f"/properties/{property_.id}/inventory{suffix}", status_code=303)


def _after_item_change(request: Request, session: Session, property_, item_id: int, message: str = ""):
    """Answer a change of one item (its fields, its photos) by redrawing that item's row only.

    Redrawing the whole inventory (every row, every thumbnail) after each change made the page
    stall on a long inventory, above all on a phone. The row is sent alone and swapped in place
    (HX-Retarget), with the totals out of band; without HTMX, or when the row is hidden by the
    filters, the whole block is.
    """
    if not request.headers.get("HX-Request"):
        return _after_change(request, session, property_, message)
    filters = _filters_from(request.headers.get("HX-Current-URL", ""), property_.id)
    context = _inventory_context(request, session, property_, **filters)
    item = next((row for rows in context["items_by_room"].values() for row in rows if row.id == item_id), None)
    if item is None:
        return _after_change(request, session, property_, message)
    response = templates.TemplateResponse(request=request, name="partials/inventory_row_response.html",
                                          context={**context, "item": item})
    response.headers["HX-Retarget"] = f"#inventory-row-{item_id}"
    response.headers["HX-Reswap"] = "outerHTML"
    if message:
        response.headers["HX-Trigger"] = json.dumps({"app-toast": message})  # ASCII-escaped
    return response


def _service_error(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    raise exc


@router.get("/properties/{property_id}/inventory", response_class=HTMLResponse)
def inventory_page(
    property_id: int,
    request: Request,
    condition: str = "",
    category: str = "",
    query: str = "",
    documents_query: str = "",
    include_photos: bool = False,
    imported: bool = False,
    session: Session = Depends(get_session),
):
    _user, property_ = _property(request, session, property_id)
    request.state.inventory_imported = imported
    return _render_inventory(
        request,
        session,
        property_,
        condition=condition,
        category=category,
        query=query,
        documents_query=documents_query,
        include_photos=include_photos,
    )


@router.get("/properties/{property_id}/inventory/export.csv")
def inventory_csv(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    _user, property_ = _property(request, session, property_id)
    content = export_inventory_csv(session, property_.id)
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": (
                f"attachment; filename*=UTF-8''{quote(f'inventaire-{property_id}.csv')}"
            )
        },
    )


IMPORT_FIELD_LABELS = {
    "category": "Catégorie", "quantity": "Quantité", "condition": "État", "brand_model": "Marque / modèle",
    "purchase_date": "Date d’achat", "purchase_price_cents": "Prix d’achat", "purchase_document_id": "Justificatif",
    "notes": "Notes", "is_active": "Présent",
}


def _display_value(name: str, value, document_names: dict[int, str]) -> str:
    if value is None or value == "":
        return "—"
    if name == "category":
        return INVENTORY_CATEGORY_LABELS[InventoryCategory(value)]
    if name == "condition":
        return INVENTORY_CONDITION_LABELS[InventoryCondition(value)]
    if name == "purchase_price_cents":
        return f"{value / 100:,.2f} €".replace(",", "\u202f").replace(".", ",")
    if name == "purchase_date":
        return value.strftime("%d/%m/%Y")
    if name == "purchase_document_id":
        return document_names.get(value, "document lié")
    if name == "is_active":
        return "oui" if value else "non (retiré)"
    return str(value)


def _content_json(rooms: list[dict]) -> str:
    def default(value):
        if isinstance(value, Enum):
            return value.value
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, Decimal):
            return str(value)
        raise TypeError(type(value))

    return json.dumps(rooms, default=default, ensure_ascii=False)


@router.post("/properties/{property_id}/inventory/import/preview", response_class=HTMLResponse)
async def inventory_import_preview(property_id: int, request: Request, session: Session = Depends(get_session)):
    """Read a JSON or CSV inventory and show what would change (nothing is saved)."""
    _user, property_ = _property(request, session, property_id)
    form = await request.form()
    mode = str(form.get("mode", "complete"))
    if mode not in inventory_import.MODES:
        raise HTTPException(status_code=400, detail="Mode d’import inconnu.")
    limit = settings.max_json_import_size_bytes
    upload = form.get("file")
    content = str(form.get("content", ""))
    file_name = str(form.get("file_name", ""))[:200]
    rooms: list[dict] = []
    errors: list[str] = []
    if isinstance(upload, StarletteUploadFile) and upload.filename:
        file_name = upload.filename[:200]
        raw = await upload.read(limit + 1)
        await upload.close()
        suffix = Path(upload.filename).suffix.casefold()
        if len(raw) > limit:
            errors.append(f"Le fichier dépasse {limit // (1024 * 1024)} Mo.")
        elif suffix == ".json":
            rooms, errors = inventory_import.parse_json(raw)
        elif suffix == ".csv":
            rooms, errors = inventory_import.parse_csv(raw)
        else:
            errors.append("Le fichier doit être au format JSON ou CSV (par exemple l’export « Exporter en CSV »).")
    elif content:
        if len(content.encode("utf-8")) > limit:
            raise HTTPException(status_code=413, detail="Contenu trop volumineux.")
        rooms, errors = inventory_import.parse_json(content)
    else:
        errors.append("Choisissez un fichier JSON ou CSV.")
    if not errors and not rooms:
        errors.append("Le fichier ne contient aucune pièce.")
    plan = None if errors else inventory_import.plan(session, property_.id, rooms, mode, "overwrite")
    document_ids = {
        value for entry in (plan.rooms if plan else []) for update in entry["update"]
        for name, pair in update["changes"].items() if name == "purchase_document_id" for value in pair if value
    }
    document_names = dict(session.exec(
        select(Document.id, Document.display_name).where(Document.id.in_(document_ids))).all()) if document_ids else {}
    for entry in plan.rooms if plan else []:
        for update in entry["update"]:
            update["display"] = [
                {"field": IMPORT_FIELD_LABELS[name], "before": _display_value(name, old, document_names),
                 "after": _display_value(name, new, document_names)}
                for name, (old, new) in update["changes"].items()
            ]
    return templates.TemplateResponse(
        request=request,
        name="inventory_import_preview.html",
        context={
            "request": request,
            "property": property_,
            "users": list_users(session),
            "current_user": _current_user(request, session),
            "plan": plan,
            "errors": errors,
            "mode": mode,
            "modes": inventory_import.MODES,
            "content": _content_json(rooms) if plan and plan.has_changes else "",
            "file_name": file_name,
        },
    )


@router.post("/properties/{property_id}/inventory/import/apply")
async def inventory_import_apply(property_id: int, request: Request, session: Session = Depends(get_session)):
    user, property_ = _property(request, session, property_id)
    form = await request.form()
    mode = str(form.get("mode", "complete"))
    if mode not in inventory_import.MODES:
        raise HTTPException(status_code=400, detail="Mode d’import inconnu.")
    content = str(form.get("content", ""))
    if not content or len(content.encode("utf-8")) > settings.max_json_import_size_bytes:
        raise HTTPException(status_code=400, detail="Contenu d’import manquant ou trop volumineux.")
    rooms, errors = inventory_import.parse_json(content)
    if errors or not rooms:
        raise HTTPException(status_code=400, detail=" ".join(errors) or "Aucune pièce à importer.")
    changes: list[dict] = []
    try:
        result = apply_inventory(session, property_.id, rooms, mode, "overwrite", changes)
        record_batch(session, user, property_.id, "inventory",
                     json.dumps({"schema": "gestion-locative/1", "inventory": json.loads(content)},
                                ensure_ascii=False),
                     changes, summary=inventory_summary(result))
        session.commit()
    except Exception:
        session.rollback()
        raise
    return RedirectResponse(f"/properties/{property_.id}/inventory?imported=1", status_code=303)


@router.post("/properties/{property_id}/inventory/templates")
async def inventory_apply_template(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    _user, property_ = _property(request, session, property_id)
    form = await request.form()
    try:
        apply_room_template(session, property_.id, str(form.get("room_name", "")))
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return RedirectResponse(
        f"/properties/{property_id}/inventory", status_code=303
    )


@router.post("/properties/{property_id}/inventory/rooms")
async def inventory_create_room(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    _user, property_ = _property(request, session, property_id)
    form = await request.form()
    try:
        create_room(session, property_.id, str(form.get("name", "")))
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return RedirectResponse(f"/properties/{property_id}/inventory", status_code=303)


@router.post("/properties/{property_id}/inventory/rooms/{room_id}/rename")
async def inventory_rename_room(
    property_id: int,
    room_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _user, property_ = _property(request, session, property_id)
    form = await request.form()
    try:
        rename_room(session, property_.id, room_id, str(form.get("name", "")))
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return _after_change(request, session, property_, "Pièce renommée.")


@router.post("/properties/{property_id}/inventory/rooms/{room_id}/reorder/{direction}")
def inventory_reorder_room(
    property_id: int,
    room_id: int,
    direction: str,
    request: Request,
    session: Session = Depends(get_session),
):
    _user, property_ = _property(request, session, property_id)
    try:
        reorder_room(session, property_.id, room_id, direction)
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return _after_change(request, session, property_)


@router.post("/properties/{property_id}/inventory/items/{item_id}/reorder/{direction}")
def inventory_reorder_item(
    property_id: int,
    item_id: int,
    direction: str,
    request: Request,
    session: Session = Depends(get_session),
):
    _user, property_ = _property(request, session, property_id)
    try:
        reorder_item(session, property_.id, item_id, direction)
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return _after_change(request, session, property_)


@router.post("/properties/{property_id}/inventory/rooms/{room_id}/delete")
def inventory_delete_room(
    property_id: int,
    room_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _user, property_ = _property(request, session, property_id)
    try:
        delete_room(session, property_.id, room_id)
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return _after_change(request, session, property_, "Pièce supprimée.")


@router.post("/properties/{property_id}/inventory/rooms/{room_id}/items")
async def inventory_create_item(
    property_id: int,
    room_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _user, property_ = _property(request, session, property_id)
    form = await request.form()
    try:
        create_item(
            session,
            property_.id,
            room_id,
            str(form.get("label", "")),
        )
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return _after_change(request, session, property_, "Objet ajouté.")


@router.post("/properties/{property_id}/inventory/items/{item_id}/edit")
async def inventory_edit_item(
    property_id: int,
    item_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _user, property_ = _property(request, session, property_id)
    form = await request.form()
    try:
        update_item(
            session,
            property_.id,
            item_id,
            label=form.get("label", ""),
            quantity=form.get("quantity", 1),
            category=form.get("category", "other"),
            condition=form.get("condition", "good"),
            brand_model=form.get("brand_model", ""),
            notes=form.get("notes", ""),
            purchase_date=form.get("purchase_date", ""),
            purchase_price_cents=form.get("purchase_price_cents", ""),
            purchase_document_id=form.get("purchase_document_id", ""),
            is_active=form.get("is_active") == "on",
        )
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return _after_item_change(request, session, property_, item_id, "Modifications enregistrées.")


@router.get("/properties/{property_id}/inventory/items/{item_id}/panel", response_class=HTMLResponse)
def inventory_item_panel(property_id: int, item_id: int, request: Request, session: Session = Depends(get_session)):
    """Everything about one item in a dialog: fields, photos, move, duplicate, delete."""
    _user, property_ = _property(request, session, property_id)
    context = _inventory_context(request, session, property_)
    item = session.exec(
        select(InventoryItem).where(InventoryItem.id == item_id, InventoryItem.property_id == property_.id)
    ).first()
    if item is None:
        raise HTTPException(status_code=404, detail="Objet introuvable")
    return templates.TemplateResponse(request=request, name="partials/inventory_item_panel.html", context={
        **context, "item": item, "room": session.get(InventoryRoom, item.room_id),
        "photo_ids": context["photos_by_item"].get(item.id, []),
    })


@router.post("/properties/{property_id}/inventory/items/{item_id}/quantity")
async def inventory_change_quantity(
    property_id: int,
    item_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _user, property_ = _property(request, session, property_id)
    form = await request.form()
    try:
        item = session.exec(
            select(InventoryItem).where(
                InventoryItem.id == item_id,
                InventoryItem.property_id == property_.id,
            )
        ).first()
        if item is None:
            raise LookupError("Objet introuvable")
        delta = int(form.get("delta", "0"))
        update_item(
            session,
            property_.id,
            item_id,
            quantity=max(0, item.quantity + delta),
        )
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return _after_change(request, session, property_)


@router.post("/properties/{property_id}/inventory/items/{item_id}/duplicate")
async def inventory_duplicate_item(
    property_id: int,
    item_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _user, property_ = _property(request, session, property_id)
    form = await request.form()
    raw_room_id = str(form.get("room_id", "")).strip()
    try:
        duplicate_item(
            session,
            property_.id,
            item_id,
            int(raw_room_id) if raw_room_id else None,
        )
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return _after_change(request, session, property_, "Objet dupliqué.")


@router.post("/properties/{property_id}/inventory/items/{item_id}/move")
async def inventory_move_item(
    property_id: int,
    item_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _user, property_ = _property(request, session, property_id)
    form = await request.form()
    try:
        if not str(form.get("room_id", "")).isdigit():
            raise ValueError("Choisissez la pièce de destination.")
        move_item(session, property_.id, item_id, int(str(form.get("room_id"))))
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return _after_change(request, session, property_, "Objet déplacé.")


@router.post("/properties/{property_id}/inventory/items/{item_id}/delete")
def inventory_delete_item(
    property_id: int,
    item_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _user, property_ = _property(request, session, property_id)
    try:
        delete_item(session, property_.id, item_id)
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return _after_change(request, session, property_, "Objet supprimé.")


@router.post("/properties/{property_id}/inventory/conditions")
async def inventory_bulk_condition(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    _user, property_ = _property(request, session, property_id)
    form = await request.form()
    try:
        bulk_set_condition(
            session,
            property_.id,
            [int(value) for value in form.getlist("item_ids")],
            str(form.get("condition", "")),
        )
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return _after_change(request, session, property_, "État appliqué aux objets cochés.")


@router.post("/properties/{property_id}/inventory/items/{item_id}/photos")
async def inventory_upload_photos(
    property_id: int,
    item_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user, property_ = _property(request, session, property_id)
    item = session.exec(
        select(InventoryItem).where(
            InventoryItem.id == item_id,
            InventoryItem.property_id == property_.id,
        )
    ).first()
    if item is None:
        raise HTTPException(status_code=404, detail="Objet introuvable")
    room = session.get(InventoryRoom, item.room_id)
    form = await request.form()
    uploads = [
        file
        for file in form.getlist("files")
        if isinstance(file, StarletteUploadFile) and file.filename
    ]
    if not uploads:
        raise HTTPException(status_code=400, detail="Choisissez au moins une photo.")

    def store() -> list[str]:
        # Pillow work (decoding, thumbnails): in a worker thread, so that the server keeps
        # answering the other requests (thumbnails, other actions) while a photo is processed.
        errors = []
        for uploaded in uploads:
            try:
                if uploaded.size is not None and uploaded.size > settings.max_upload_size_bytes:
                    raise ValueError("Le fichier dépasse la taille maximale autorisée.")
                photo, _message = upload_photo(
                    session,
                    property_.id,
                    user.id,
                    uploaded.filename,
                    uploaded.file,
                    settings.data_dir,
                    settings.max_upload_size_bytes,
                    room=room.name,
                    caption=item.label,
                    library_root=settings.library_path,
                )
                if photo is not None:
                    attach_photo(session, property_.id, item_id, photo.id)
            except ValueError as exc:
                errors.append(f"{uploaded.filename} : {exc}")
        return errors

    try:
        errors = await run_in_threadpool(store)
    finally:
        for uploaded in uploads:
            await uploaded.close()
    if errors:
        raise HTTPException(status_code=400, detail=" ".join(errors))
    return _after_item_change(request, session, property_, item_id, "Photo(s) ajoutée(s).")


@router.get("/properties/{property_id}/inventory/items/{item_id}/photo-picker", response_class=HTMLResponse)
def inventory_photo_picker(property_id: int, item_id: int, request: Request, session: Session = Depends(get_session)):
    """The gallery in a dialog: photos of the item's room first, tick several, save once."""
    _user, property_ = _property(request, session, property_id)
    try:
        choices = photo_choices(session, property_.id, item_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return templates.TemplateResponse(request=request, name="partials/inventory_photo_picker.html",
                                      context={"property": property_, **choices})


@router.post("/properties/{property_id}/inventory/items/{item_id}/photos/set")
async def inventory_set_photos(property_id: int, item_id: int, request: Request, session: Session = Depends(get_session)):
    _user, property_ = _property(request, session, property_id)
    raw = (await request.form()).getlist("photo_ids")
    if any(not str(value).isdigit() for value in raw):
        raise HTTPException(status_code=400, detail="Choisissez des photos de la galerie.")
    try:
        added, removed = set_item_photos(session, property_.id, item_id, [int(value) for value in raw])
    except LookupError as exc:
        raise _service_error(exc) from exc
    parts = []
    if added:
        parts.append(f"{added} photo{'s' if added > 1 else ''} liée{'s' if added > 1 else ''}")
    if removed:
        parts.append(f"{removed} déliée{'s' if removed > 1 else ''}")
    return _after_item_change(request, session, property_, item_id, (", ".join(parts) or "Aucun changement") + ".")


@router.get("/properties/{property_id}/inventory/items/{item_id}/photos/{photo_id}/editor", response_class=HTMLResponse)
def inventory_photo_editor(property_id: int, item_id: int, photo_id: int, request: Request,
                           session: Session = Depends(get_session)):
    """Zoom, crop and draw on a photo for an item (dialog); nothing is saved until « Enregistrer »."""
    from app.services import photo_edits  # noqa: PLC0415

    _user, property_ = _property(request, session, property_id)
    try:
        item, photo, link = photo_link(session, property_.id, item_id, photo_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return templates.TemplateResponse(request=request, name="partials/inventory_photo_editor.html", context={
        "property": property_, "item": item, "photo": photo, "linked": link is not None,
        "edits": link.edits if link else None, "colors": photo_edits.COLORS,
    })


@router.post("/properties/{property_id}/inventory/items/{item_id}/photos/{photo_id}/edits")
async def inventory_photo_edits(property_id: int, item_id: int, photo_id: int, request: Request,
                                session: Session = Depends(get_session)):
    _user, property_ = _property(request, session, property_id)
    raw = str((await request.form()).get("edits", ""))
    try:
        link = set_photo_edits(session, property_.id, item_id, photo_id, raw)
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return _after_item_change(request, session, property_, item_id,
                         "Photo recadrée ou annotée." if link.edits else "Photo liée telle quelle.")


@router.post("/properties/{property_id}/inventory/items/{item_id}/photos/link")
async def inventory_link_photo(property_id: int, item_id: int, request: Request, session: Session = Depends(get_session)):
    _user, property_ = _property(request, session, property_id)
    raw = str((await request.form()).get("photo_id", ""))
    if not raw.isdigit():
        raise HTTPException(status_code=400, detail="Choisissez une photo.")
    try:
        attach_photo(session, property_.id, item_id, int(raw))
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return _after_item_change(request, session, property_, item_id, "Photo liée à l’objet.")


@router.post("/properties/{property_id}/inventory/items/{item_id}/photos/{photo_id}/delete")
def inventory_detach_photo(
    property_id: int,
    item_id: int,
    photo_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _user, property_ = _property(request, session, property_id)
    detach_photo(session, property_.id, item_id, photo_id)
    return _after_item_change(request, session, property_, item_id, "Photo déliée.")


@router.post("/properties/{property_id}/inventory/items/{item_id}/purchase-document")
async def inventory_set_purchase_document(
    property_id: int,
    item_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _user, property_ = _property(request, session, property_id)
    form = await request.form()
    try:
        document_id = str(form.get("document_id", "")).strip()
        if document_id:
            link_purchase_document(
                session, property_.id, item_id, int(document_id)
            )
        else:
            unlink_purchase_document(session, property_.id, item_id)
    except (ValueError, LookupError) as exc:
        raise _service_error(exc) from exc
    return _after_change(request, session, property_, "Justificatif enregistré.")
