from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import shutil
from urllib.parse import parse_qs, quote, urlencode, urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from sqlmodel import Session, select
from starlette.datastructures import UploadFile as StarletteUploadFile
from starlette.templating import Jinja2Templates

from app.config import settings
from app.db import engine, get_session
from app.models import (
    INVOICE_CATEGORIES,
    MemberRole,
    Document,
    DocumentCategory,
    DocumentTag,
    Event,
    EventKind,
    Folder,
    InventoryItem,
    Inspection,
    InspectionIssue,
    InspectionIssueStatus,
    InspectionKind,
    ApplicationDocument,
    ApplicationSection,
    ChecklistItem,
    ContactKind,
    ContactRole,
    DocumentContact,
    DocumentContactSource,
    DocumentContactStatus,
    LoanApplication,
    LoanStatus,
    KeyInfo,
    Photo,
    Property,
    Tenant,
    Tag,
    User,
)
from app.services import deductibility as deductibility_svc
from app.services import launcher as launcher_svc
from app.services import properties as property_costs
from app.services import doc_suggest
from app.services import contact_roles
from app.services import access_items as access_items_svc
from app.services import illustrations as illustrations_svc
from app.services import tenant_insurance as tenant_insurance_svc
from app.services.finances import month_chart as finances_month_chart
from app.services import cotenants as cotenants_svc
from app.services import guarantees as guarantees_svc
from app.services import rent_mail, sharing
from app.services.entities import list_for_user as list_entities
from app.services.documents import (
    CHUNK_SIZE,
    FILE_TYPES,
    ColumnFilters,
    create_zip,
    delete_document as delete_document_service,
    folder_with_subfolders,
    invoices_by_year,
    list_document_tags,
    list_documents,
    matching_document_ids,
    SELECT_ALL_LIMIT,
    list_property_tags,
    list_user_documents,
    list_user_tags,
    PAGE_SIZE as DOCUMENT_PAGE_SIZE,
    upload_document,
    update_document as update_document_service,
)
from app.services import library
from app.services.folders import (
    apply_template as apply_folder_template,
    create as create_folder,
    delete as delete_folder,
    get_tree as get_folder_tree,
    move as move_folder,
    move_documents,
    rename as rename_folder,
    reorder as reorder_folder,
    set_folder_defaults,
)
from app.services.applications import (
    approximate_total_cost,
    attach_document,
    checklist_progress,
    checklist_progress_by_application,
    compare,
    create_application,
    create_application_zip,
    detach_document,
    get_or_create_section,
)
from app.services.key_info import (
    add_key_info as add_key_info_service,
    delete_key_info as delete_key_info_service,
    edit_key_info as edit_key_info_service,
    get_key_info,
    list_key_infos,
    move_key_info as move_key_info_service,
)
from app.services.properties import (
    create_property as create_property_service,
    get_property_for_member,
    list_related_properties,
    list_user_apartments,
    list_user_properties,
    features as property_features,
    parse_property_form,
    property_form_values,
    update_property as update_property_service,
)
from app.services.photos import (
    ROOMS,
    delete_photo as delete_photo_service,
    list_photo_groups,
    move_photo_to_property,
    photo_derivative_path,
    set_cover_photo as set_cover_photo_service,
    update_photo as update_photo_service,
    upload_photo,
)
from app.services.tenancy import (
    current_tenant,
    delete_event as delete_event_service,
    delete_tenant as delete_tenant_service,
    is_tenant_current,
    list_current_tenants,
    list_events,
    list_tenants,
    parse_event_form,
    parse_tenant_form,
    save_event,
    save_tenant,
)
from app.services.contacts import (
    contact_is_visible,
    create_contact,
    link_property as link_contact_property,
    list_contacts_for_property,
    list_property_contacts,
    list_visible_document_contacts,
    list_visible_contacts,
)
from app.services import users as users_service
from app.services.users import (
    create_user as create_user_service,
    delete_user as delete_user_service,
    list_users,
    rename_user as rename_user_service,
)
from app.services.text import normalize
from app.services.text_index import (
    clear_document_index,
    search_document_text,
    set_document_sensitive,
    text_index_status,
)
from app.services.listings import property_listing_cards
from app.services.activity import log_activity
from app.services import agenda as agenda_svc
from app.services import checklists as checklists_svc
from app.services import help as help_svc
from app.services import onboarding as onboarding_svc
from app.services import rent as rent_svc
from app.services import pwa as pwa_svc
from app.services import revisions as revisions_svc
from app.services.formatting import euros, register_filters, s


APP_DIR = Path(__file__).parent.parent
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
register_filters(templates.env)
templates.env.globals["is_tenant_current"] = is_tenant_current
templates.env.globals["cotenant_share"] = cotenants_svc.share_amount
templates.env.globals["cotenant_solidarity"] = cotenants_svc.solidarity_ends
templates.env.globals["property_art"] = illustrations_svc.property_art
templates.env.globals["details_line"] = agenda_svc.details_line
templates.env.globals["checklist_kinds"] = lambda: checklists_svc.KINDS
templates.env.globals["insurance_due_date"] = tenant_insurance_svc.due_date
templates.env.globals["month_chart"] = finances_month_chart
templates.env.globals["notary_fees"] = property_costs.notary_fees
templates.env.globals["notary_fees_text"] = property_costs.notary_fees_text
templates.env.globals["acquisition_cost"] = property_costs.acquisition_cost
templates.env.globals["deductible_info"] = deductibility_svc.describe
templates.env.globals["deductible_text"] = deductibility_svc.text


# Changes whenever a stylesheet or script changes, so that browsers (and the
# service worker) fetch the new file after an update instead of a cached copy.
templates.env.globals["asset_version"] = pwa_svc.asset_version()


router = APIRouter()
MAX_UPLOAD_SUGGESTIONS = 30  # documents read for suggestions after one upload (first PDF pages each)
MAX_IMPORTED = 200  # documents of one upload listed alone afterwards (« imported=… » in the address)

EVENT_LABELS = {
    EventKind.WORKS.value: "Travaux",
    EventKind.NOTICE.value: "Préavis",
    EventKind.ASSEMBLY.value: "Assemblée générale",
    EventKind.INSPECTION.value: "Visite / inspection",
    EventKind.OTHER.value: "Autre",
}
CONTACT_ROLE_LABELS = contact_roles.ROLE_LABELS


def _key_info_group(label: str) -> str:
    normalized = label.casefold()
    if any(word in normalized for word in ("syndic", "gestionnaire", "contact", "urgence")):
        return "Gestion et contacts"
    if any(word in normalized for word in ("assurance", "contrat", "taxe", "impôt")):
        return "Contrats et assurances"
    if any(word in normalized for word in ("eau", "électricité", "electricite", "gaz", "compteur", "vanne")):
        return "Compteurs et coupures"
    if any(word in normalized for word in ("code", "accès", "acces", "portail", "clé", "cle")):
        return "Accès"
    if any(word in normalized for word in ("dpe", "carrez", "surface")):
        return "Diagnostics et surfaces"
    return "Autres informations"


def _group_key_infos(key_infos: list[KeyInfo]) -> list[tuple[str, list[KeyInfo]]]:
    groups: dict[str, list[KeyInfo]] = {}
    for key_info in key_infos:
        groups.setdefault(_key_info_group(key_info.label), []).append(key_info)
    preferred_order = (
        "Gestion et contacts",
        "Contrats et assurances",
        "Compteurs et coupures",
        "Accès",
        "Diagnostics et surfaces",
        "Autres informations",
    )
    return [(name, groups[name]) for name in preferred_order if name in groups]


def _event_context() -> dict:
    return {"event_kinds": list(EventKind), "event_labels": EVENT_LABELS}


def _tenant_context(
    property_: Property, session: Session, user_id: int, error: str | None = None
) -> dict:
    tenants = list_tenants(session, property_.id)
    return {
        "property": property_,
        "tenants": tenants,
        "rent": rent_svc.rent_status_for_tenants(session, tenants),
        **revisions_svc.tenant_extras(session, tenants),
        "current_tenant": current_tenant(tenants),
        "contacts": list_contacts_for_property(session, property_.id, user_id),
        "mailings": rent_mail.history(session, [tenant.id for tenant in tenants]),
        "guarantees": guarantees_svc.for_tenants(session, [tenant.id for tenant in tenants]),
        "guarantee_kinds": guarantees_svc.KINDS,
        "cotenants": cotenants_svc.for_tenants(session, [tenant.id for tenant in tenants]),
        "error": error,
    }


def _render_tenant_list(
    request: Request,
    property_: Property,
    session: Session,
    user_id: int,
    error: str | None = None,
):
    return templates.TemplateResponse(
        request=request,
        name="partials/tenant_list.html",
        context=_tenant_context(property_, session, user_id, error),
    )


def _render_tenant_list_update(
    request: Request, property_: Property, session: Session, user_id: int, **extra
):
    return templates.TemplateResponse(
        request=request,
        name="partials/tenant_list_update.html",
        context={**_tenant_context(property_, session, user_id), "oob": True, **extra},
    )


def _render_event_list(
    request: Request,
    property_: Property,
    session: Session,
    error: str | None = None,
):
    return templates.TemplateResponse(
        request=request,
        name="partials/event_list.html",
        context={
            "property": property_,
            "events": list_events(session, property_.id),
            "error": error,
            **_event_context(),
        },
    )


def _current_user(request: Request, session: Session) -> User | None:
    raw_id = request.cookies.get("current_user_id")
    if not raw_id or not raw_id.isdigit():
        return None
    return session.get(User, int(raw_id))


def _require_user(request: Request, session: Session) -> User:
    user = _current_user(request, session)
    if user is None:
        raise HTTPException(status_code=303, headers={"Location": "/users"})
    return user


def _member_property(
    session: Session, property_id: int, user_id: int
) -> Property:
    try:
        return get_property_for_member(session, property_id, user_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _editable_property(session: Session, property_id: int, user_id: int) -> Property:
    """Like ``_member_property``, but refuses members with read-only access."""
    property_ = _member_property(session, property_id, user_id)
    if not sharing.can_edit(sharing.member_role(session, property_id, user_id)):
        raise HTTPException(status_code=403, detail="Vous avez accès à ce bien en lecture seule.")
    return property_


def _member_key_info(
    session: Session, property_id: int, key_info_id: int
) -> KeyInfo:
    try:
        return get_key_info(session, property_id, key_info_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _member_document(
    session: Session, property_id: int, document_id: int
) -> Document:
    document = session.get(Document, document_id)
    if (
        document is None
        or document.property_id != property_id
        or document.trashed_at is not None
    ):
        raise HTTPException(status_code=404, detail="Document introuvable")
    return document


def _member_folder(session: Session, property_id: int, folder_id: int) -> Folder:
    folder = session.get(Folder, folder_id)
    if folder is None or folder.property_id != property_id:
        raise HTTPException(status_code=404, detail="Dossier introuvable")
    return folder


def _member_photo(session: Session, property_id: int, photo_id: int) -> Photo:
    photo = session.get(Photo, photo_id)
    if photo is None or photo.property_id != property_id or photo.trashed_at is not None:
        raise HTTPException(status_code=404, detail="Photo introuvable")
    return photo


def _render(
    request: Request,
    template: str,
    session: Session,
    **context,
) -> HTMLResponse:
    current = _current_user(request, session)
    context.update(users=list_users(session), current_user=current,
                   is_admin=users_service.is_admin(session, current, settings.admin_username),
                   self_update=settings.self_update and bool(settings.admin_username) and not settings.demo_mode,
                   # The sidebar's « Mes biens » list: active properties, read only when the page renders it.
                   nav_properties=lambda: [row for row in list_user_properties(session, current.id) if not row.archived]
                   if current is not None else [])
    if context["self_update"] and current is not None and context["is_admin"]:
        from app.services import updates as updates_svc  # noqa: PLC0415

        # New commits found by the update watcher: a banner once, then a count in the menu.
        context.update(update_banner=lambda: updates_svc.take_notice(settings),
                       update_count=lambda: len(updates_svc.news(settings)))
    property_ = context.get("property")
    if current is not None and getattr(property_, "id", None) and "my_role" not in context:
        context["my_role"] = sharing.member_role(session, property_.id, current.id)
    return templates.TemplateResponse(
        request=request,
        name=template,
        context=context,
    )


def _render_users(
    request: Request, session: Session, error: str | None = None, status_code: int = 200
) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="users.html",
        context={
            "users": list_users(session),
            "current_user": _current_user(request, session),
            "is_admin": True,
            "admin_username": settings.admin_username,
            "admin_exists": users_service.admin_user(session, settings.admin_username) is not None,
            "error": error,
        },
        status_code=status_code,
    )


def _render_property_form(
    request: Request,
    session: Session,
    user: User,
    property_: Property | None = None,
    values: dict[str, str] | None = None,
    error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    form_values = values or property_form_values(property_)
    apartments = list_user_apartments(session, user.id)
    context = {
        "users": list_users(session),
        "current_user": user,
        "property": property_,
        "values": form_values,
        "apartments": apartments,
        "entities": list_entities(session, user.id),
        "error": error,
    }
    return templates.TemplateResponse(
        request=request,
        name="property_form.html",
        context=context,
        status_code=status_code,
    )


def _render_property_info(
    request: Request,
    session: Session,
    user: User,
    property_: Property,
    *,
    editing: bool = False,
    values: dict[str, str] | None = None,
    error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    if editing:
        return templates.TemplateResponse(
            request=request,
            name="partials/property_info_edit.html",
            context={
                "property": property_,
                "values": values or property_form_values(property_),
                "apartments": list_user_apartments(session, user.id),
                "entities": list_entities(session, user.id),
                "error": error,
            },
            status_code=status_code,
        )
    return templates.TemplateResponse(
        request=request,
        name="partials/property_info.html",
        context={
            "property": property_,
            "related_properties": list_related_properties(
                session, property_, user.id
            ),
        },
        status_code=status_code,
    )


def _form_values(form) -> dict[str, str]:
    fields = (
        "kind",
        "name",
        "address",
        "lot",
        "surface_m2",
        "floor",
        "purchase_price",
        "purchase_date",
        "notes",
        "parent_id",
        "archived",
        "is_furnished",
        "enclosed",
        "rent_reference",
        "rent_reference_max",
        "entity_id",
    )
    return {name: str(form.get(name, "")) for name in fields}


def _render_key_info_list(
    request: Request, property_: Property, session: Session, adding: bool = False
) -> HTMLResponse:
    key_infos = list_key_infos(session, property_.id)
    return templates.TemplateResponse(
        request=request,
        name="partials/key_info_list.html",
        context={
            "property": property_,
            "key_infos": key_infos,
            "key_info_groups": _group_key_infos(key_infos),
            "key_info_adding": adding,  # keep the add form open to add another one
        },
    )


def _document_list_context(
    session: Session,
    property_: Property,
    *,
    category: str = "",
    tag: str = "",
    year: str = "",
    search: str = "",
    sort: str = "date_desc",
    page: int = 1,
    invoices_only: bool = False,
    folder: str = "",
    include_subfolders: bool = True,
    tags: list[str] | None = None,
    sensitive: bool = False,
    column_filters: ColumnFilters | None = None,
    imported: list[int] | None = None,
) -> dict:
    column_filters = column_filters or ColumnFilters()
    tree = get_folder_tree(session, property_.id) if not invoices_only else []
    folder_map = _flatten_folder_tree(tree)
    selected_folder = None
    folder_ids = None
    if folder and folder != "unclassified":
        selected_folder = next(
            (item for item in folder_map if str(item.id) == folder), None
        )
        if selected_folder is None:
            raise ValueError("Dossier introuvable.")
        folder_ids = [selected_folder.id]
        if include_subfolders:
            folder_ids.extend(_descendant_folder_ids(tree, selected_folder.id))
    filters = dict(
        category=category,
        tag=tag,
        year=year,
        search=search,
        invoices_only=invoices_only,
        tags=tags,
        folder_ids=folder_ids,
        sensitive_only=sensitive,
        unclassified=folder == "unclassified",
        column_filters=column_filters,
        document_ids=imported or None,
    )
    documents, total = list_documents(session, property_.id, sort=sort, page=page, **filters)
    # Ids of the matching documents on other pages, for "select all" (one query).
    all_matching_ids = (
        matching_document_ids(session, property_.id, **filters) if total > len(documents) else []
    )
    document_tags = {document.id: [] for document in documents}
    if document_tags:
        rows = session.exec(
            select(DocumentTag.document_id, Tag.name)
            .join(Tag, Tag.id == DocumentTag.tag_id)
            .where(DocumentTag.document_id.in_(document_tags))
            .order_by(Tag.name.collate("NOCASE"))
        ).all()
        for document_id, tag_name in rows:
            document_tags[document_id].append(tag_name)
    unclassified_count = session.exec(
        select(func.count(Document.id)).where(
            Document.property_id == property_.id,
            Document.folder_id.is_(None),
            Document.trashed_at.is_(None),
        )
    ).one() if not invoices_only else 0
    duplicate_hashes = set(
        session.exec(
            select(Document.sha256)
            .where(
                Document.property_id == property_.id,
                Document.trashed_at.is_(None),
            )
            .group_by(Document.sha256)
            .having(func.count(Document.id) > 1)
        ).all()
    )
    open_folder_ids = set()
    if selected_folder is not None:
        parent_id = selected_folder.parent_id
        by_id = {item.id: item for item in folder_map}
        while parent_id is not None and parent_id in by_id:
            open_folder_ids.add(parent_id)
            parent_id = by_id[parent_id].parent_id
    return {
        "property": property_,
        "documents": documents,
        "all_matching_ids": all_matching_ids,
        "select_all_limit": SELECT_ALL_LIMIT,
        "duplicate_hashes": duplicate_hashes,
        "document_tags": document_tags,
        "categories": list(DocumentCategory),
        "tags": list_property_tags(session, property_.id),
        "category_filter": category,
        "columns": column_filters,
        "file_types": FILE_TYPES,
        # Every filter but the page and the sort, for the pagination and the column headers.
        "filter_query": urlencode(
            [(key, value) for key, value in (
                ("search", search), ("category", category), ("tag", tag), ("year", year),
                ("folder", folder), ("sensitive", "true" if sensitive else ""),
                ("imported", ",".join(str(item) for item in imported or [])),
            ) if value]
            + ([("include_subfolders", "false")] if not include_subfolders else [])
            + [("tags", item) for item in tags or []]
            + list(column_filters.items().items())
        ),
        "tag_filter": tag,
        "year_filter": year,
        "search": search,
        "sort": sort,
        "page": max(page, 1),
        "page_count": max(1, (total + 19) // 20),
        "total": total,
        "invoices_only": invoices_only,
        "list_path": (
            f"/properties/{property_.id}/invoices"
            if invoices_only
            else f"/properties/{property_.id}/documents"
        ),
        "folder_tree": tree,
        "folders": folder_map,
        "selected_folder": selected_folder,
        "open_folder_ids": open_folder_ids,
        "folder_paths": _folder_paths(folder_map),
        "folder_filter": folder,
        "include_subfolders": include_subfolders,
        "unclassified_count": unclassified_count,
        "tag_filters": tags or ([tag] if tag else []),
        "sensitive_filter": sensitive,
        "imported": imported or [],
        "imported_query": ",".join(str(item) for item in imported or []),
    }


def _flatten_folder_tree(tree: list[dict]) -> list[Folder]:
    result: list[Folder] = []
    stack = list(reversed(tree))
    while stack:
        node = stack.pop()
        result.append(node["folder"])
        stack.extend(reversed(node["children"]))
    return result


def _folder_paths(folders: list[Folder]) -> dict[int, str]:
    by_id = {item.id: item for item in folders}
    paths = {}
    for folder in folders:
        names = [folder.name]
        parent_id = folder.parent_id
        while parent_id is not None and parent_id in by_id:
            parent = by_id[parent_id]
            names.append(parent.name)
            parent_id = parent.parent_id
        paths[folder.id] = " / ".join(reversed(names))
    return paths


def _descendant_folder_ids(tree: list[dict], folder_id: int) -> list[int]:
    result = []
    stack = list(tree)
    while stack:
        node = stack.pop()
        if node["folder"].id == folder_id:
            pending = list(node["children"])
            while pending:
                child = pending.pop()
                result.append(child["folder"].id)
                pending.extend(child["children"])
            break
        stack.extend(node["children"])
    return result


def _render_document_list(
    request: Request,
    session: Session,
    property_: Property,
    *,
    messages: list[str] | None = None,
    error: str | None = None,
    status_code: int = 200,
    suggested: list[dict] | None = None,
    **filters,
) -> HTMLResponse:
    context = _document_list_context(session, property_, **filters)
    context.update(messages=messages or [], error=error, suggested=suggested or [], suggest=doc_suggest,
                   fragment=True)
    return templates.TemplateResponse(
        request=request,
        name="partials/document_list.html",
        context=context,
        status_code=status_code,
    )


def _imported_ids(value: str) -> list[int]:
    """« imported=3,4,5 »: the documents just added by an upload, shown alone until left."""
    return [int(item) for item in value.split(",") if item.strip().isdigit()][:MAX_IMPORTED]


def _documents_back(form, property_id: int) -> str:
    """Where to go back after an action on a document list: the list with its search, as the page
    sent it in « next » (a documents or invoices list only), else the property's documents."""
    default = f"/properties/{property_id}/documents"
    value = str(form.get("next") or "")
    parsed = urlparse(value)
    allowed = (default, f"/properties/{property_id}/invoices", "/documents")
    if parsed.scheme or parsed.netloc or parsed.path not in allowed or "\\" in value:
        return default
    return parsed.path + (f"?{parsed.query}" if parsed.query else "")


@router.get("/documents", response_class=HTMLResponse)
def all_documents_page(
    request: Request,
    property_id: str = "",
    category: str = "",
    search: str = "",
    origin: str = "",
    sort: str = "date_desc",
    page: int = 1,
    tag: str = "",
    folder: str = "",
    session: Session = Depends(get_session),
):
    """Every document of the user's properties in one place (no invoice filter)."""
    user = _require_user(request, session)
    properties = list_user_properties(session, user.id)
    selected_property = int(property_id) if property_id.isdigit() else None
    column_filters = ColumnFilters.from_query(request.query_params)
    folder_ids = None
    folder_name = ""
    if folder.isdigit():
        try:
            folder_property, folder_ids = folder_with_subfolders(session, int(folder), [item.id for item in properties])
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if selected_property is not None and selected_property != folder_property:
            folder_ids = []
        folder_name = session.get(Folder, int(folder)).name
    try:
        rows, total = list_user_documents(
            session,
            [item.id for item in properties],
            property_id=selected_property,
            category=category,
            search=search.strip(),
            origin=origin,
            sort=sort,
            page=page,
            tag=tag.strip(),
            column_filters=column_filters,
            folder_ids=folder_ids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    page_count = max(1, (total + DOCUMENT_PAGE_SIZE - 1) // DOCUMENT_PAGE_SIZE)
    filters = {
        "property_id": property_id if selected_property else "",
        "folder": folder if folder_ids is not None else "",
        "category": category,
        "tag": tag.strip(),
        "search": search.strip(),
        "origin": origin,
        "sort": sort,
        **column_filters.items(),
    }
    return _render(
        request,
        "all_documents.html",
        session,
        rows=rows,
        total=total,
        page=max(1, page),
        page_count=page_count,
        properties=properties,
        categories=list(DocumentCategory),
        tags=list_user_tags(session, [item.id for item in properties]),
        filters=filters,
        sort_base="/documents?" + "".join(
            f"{quote(key)}={quote(str(value))}&" for key, value in filters.items() if value and key != "sort"),
        columns=column_filters,
        file_types=FILE_TYPES,
        query_base=urlencode({key: value for key, value in filters.items() if value}),
        folder_name=folder_name,
    )


@router.get("/help", response_class=HTMLResponse)
def help_panel(request: Request, path: str = "/", topic: str = ""):
    """The « ? » side panel: the help of the page at ``path`` (or the topic chosen in its list)."""
    chosen = help_svc.BY_KEY.get(topic) or help_svc.topic_for(path)
    return templates.TemplateResponse(
        request=request, name="partials/help_panel.html",
        context={"topic": chosen, "topics": help_svc.TOPICS, "general": help_svc.GENERAL, "path": path},
    )


@router.get("/documents/picker")
def document_picker(request: Request, q: str = "", property_id: int | None = None,
                    session: Session = Depends(get_session)):
    """The documents matching a search, for the searchable pickers (js/picker.js): at most 30,
    newest first, with their property and date as a hint."""
    user = _require_user(request, session)
    properties = list_user_properties(session, user.id)
    ids = [item.id for item in properties]
    if property_id is not None and property_id not in ids:
        raise HTTPException(status_code=404, detail="Bien introuvable")
    rows, _total = list_user_documents(session, ids, property_id=property_id, search=q.strip()[:100],
                                       sort="recent", page=1, page_size=30)
    return [
        {"value": document.id, "label": document.display_name,
         "hint": " · ".join(part for part in (
             property_name, document.doc_date.strftime("%d/%m/%Y") if document.doc_date else "") if part)}
        for document, property_name in rows
    ]


def _dashboard_deadlines(items: list[dict], coming: int = 6) -> list[dict]:
    """Every late deadline (at most ten), then the next ``coming`` ones."""
    late = [item for item in items if item["overdue"]]
    return late[:10] + [item for item in items if not item["overdue"]][:coming]


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request, session: Session = Depends(get_session)):
    user = _current_user(request, session)
    property_cards = list_user_properties(session, user.id) if user is not None else []
    current_by_property = {}
    if user is not None:
        tenants_by_property: dict[int, list[Tenant]] = {}
        for tenant in list_current_tenants(
            session, [property_.id for property_ in property_cards]
        ):
            tenants_by_property.setdefault(tenant.property_id, []).append(tenant)
        current_by_property = {
            property_.id: current_tenant(tenants_by_property.get(property_.id, []))
            for property_ in property_cards
        }
    cover_photos = {}
    if property_cards:
        cover_photos = {
            photo.property_id: photo
            for photo in session.exec(
                select(Photo).where(
                    Photo.property_id.in_([item.id for item in property_cards]),
                    Photo.is_cover.is_(True),
                    Photo.trashed_at.is_(None),
                )
            ).all()
        }
    rent_alerts = rent_svc.overdue_rents(session, [item.id for item in property_cards])
    upcoming = (
        checklists_svc.attach(session, user.id, _dashboard_deadlines(
            agenda_svc.upcoming(session, property_cards, horizon_days=30, reply_days=agenda_svc.reply_days(user))))
        if user is not None
        else []
    )
    home_apps, home_tools = launcher_svc.home_apps(
        properties=len([item for item in property_cards if not item.archived]),
        upcoming=len(upcoming), late_rents=len(rent_alerts),
        counts=launcher_svc.home_counts(session, user.id) if user is not None else {},
        calls=bool(user is not None and user.call_import_dir),
        admin=user is not None and users_service.is_admin(session, user, settings.admin_username),
    ) if user is not None else ([], [])
    return _render(
        request,
        "dashboard.html",
        session,
        properties=property_cards,
        current_tenants=current_by_property,
        cover_photos=cover_photos,
        rent_alerts=rent_alerts,
        today=date.today(),
        upcoming=upcoming,
        home_apps=home_apps,
        home_tools=home_tools,
        getting_started=(
            onboarding_svc.getting_started(session, user.id, [item.id for item in property_cards])
            if user is not None
            else None
        ),
        monthly_rent_cents=sum(
            tenant.rent_cents
            for tenant in current_by_property.values()
            if tenant is not None
        ),
    )


def _health_data(session: Session) -> dict:
    # The files may not exist (a database URL elsewhere, an in-memory database in tests).
    db_size = sum(path.stat().st_size for path in (
        settings.database_path, settings.database_path.with_name(settings.database_path.name + "-wal"),
    ) if path.exists())
    document_count = session.exec(
        select(func.count(Document.id)).where(Document.trashed_at.is_(None))
    ).one()
    from app.services import monitoring

    results = monitoring.checks(session, settings)
    return {
        "status": monitoring.summary(results),
        "version": settings.version,
        "database_size_bytes": db_size,
        "document_count": document_count,
        "index_status": text_index_status(engine, settings.fts_enabled),
        "checks": results,
    }


@router.get("/health")
def health(session: Session = Depends(get_session)):
    return JSONResponse(_health_data(session))


@router.get("/status", response_class=HTMLResponse)
def status_page(request: Request, session: Session = Depends(get_session)):
    return _render(
        request,
        "status.html",
        session,
        health=_health_data(session),
    )


def _library_settings_context(session: Session) -> dict:
    trash_records = library.list_trash(session)
    missing_documents = list(
        session.exec(
            select(Document)
            .where(
                Document.file_status == "missing",
                Document.trashed_at.is_(None),
            )
            .order_by(Document.property_id, Document.id)
        ).all()
    )
    missing_photos = list(
        session.exec(
            select(Photo)
            .where(
                Photo.file_status == "missing",
                Photo.trashed_at.is_(None),
            )
            .order_by(Photo.property_id, Photo.id)
        ).all()
    )
    properties_by_id = {
        item.id: item for item in session.exec(select(Property)).all()
    }
    return {
        "library_path": settings.library_path,
        "free_bytes": shutil.disk_usage(settings.library_path).free,
        "scan_status": library.scan_status(),
        "trash_items": [
            {
                "record": record,
                "kind": "photo" if isinstance(record, Photo) else "document",
                "name": (
                    record.original_name
                    if isinstance(record, Photo)
                    else record.display_name
                ),
            }
            for record in trash_records
        ],
        "missing_items": [
            *[
                {
                    "record": record,
                    "kind": "document",
                    "name": record.display_name,
                }
                for record in missing_documents
            ],
            *[
                {
                    "record": record,
                    "kind": "photo",
                    "name": record.original_name or record.caption or f"Photo {record.id}",
                }
                for record in missing_photos
            ],
        ],
        "properties_by_id": properties_by_id,
    }


@router.get("/settings/library", response_class=HTMLResponse)
def library_settings_page(
    request: Request,
    session: Session = Depends(get_session),
):
    _require_user(request, session)
    return templates.TemplateResponse(
        request=request,
        name="library_settings.html",
        context={
            **_library_settings_context(session),
            "trash_retention_days": settings.trash_retention_days,
        },
    )


@router.post("/settings/library/scan", response_class=HTMLResponse)
def start_library_scan(
    request: Request,
    session: Session = Depends(get_session),
):
    _require_user(request, session)
    library.start_background_scan(
        engine,
        library_root=settings.library_path,
        data_dir=settings.data_dir,
        nice=settings.library_scan_nice,
    )
    return templates.TemplateResponse(
        request=request,
        name="partials/library_scan_status.html",
        context={"scan_status": library.scan_status()},
    )


@router.get("/settings/library/scan-status", response_class=HTMLResponse)
def get_library_scan_status(
    request: Request,
    session: Session = Depends(get_session),
):
    _require_user(request, session)
    return templates.TemplateResponse(
        request=request,
        name="partials/library_scan_status.html",
        context={"scan_status": library.scan_status()},
    )


@router.post("/settings/library/trash/{record_type}/{record_id}/restore")
def restore_library_record(
    record_type: str,
    record_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _require_user(request, session)
    record_model = {"document": Document, "photo": Photo}.get(record_type)
    record = session.get(record_model, record_id) if record_model is not None else None
    if record is None or record.trashed_at is None:
        raise HTTPException(status_code=404, detail="Élément introuvable dans la corbeille.")
    try:
        library.restore_document(
            session, record, settings.data_dir, settings.library_path
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if isinstance(record, Document):
        clear_document_index(session, record.id)
        session.commit()
    return RedirectResponse("/settings/library", status_code=303)


@router.post("/settings/library/trash/purge")
def purge_library_trash(
    request: Request,
    session: Session = Depends(get_session),
):
    _require_user(request, session)
    library.purge_trash(
        session, settings.data_dir, settings.trash_retention_days
    )
    return RedirectResponse("/settings/library", status_code=303)


@router.post("/settings/library/missing/{record_type}/{record_id}/remove")
def remove_missing_library_record(
    record_type: str,
    record_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    _require_user(request, session)
    record_model = {"document": Document, "photo": Photo}.get(record_type)
    record = session.get(record_model, record_id) if record_model is not None else None
    if record is None or record.file_status != "missing" or record.trashed_at is not None:
        raise HTTPException(status_code=404, detail="Enregistrement introuvable.")
    if isinstance(record, Document):
        clear_document_index(session, record.id)
    session.delete(record)
    session.commit()
    return RedirectResponse("/settings/library", status_code=303)


@router.get("/search", response_class=HTMLResponse)
def global_search(
    request: Request,
    query: str = "",
    session: Session = Depends(get_session),
):
    user = _current_user(request, session)
    if len(query) > 200:
        raise HTTPException(status_code=400, detail="La recherche est trop longue.")
    results = (
        search_document_text(
            session,
            user.id,
            query,
            index_sensitive=settings.fts_index_sensitive,
        )
        if user is not None
        else []
    )
    # Documents whose name, tags, supplier, notes or category hold the words: found even when
    # their text is not indexed (scans, text search turned off).
    named, named_total = ([], 0)
    if user is not None and query.strip():
        named, named_total = list_user_documents(
            session, [item.id for item in list_user_properties(session, user.id)], search=query.strip(),
            sort="date_desc", page_size=30)
    return _render(
        request,
        "search_results.html",
        session,
        query=query,
        results=results,
        named=named,
        named_total=named_total,
        index_status=text_index_status(engine, settings.fts_enabled),
    )


@router.get("/search/quick", response_class=HTMLResponse)
def quick_search(request: Request, query: str = "", session: Session = Depends(get_session)):
    """Results of the Ctrl+K palette (an HTML fragment)."""
    from app.services import quick_search as quick  # noqa: PLC0415

    user = _current_user(request, session)
    if user is None:
        raise HTTPException(status_code=401, detail="Connexion requise.")
    query = query[:200]
    return templates.TemplateResponse(
        request=request,
        name="partials/palette_results.html",
        context={"query": query, "groups": quick.search(session, user, query)},
    )


def _require_admin(request: Request, session: Session) -> None:
    """User management is for the administrator (ADMIN_USERNAME), see users.is_admin."""
    if not users_service.is_admin(session, _current_user(request, session), settings.admin_username):
        raise HTTPException(status_code=403, detail="Seul l’administrateur peut gérer les utilisateurs.")


@router.get("/users", response_class=HTMLResponse)
def users_page(request: Request, session: Session = Depends(get_session)):
    _require_admin(request, session)
    return _render_users(request, session)


@router.post("/users")
async def create_user(request: Request, session: Session = Depends(get_session)):
    if list_users(session):  # the very first user is created by whoever installs the app
        _require_admin(request, session)
    form = await request.form()
    name = str(form.get("name", "")).strip()
    if not name:
        return _render_users(request, session, "Le nom est obligatoire.", 400)
    try:
        user = create_user_service(session, name)
    except ValueError as exc:
        return _render_users(request, session, str(exc), 400)
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        "current_user_id",
        str(user.id),
        httponly=True,
        samesite="lax",
    )
    return response


@router.post("/users/select")
async def select_user(request: Request, session: Session = Depends(get_session)):
    form = await request.form()
    raw_id = str(form.get("user_id", ""))
    user = session.get(User, int(raw_id)) if raw_id.isdigit() else None
    if user is None:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        "current_user_id",
        str(user.id),
        httponly=True,
        samesite="lax",
    )
    return response


@router.post("/users/{user_id}/rename")
async def rename_user(
    user_id: int, request: Request, session: Session = Depends(get_session)
):
    _require_admin(request, session)
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")
    form = await request.form()
    name = str(form.get("name", "")).strip()
    if not name:
        return _render_users(request, session, "Le nom est obligatoire.", 400)
    try:
        rename_user_service(session, user, name)
    except ValueError as exc:
        return _render_users(request, session, str(exc), 400)
    return RedirectResponse("/users", status_code=303)


@router.post("/users/{user_id}/delete")
def delete_user(
    user_id: int, request: Request, session: Session = Depends(get_session)
):
    _require_admin(request, session)
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")
    try:
        delete_user_service(session, user)
    except ValueError as exc:
        return _render_users(request, session, str(exc), 409)
    response = RedirectResponse("/users", status_code=303)
    if _current_user(request, session) is None:
        response.delete_cookie("current_user_id")
    return response


@router.get("/properties/new", response_class=HTMLResponse)
def new_property_page(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    return _render_property_form(request, session, user)


@router.post("/properties/new")
async def create_property(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    form = await request.form()
    try:
        values = parse_property_form(form, user, session)
    except ValueError as exc:
        return _render_property_form(
            request,
            session,
            user,
            values=_form_values(form),
            error=str(exc),
            status_code=400,
        )
    property_ = create_property_service(session, user.id, values)
    return RedirectResponse(f"/properties/{property_.id}", status_code=303)


@router.get("/properties/{property_id}/edit", response_class=HTMLResponse)
def edit_property_page(
    property_id: int,
    request: Request,
    partial: bool = False,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    if partial:
        return _render_property_info(
            request, session, user, property_, editing=True
        )
    return _render_property_form(request, session, user, property_)


@router.post("/properties/{property_id}/edit")
async def edit_property(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    form = await request.form()
    try:
        values = parse_property_form(form, user, session)
    except ValueError as exc:
        if request.headers.get("HX-Request"):
            return _render_property_info(
                request,
                session,
                user,
                property_,
                editing=True,
                values=_form_values(form),
                error=str(exc),
            )
        return _render_property_form(
            request,
            session,
            user,
            property_,
            _form_values(form),
            str(exc),
            400,
        )
    update_property_service(session, property_, values)
    log_activity(session, property_id, user.id, "property_edit", "Fiche du bien modifiée", "property", property_id)
    if request.headers.get("HX-Request"):
        return templates.TemplateResponse(
            request=request,
            name="partials/property_info_update.html",
            context={
                "property": property_,
                "related_properties": list_related_properties(
                    session, property_, user.id
                ),
            },
        )
    return RedirectResponse(f"/properties/{property_id}#tab-apercu", status_code=303)


@router.get("/properties/{property_id}", response_class=HTMLResponse)
def property_page(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    related = list_related_properties(session, property_, user.id)
    key_infos = list_key_infos(session, property_id)
    tenants = list_tenants(session, property_id)
    invoices = list(
        session.exec(
            select(Document)
            .where(
                Document.property_id == property_id,
                Document.category.in_(INVOICE_CATEGORIES),
                Document.trashed_at.is_(None),
            )
            .order_by(Document.doc_date.desc().nullslast(), Document.id.desc())
            .limit(5)
        ).all()
    )
    documents = list(
        session.exec(
            select(Document)
            .where(
                Document.property_id == property_id,
                Document.trashed_at.is_(None),
            )
            .order_by(Document.doc_date.desc().nullslast(), Document.id.desc())
            .limit(5)
        ).all()
    )
    applications = list(session.exec(select(LoanApplication).where(
        LoanApplication.property_id == property_id
    ).order_by(LoanApplication.bank_name)).all())
    application_cards = []
    application_ids = [item.id for item in applications]
    doc_counts = dict(session.exec(select(ApplicationDocument.application_id, func.count(ApplicationDocument.id)).where(
        ApplicationDocument.application_id.in_(application_ids)
    ).group_by(ApplicationDocument.application_id)).all()) if application_ids else {}
    progress_by_application = checklist_progress_by_application(session, applications)
    for item in applications:
        application_cards.append({"application": item, "progress": progress_by_application[item.id], "document_count": doc_counts.get(item.id, 0)})
    latest_entry_inspection = session.exec(
        select(Inspection)
        .where(
            Inspection.property_id == property_id,
            Inspection.kind == InspectionKind.ENTRY,
        )
        .order_by(Inspection.inspection_date.desc(), Inspection.id.desc())
        .limit(1)
    ).first()
    latest_exit_inspection = session.exec(
        select(Inspection)
        .where(
            Inspection.property_id == property_id,
            Inspection.kind == InspectionKind.EXIT,
        )
        .order_by(Inspection.inspection_date.desc(), Inspection.id.desc())
        .limit(1)
    ).first()
    open_inspection_issue_count = session.exec(
        select(func.count(InspectionIssue.id))
        .join(Inspection, Inspection.id == InspectionIssue.inspection_id)
        .where(
            Inspection.property_id == property_id,
            InspectionIssue.status == InspectionIssueStatus.OPEN,
        )
    ).one()
    rent_status = rent_svc.rent_status_for_tenants(session, tenants)
    tasks = agenda_svc.list_tasks(session, property_id)
    property_contacts = contact_roles.current_first(list_property_contacts(session, property_id, user.id))
    features = property_features(property_)
    tenant_now = current_tenant(tenants)
    apps = launcher_svc.property_apps(
        property_, features, launcher_svc.property_counts(session, property_id),
        open_tasks=len(tasks["open"]), contacts=len(property_contacts), tenant_name=tenant_now.name if tenant_now else None,
        late_rents=sum(len(status["overdue"]) for status in rent_status.values()),
    )
    return _render(
        request,
        "property_detail.html",
        session,
        property=property_,
        apps=apps,
        latest_entry_inspection=latest_entry_inspection,
        latest_exit_inspection=latest_exit_inspection,
        open_inspection_issue_count=open_inspection_issue_count,
        related_properties=related,
        key_infos=key_infos,
        key_info_groups=_group_key_infos(key_infos),
        tenants=tenants,
        rent=rent_status,
        **revisions_svc.tenant_extras(session, tenants),
        current_tenant=tenant_now,
        mailings=rent_mail.history(session, [tenant.id for tenant in tenants]),
        guarantees=guarantees_svc.for_tenants(session, [tenant.id for tenant in tenants]),
        guarantee_kinds=guarantees_svc.KINDS,
        cotenants=cotenants_svc.for_tenants(session, [tenant.id for tenant in tenants]),
        access_items=access_items_svc.list_for(session, property_id, tenants),
        access_kinds=access_items_svc.KINDS,
        features=features,
        events=list_events(session, property_id),
        tasks=tasks,
        recent_documents=documents,
        recent_invoices=invoices,
        loan_application_cards=application_cards,
        listing_cards=property_listing_cards(session, property_id),
        property_contacts=property_contacts,
        contacts=list_contacts_for_property(session, property_id, user.id),
        contact_role_labels=CONTACT_ROLE_LABELS,
        cover_photo=next(
            iter(
                session.exec(
                    select(Photo)
                    .where(
                        Photo.property_id == property_id,
                        Photo.is_cover.is_(True),
                        Photo.trashed_at.is_(None),
                    )
                    .limit(1)
                ).all()
            ),
            None,
        ),
        **_event_context(),
    )


@router.get(
    "/properties/{property_id}/emergency",
    response_class=HTMLResponse,
)
def emergency_sheet(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    key_infos = list_key_infos(session, property_id)
    emergency_roles = {
        ContactRole.SYNDIC,
        ContactRole.INSURER,
        ContactRole.PARKING_MANAGER,
        ContactRole.UTILITY,
        ContactRole.CONTRACTOR,
    }
    emergency_contacts = [
        row
        for row in list_property_contacts(session, property_id, user.id)
        if row[0].role in emergency_roles and not contact_roles.is_former(row[0])
    ]
    return _render(
        request,
        "emergency_sheet.html",
        session,
        property=property_,
        key_info_groups=_group_key_infos(key_infos),
        emergency_contacts=emergency_contacts,
        contact_role_labels=CONTACT_ROLE_LABELS,
    )


def _member_tenant(
    session: Session, property_id: int, tenant_id: int
) -> Tenant:
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.property_id != property_id:
        raise HTTPException(status_code=404, detail="Locataire introuvable")
    return tenant


def _sync_tenant_contact(session: Session, tenant: Tenant, user_id: int, old_name: str | None = None) -> None:
    """Copy the tenant's name (when the contact showed the old one), phone and e-mail onto their
    (own) contact; the contact's other copies follow (services/contact_sync.py)."""
    from app.services import contact_sync  # noqa: PLC0415

    if tenant.contact_id is not None and contact_is_visible(session, tenant.contact_id, user_id):
        contact_sync.to_contact(session, tenant.contact_id, user_id, name=tenant.name, old_name=old_name,
                                email=tenant.email, phone=tenant.phone)


def _member_event(session: Session, property_id: int, event_id: int) -> Event:
    event = session.get(Event, event_id)
    if event is None or event.property_id != property_id:
        raise HTTPException(status_code=404, detail="Événement introuvable")
    return event


@router.post(
    "/properties/{property_id}/tenants",
    response_class=HTMLResponse,
)
async def add_tenant(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    form = await request.form()
    try:
        values = parse_tenant_form(form)
        created_contact = False
        if form.get("create_contact") == "on":
            if values["contact_id"] is not None:
                raise ValueError("Choisissez un contact existant ou créez-en un.")
            contact = create_contact(
                session,
                ContactKind.PERSON,
                str(form.get("new_contact_name", "")).strip()
                or str(values["name"]),
                user.id,
                email=str(values["email"] or ""),
                phone=str(values["phone"] or ""),
            )
            values["contact_id"] = contact.id
            created_contact = True
        if not created_contact and values["contact_id"] is not None and values["contact_id"] not in {
            contact.id for contact in list_contacts_for_property(session, property_id, user.id)
        }:
            raise ValueError("Le contact doit être lié à ce bien.")
        tenant = save_tenant(session, property_id, values)
        log_activity(session, property_id, user.id, "tenant_add", f"Locataire ajouté : {tenant.name}", "tenant", tenant.id)
        _sync_tenant_contact(session, tenant, user.id)
        if tenant.contact_id is not None:
            role = (
                ContactRole.TENANT
                if is_tenant_current(tenant)
                else ContactRole.FORMER_TENANT
            )
            link_contact_property(
                session,
                tenant.contact_id,
                property_id,
                role,
                start_date=tenant.lease_start,
                end_date=tenant.lease_end,
            )
    except ValueError as exc:
        if request.headers.get("HX-Request"):
            return _render_tenant_list(request, property_, session, user.id, str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _render_tenant_list_update(request, property_, session, user.id)


@router.get(
    "/properties/{property_id}/tenants/{tenant_id}/edit",
    response_class=HTMLResponse,
)
def edit_tenant_form(
    property_id: int,
    tenant_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    return templates.TemplateResponse(
        request=request,
        name="partials/tenant_edit.html",
        context={
            "property": property_,
            "tenant": tenant,
            "contacts": list_contacts_for_property(session, property_id, user.id),
        },
    )


@router.post(
    "/properties/{property_id}/tenants/{tenant_id}/edit",
    response_class=HTMLResponse,
)
async def edit_tenant(
    property_id: int,
    tenant_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    form = await request.form()
    try:
        values = parse_tenant_form(form)
        created_contact = False
        if form.get("create_contact") == "on":
            if values["contact_id"] is not None:
                raise ValueError("Choisissez un contact existant ou créez-en un.")
            contact = create_contact(
                session,
                ContactKind.PERSON,
                str(form.get("new_contact_name", "")).strip()
                or str(values["name"]),
                user.id,
                email=str(values["email"] or ""),
                phone=str(values["phone"] or ""),
            )
            values["contact_id"] = contact.id
            created_contact = True
        if not created_contact and values["contact_id"] is not None and values["contact_id"] not in {
            contact.id for contact in list_contacts_for_property(session, property_id, user.id)
        }:
            raise ValueError("Le contact doit être lié à ce bien.")
        old_name = tenant.name
        tenant = save_tenant(session, property_id, values, tenant)
        log_activity(session, property_id, user.id, "tenant_edit", f"Locataire modifié : {tenant.name}", "tenant", tenant.id)
        _sync_tenant_contact(session, tenant, user.id, old_name)
        if tenant.contact_id is not None:
            role = (
                ContactRole.TENANT
                if is_tenant_current(tenant)
                else ContactRole.FORMER_TENANT
            )
            link_contact_property(
                session,
                tenant.contact_id,
                property_id,
                role,
                start_date=tenant.lease_start,
                end_date=tenant.lease_end,
            )
    except ValueError as exc:
        if request.headers.get("HX-Request"):
            return _render_tenant_list(request, property_, session, user.id, str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _render_tenant_list_update(request, property_, session, user.id)


@router.post("/properties/{property_id}/tenants/{tenant_id}/rent/{month}")
async def set_rent_payment(
    property_id: int,
    tenant_id: int,
    month: str,
    request: Request,
    session: Session = Depends(get_session),
):
    """Check / uncheck one month of rent (HTMX: re-render the tenant list)."""
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    form = await request.form()
    paid = str(form.get("is_paid", "")) in {"1", "true", "on"}
    try:
        rent_svc.set_payment(session, tenant, month, paid, user.id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    label = rent_svc.month_label(rent_svc.parse_month(month))
    log_activity(
        session, property_id, user.id, "rent_payment",
        f"Loyer de {label} {'reçu' if paid else 'marqué non payé'} : {tenant.name}",
        "tenant", tenant.id,
    )
    if request.headers.get("HX-Request"):
        return _render_tenant_list_update(request, property_, session, user.id)
    target = str(form.get("next", "")).strip()
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        target = f"/properties/{property_id}"
    return RedirectResponse(target, status_code=303)


@router.post("/properties/{property_id}/tenants/{tenant_id}/delete")
def delete_tenant(
    property_id: int,
    tenant_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    tenant = _member_tenant(session, property_id, tenant_id)
    tenant_name = tenant.name
    delete_tenant_service(session, tenant)
    log_activity(session, property_id, user.id, "tenant_delete", f"Bail supprimé : {tenant_name}", "tenant", tenant_id)
    if request.headers.get("HX-Request"):
        return templates.TemplateResponse(
            request=request,
            name="partials/tenant_delete_update.html",
            context={**_tenant_context(property_, session, user.id), "oob": True},
        )
    return RedirectResponse(f"/properties/{property_.id}#tab-apercu", status_code=303)


@router.post(
    "/properties/{property_id}/events",
    response_class=HTMLResponse,
)
async def add_event(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    form = await request.form()
    try:
        save_event(session, property_id, parse_event_form(form))
    except ValueError as exc:
        if request.headers.get("HX-Request"):
            return _render_event_list(request, property_, session, str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _render_event_list(request, property_, session)


@router.get(
    "/properties/{property_id}/events/{event_id}/edit",
    response_class=HTMLResponse,
)
def edit_event_form(
    property_id: int,
    event_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    event = _member_event(session, property_id, event_id)
    return templates.TemplateResponse(
        request=request,
        name="partials/event_edit.html",
        context={"property": property_, "event": event, **_event_context()},
    )


@router.post(
    "/properties/{property_id}/events/{event_id}/edit",
    response_class=HTMLResponse,
)
async def edit_event(
    property_id: int,
    event_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    event = _member_event(session, property_id, event_id)
    form = await request.form()
    try:
        save_event(session, property_id, parse_event_form(form), event)
    except ValueError as exc:
        if request.headers.get("HX-Request"):
            return _render_event_list(request, property_, session, str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _render_event_list(request, property_, session)


@router.post("/properties/{property_id}/events/{event_id}/delete")
def delete_event(
    property_id: int,
    event_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    event = _member_event(session, property_id, event_id)
    delete_event_service(session, event)
    if request.headers.get("HX-Request"):
        return Response(status_code=204)
    return RedirectResponse(f"/properties/{property_.id}#sec-events", status_code=303)


@router.post("/properties/{property_id}/key-info")
async def add_key_info(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    form = await request.form()
    try:
        add_key_info_service(
            session,
            property_id,
            str(form.get("label", "")),
            str(form.get("value", "")),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_activity(session, property_id, user.id, "key_info",
                 f"Info clé ajoutée : {str(form.get('label', '')).strip()}")
    return _render_key_info_list(request, property_, session, adding=True)


@router.get(
    "/properties/{property_id}/key-info/{key_info_id}/edit",
    response_class=HTMLResponse,
)
def edit_key_info_form(
    property_id: int,
    key_info_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    key_info = _member_key_info(session, property_id, key_info_id)
    return templates.TemplateResponse(
        request=request,
        name="partials/key_info_edit.html",
        context={"property": property_, "key_info": key_info},
    )


@router.post(
    "/properties/{property_id}/key-info/{key_info_id}/edit",
    response_class=HTMLResponse,
)
async def edit_key_info(
    property_id: int,
    key_info_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    key_info = _member_key_info(session, property_id, key_info_id)
    form = await request.form()
    try:
        edit_key_info_service(
            session,
            key_info,
            str(form.get("label", "")),
            str(form.get("value", "")),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return templates.TemplateResponse(
        request=request,
        name="partials/key_info_row.html",
        context={"property": property_, "key_info": key_info},
    )


@router.post(
    "/properties/{property_id}/key-info/{key_info_id}/delete",
    response_class=HTMLResponse,
)
def delete_key_info(
    property_id: int,
    key_info_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    key_info = _member_key_info(session, property_id, key_info_id)
    delete_key_info_service(session, key_info)
    return Response(content="", media_type="text/html")


@router.post(
    "/properties/{property_id}/key-info/{key_info_id}/move/{direction}",
    response_class=HTMLResponse,
)
def move_key_info(
    property_id: int,
    key_info_id: int,
    direction: str,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    key_info = _member_key_info(session, property_id, key_info_id)
    try:
        move_key_info_service(session, property_id, key_info, direction)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _render_key_info_list(request, property_, session)


@router.get(
    "/properties/{property_id}/documents",
    response_class=HTMLResponse,
)
def documents_page(
    property_id: int,
    request: Request,
    category: str = "",
    tag: str = "",
    year: str = "",
    search: str = "",
    sort: str = "date_desc",
    page: int = 1,
    text_query: str = "",
    folder: str = "",
    include_subfolders: bool = True,
    tags: list[str] | None = None,
    sensitive: bool = False,
    imported: str = "",
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    imported_ids = _imported_ids(imported)
    try:
        context = _document_list_context(
            session,
            property_,
            category=category,
            tag=tag,
            year=year,
            search=search,
            sort=sort,
            page=page,
            folder=folder,
            include_subfolders=include_subfolders,
            tags=tags,
            sensitive=sensitive,
            column_filters=ColumnFilters.from_query(request.query_params),
            imported=imported_ids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # Back on the documents just imported (after an edit): their suggestions are still offered.
    suggested = _document_suggestions(session, user.id, context["documents"][:MAX_UPLOAD_SUGGESTIONS]) \
        if imported_ids else []
    return _render(
        request,
        "documents.html",
        session,
        **context,
        suggested=suggested,
        suggest=doc_suggest,
        invoices_by_year={},
        text_query=text_query,
        text_results=search_document_text(
            session,
            user.id,
            text_query,
            property_id=property_.id,
            index_sensitive=settings.fts_index_sensitive,
        )
        if text_query
        else [],
        text_index_status=text_index_status(engine, settings.fts_enabled),
    )


@router.get(
    "/properties/{property_id}/invoices",
    response_class=HTMLResponse,
)
def invoices_page(
    property_id: int,
    request: Request,
    year: str = "",
    search: str = "",
    sort: str = "date_desc",
    page: int = 1,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    try:
        context = _document_list_context(
            session,
            property_,
            year=year,
            search=search,
            sort=sort,
            page=page,
            invoices_only=True,
            column_filters=ColumnFilters.from_query(request.query_params),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _render(
        request,
        "documents.html",
        session,
        **context,
        invoices_by_year=invoices_by_year(session, property_id),
    )


@router.post(
    "/properties/{property_id}/documents/upload",
    response_class=HTMLResponse,
)
async def upload_documents(
    property_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    form = await request.form()
    files = form.getlist("files")
    raw_folder_id = str(form.get("folder_id", "")).strip()
    try:
        folder_id = int(raw_folder_id) if raw_folder_id else None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Dossier invalide.") from exc
    if not files:
        return _render_document_list(
            request, session, property_, error="Choisissez au moins un fichier.",
            folder=str(folder_id or ""),
        )
    messages = []
    errors = []
    added: list[Document] = []
    for uploaded in files:
        if not isinstance(uploaded, StarletteUploadFile) or not uploaded.filename:
            continue
        try:
            if (
                uploaded.size is not None
                and uploaded.size > settings.max_upload_size_bytes
            ):
                raise ValueError("Le fichier dépasse la taille maximale autorisée.")
            _document, message = upload_document(
                session,
                property_id,
                user.id,
                uploaded.filename,
                uploaded.file,
                settings.data_dir,
                settings.max_upload_size_bytes,
                folder_id=folder_id,
                library_root=settings.library_path,
                add_duplicate=form.get("add_duplicate") == "on",
            )
            messages.append(message)
            if _document is not None:
                added.append(_document)
                log_activity(session, property_id, user.id, "document_upload",
                             f"Document ajouté : {_document.display_name}", "document", _document.id)
        except ValueError as exc:
            errors.append(f"{uploaded.filename} : {exc}")
        finally:
            await uploaded.close()
    suggested = _document_suggestions(session, user.id, added[:MAX_UPLOAD_SUGGESTIONS])
    imported = [document.id for document in added][:MAX_IMPORTED]
    response = _render_document_list(
        request,
        session,
        property_,
        messages=messages,
        error=" ".join(errors) or None,
        suggested=suggested,
        imported=imported or None,
        folder="" if imported else str(folder_id or ""),
    )
    if imported and request.headers.get("HX-Request"):
        # The address shows the documents just imported: an edit or a refresh keeps them all listed.
        response.headers["HX-Push-Url"] = (f"/properties/{property_id}/documents?imported="
                                           + ",".join(str(item) for item in imported))
    return response


@router.post("/properties/{property_id}/folders/apply-template")
def apply_property_folder_template(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    apply_folder_template(session, property_)
    return RedirectResponse(f"/properties/{property_id}", status_code=303)


@router.post("/properties/{property_id}/folders/create")
async def create_property_folder(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    form = await request.form()
    try:
        if form.get("parent_id") and not str(form.get("parent_id")).isdigit():
            raise ValueError("Dossier parent invalide.")
        parent_id = int(str(form.get("parent_id"))) if form.get("parent_id") else None
        create_folder(
            session,
            property_id,
            str(form.get("name", "")),
            parent_id,
            str(form.get("default_category", "")) or None,
            form.get("sensitive_default") == "on",
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(_documents_back(form, property_id), status_code=303)


@router.post("/properties/{property_id}/folders/{folder_id}/rename")
async def rename_property_folder(
    property_id: int, folder_id: int, request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    folder = _member_folder(session, property_id, folder_id)
    form = await request.form()
    try:
        rename_folder(session, folder, str(form.get("name", "")))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(_documents_back(form, property_id), status_code=303)


@router.post("/properties/{property_id}/folders/{folder_id}/defaults")
async def update_property_folder_defaults(
    property_id: int, folder_id: int, request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    folder = _member_folder(session, property_id, folder_id)
    form = await request.form()
    try:
        set_folder_defaults(
            session,
            folder,
            str(form.get("default_category", "")) or None,
            form.get("sensitive_default") == "on",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(_documents_back(form, property_id), status_code=303)


@router.post("/properties/{property_id}/folders/{folder_id}/reorder/{direction}")
async def reorder_property_folder(
    property_id: int, folder_id: int, direction: str, request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    folder = _member_folder(session, property_id, folder_id)
    form = await request.form()
    try:
        reorder_folder(session, folder, direction)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(_documents_back(form, property_id), status_code=303)


@router.post("/properties/{property_id}/folders/{folder_id}/delete")
async def delete_property_folder(
    property_id: int, folder_id: int, request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    folder = _member_folder(session, property_id, folder_id)
    form = await request.form()
    try:
        delete_folder(session, folder, form.get("move_contents") == "on")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return RedirectResponse(_documents_back(form, property_id), status_code=303)


@router.post("/properties/{property_id}/documents/{document_id}/move")
async def move_document_route(
    property_id: int, document_id: int, request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    document = _member_document(session, property_id, document_id)
    form = await request.form()
    raw_folder_id = str(form.get("folder_id", "")).strip()
    try:
        folder_id = int(raw_folder_id) if raw_folder_id else None
        move_documents(session, [document_id], folder_id, settings.library_path)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_activity(session, property_id, user.id, "document_move",
                 f"Document classé : {document.display_name}", "document", document_id)
    if request.headers.get("HX-Request"):
        return Response(status_code=204, headers={"HX-Refresh": "true"})
    return RedirectResponse(_documents_back(form, property_id), status_code=303)


@router.post("/properties/{property_id}/documents/{document_id}/sensitive")
async def document_sensitive_route(
    property_id: int, document_id: int, request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    document = _member_document(session, property_id, document_id)
    form = await request.form()
    value = str(form.get("is_sensitive", ""))
    if value not in {"true", "false"}:
        raise HTTPException(status_code=400, detail="Valeur de sensibilité invalide.")
    set_document_sensitive(session, document, value == "true")
    return RedirectResponse(_documents_back(form, property_id), status_code=303)


@router.post("/properties/{property_id}/documents/bulk")
async def bulk_documents(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    form = await request.form()
    try:
        document_ids = [int(value) for value in form.getlist("document_ids")]
        action = str(form.get("action", ""))
        if len(set(document_ids)) != len(document_ids):
            raise ValueError("La sélection contient des documents en double.")
        documents = list(session.exec(
            select(Document).where(
                Document.property_id == property_id,
                Document.id.in_(document_ids),
                Document.trashed_at.is_(None),
            )
        ).all())
        if not document_ids or len(documents) != len(set(document_ids)):
            raise ValueError("Sélection de documents invalide.")
        if action == "move":
            raw_folder_id = str(form.get("folder_id", "")).strip()
            move_documents(
                session,
                document_ids,
                int(raw_folder_id) if raw_folder_id else None,
                settings.library_path,
            )
        elif action in {"sensitive", "not_sensitive"}:
            for document in documents:
                document.is_sensitive = action == "sensitive"
                if document.is_sensitive:
                    clear_document_index(session, document.id, status="skipped")
                else:
                    clear_document_index(session, document.id)
            session.add_all(documents)
            session.commit()
        elif action == "application":
            application_id = int(str(form.get("application_id", "")))
            application = session.get(LoanApplication, application_id)
            if application is None or application.property_id != property_id:
                raise ValueError("Demande de prêt invalide.")
            section_id = str(form.get("application_section_id", "")).strip()
            section = session.get(ApplicationSection, int(section_id)) if section_id else None
            if section is not None and section.application_id != application.id:
                raise ValueError("Section invalide.")
            for document in documents:
                attach_document(session, application, document, section)
        elif action == "tag":
            name = str(form.get("tag_name", "")).strip()
            if not name or len(name) > 100:
                raise ValueError("Le tag doit contenir entre 1 et 100 caractères.")
            existing_tags = list(session.exec(select(Tag)).all())
            tag = next((item for item in existing_tags if normalize(item.name) == normalize(name)), None)
            if tag is None:
                tag = Tag(name=name)
                session.add(tag)
                session.flush()
            for document in documents:
                if session.get(DocumentTag, (document.id, tag.id)) is None:
                    session.add(DocumentTag(document_id=document.id, tag_id=tag.id))
            session.commit()
            from app.services import contact_rules

            contact_rules.apply_safely(session, documents)
        elif action == "delete":
            for document in documents:
                delete_document_service(
                    session, document, settings.data_dir, settings.library_path
                )
        elif action == "zip":
            zip_path = create_zip(
                session, property_id, document_ids, settings.data_dir,
                settings.library_path,
            )
            def content():
                try:
                    with zip_path.open("rb") as source:
                        while chunk := source.read(CHUNK_SIZE):
                            yield chunk
                finally:
                    zip_path.unlink(missing_ok=True)
            return StreamingResponse(
                content(),
                media_type="application/zip",
                headers={"Content-Length": str(zip_path.stat().st_size),
                         "Content-Disposition": "attachment; filename=documents.zip"},
            )
        else:
            raise ValueError("Action groupée invalide.")
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(_documents_back(form, property_id), status_code=303)


@router.get(
    "/properties/{property_id}/photos",
    response_class=HTMLResponse,
)
def photos_page(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    return _render(
        request,
        "photos.html",
        session,
        property=property_,
        photo_groups=list_photo_groups(session, property_id),
        rooms=ROOMS,
        properties=list_user_properties(session, user.id),
        messages=[],
        error=None,
    )


@router.post(
    "/properties/{property_id}/photos/upload",
    response_class=HTMLResponse,
)
async def upload_photos(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    form = await request.form()
    files = form.getlist("files")
    uploads = [
        item
        for item in files
        if isinstance(item, StarletteUploadFile) and item.filename
    ]
    room = str(form.get("room", "other"))
    caption = str(form.get("caption", ""))
    messages = []
    errors = []
    if not uploads:
        errors.append("Choisissez au moins une photo.")
    for uploaded in uploads:
        try:
            if (
                uploaded.size is not None
                and uploaded.size > settings.max_upload_size_bytes
            ):
                raise ValueError("Le fichier dépasse la taille maximale autorisée.")
            uploaded_photo, message = upload_photo(
                session,
                property_id,
                user.id,
                uploaded.filename,
                uploaded.file,
                settings.data_dir,
                settings.max_upload_size_bytes,
                room=room,
                caption=caption,
                library_root=settings.library_path,
            )
            messages.append(message)
            if uploaded_photo is not None and message.endswith("ajouté"):
                log_activity(session, property_id, user.id, "photo_upload",
                             f"Photo ajoutée : {uploaded.filename}", "photo", uploaded_photo.id)
        except ValueError as exc:
            errors.append(f"{uploaded.filename} : {exc}")
        finally:
            await uploaded.close()
    return _render(
        request,
        "photos.html",
        session,
        property=property_,
        photo_groups=list_photo_groups(session, property_id),
        rooms=ROOMS,
        properties=list_user_properties(session, user.id),
        messages=messages,
        error=" ".join(errors) or None,
    )


@router.post("/properties/{property_id}/photos/{photo_id}/edit")
async def edit_photo(
    property_id: int,
    photo_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    photo = _member_photo(session, property_id, photo_id)
    form = await request.form()
    target_text = str(form.get("target_property_id", "")).strip()
    try:
        room = str(form.get("room", ""))
        caption = str(form.get("caption", ""))
        if target_text and target_text != str(property_id):
            if not target_text.isdigit():
                raise ValueError("Bien de destination invalide.")
            target = _member_property(session, int(target_text), user.id)
            photo.caption = caption.strip()[:500]
            move_photo_to_property(session, photo, target, room, settings.library_path)
            log_activity(session, property_id, user.id, "photo_move",
                         f"Photo déplacée vers « {target.name} »", "photo", photo.id)
            log_activity(session, target.id, user.id, "photo_move",
                         f"Photo reçue depuis un autre bien", "photo", photo.id)
            return RedirectResponse(f"/properties/{target.id}/photos", status_code=303)
        previous_room = photo.room
        update_photo_service(session, photo, room, caption, settings.library_path)
        if photo.room != previous_room:
            log_activity(session, property_id, user.id, "photo_edit",
                         f"Photo classée dans « {ROOMS.get(photo.room, photo.room)} »", "photo", photo.id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(
            status_code=409, detail="Impossible de déplacer le fichier sur le disque (droits ou fichier verrouillé)."
        ) from exc
    return RedirectResponse(f"/properties/{property_id}/photos", status_code=303)


@router.post("/properties/{property_id}/photos/{photo_id}/cover")
def set_cover_photo(
    property_id: int,
    photo_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    try:
        set_cover_photo_service(session, property_id, photo_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return RedirectResponse("/", status_code=303)


@router.post("/properties/{property_id}/photos/{photo_id}/delete")
def delete_photo(
    property_id: int,
    photo_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    photo = _member_photo(session, property_id, photo_id)
    try:
        delete_photo_service(
            session, photo, settings.data_dir, settings.library_path
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(
            status_code=409, detail="Impossible de déplacer le fichier vers la corbeille (droits ou fichier verrouillé)."
        ) from exc
    log_activity(session, property_id, user.id, "photo_delete", "Photo supprimée (corbeille)", "photo", photo_id)
    return RedirectResponse(f"/properties/{property_id}/photos", status_code=303)


@router.get("/properties/{property_id}/photos/{photo_id}/thumbnail")
def photo_thumbnail(
    property_id: int,
    photo_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    photo = _member_photo(session, property_id, photo_id)
    path = photo_derivative_path(settings.data_dir, photo.sha256, "thumb")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Miniature introuvable")
    return FileResponse(path, media_type="image/jpeg")


@router.get("/properties/{property_id}/photos/{photo_id}/display")
def photo_display(
    property_id: int,
    photo_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    photo = _member_photo(session, property_id, photo_id)
    path = photo_derivative_path(settings.data_dir, photo.sha256, "display")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Image introuvable")
    return FileResponse(path, media_type="image/jpeg")


@router.get("/properties/{property_id}/photos/{photo_id}/download")
def download_photo(
    property_id: int,
    photo_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    photo = _member_photo(session, property_id, photo_id)
    try:
        with library.open_for_read(photo, settings.library_path) as source:
            size = source.seek(0, 2)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Fichier introuvable") from exc
    extension = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/bmp": ".bmp",
        "image/gif": ".gif",
    }.get(photo.mime, "")
    return StreamingResponse(
        library.stream_file(photo, settings.library_path),
        media_type=photo.mime,
        headers={
            "Content-Length": str(size),
            "Content-Disposition": (
                f"attachment; filename*=UTF-8''{quote(f'photo-{photo.id}{extension}', safe='')}"
            )
        },
    )


@router.get("/properties/{property_id}/documents/{document_id}/preview")
def preview_document_page(
    property_id: int,
    document_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    document = _member_document(session, property_id, document_id)
    try:
        with library.open_for_read(document, settings.library_path):
            pass
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Fichier introuvable") from exc

    document_contacts = list_visible_document_contacts(
        session, document_id, user.id
    )
    inventory_references = list(
        session.exec(
            select(InventoryItem)
            .where(InventoryItem.purchase_document_id == document_id)
            .order_by(InventoryItem.property_id, InventoryItem.room_id, InventoryItem.id)
        ).all()
    )
    return _render(
        request,
        "document_preview.html",
        session,
        property=property_,
        document=document,
        inventory_references=inventory_references,
        document_contacts=document_contacts,
        contacts=list_visible_contacts(session, user.id),
        contact_roles=list(ContactRole),
        contact_role_labels=CONTACT_ROLE_LABELS,
        contact_sources={
            DocumentContactSource.MANUAL: "Manuel",
            DocumentContactSource.AI_IMPORT: "IA",
            DocumentContactSource.TEXT_MATCH: "Suggéré",
        },
        contact_statuses=DocumentContactStatus,
        content_url=(
            f"/properties/{property_id}/documents/{document_id}/preview/content"
        ),
    )


@router.get(
    "/properties/{property_id}/documents/{document_id}/preview/content"
)
def preview_document_content(
    property_id: int,
    document_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    document = _member_document(session, property_id, document_id)
    if document.mime != "application/pdf" and not document.mime.startswith("image/"):
        raise HTTPException(status_code=415, detail="Aperçu indisponible pour ce fichier.")
    try:
        with library.open_for_read(document, settings.library_path) as source:
            size = source.seek(0, 2)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Fichier introuvable") from exc
    start, end = 0, size - 1
    status_code = 200
    range_header = request.headers.get("range")
    if range_header:
        if not range_header.startswith("bytes=") or "," in range_header:
            return Response(
                status_code=416,
                headers={"Content-Range": f"bytes */{size}", "Accept-Ranges": "bytes"},
            )
        raw_start, separator, raw_end = range_header[6:].partition("-")
        if not separator:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        try:
            if raw_start:
                start = int(raw_start)
                end = int(raw_end) if raw_end else size - 1
            else:
                suffix_size = int(raw_end)
                start = max(0, size - suffix_size)
                end = size - 1
        except ValueError:
            start = size
        if start < 0 or start >= size or end < start:
            return Response(
                status_code=416,
                headers={"Content-Range": f"bytes */{size}", "Accept-Ranges": "bytes"},
            )
        end = min(end, size - 1)
        status_code = 206

    content_length = max(0, end - start + 1)

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(content_length),
        "Content-Disposition": f"inline; filename*=UTF-8''{quote(document.display_name, safe='')}",
        "X-Content-Type-Options": "nosniff",
    }
    if status_code == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    return StreamingResponse(
        library.stream_file(document, settings.library_path, start=start, end=end),
        status_code=status_code,
        media_type=document.mime,
        headers=headers,
    )


@router.get("/properties/{property_id}/documents/{document_id}/download")
def download_document(
    property_id: int,
    document_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    document = _member_document(session, property_id, document_id)
    try:
        with library.open_for_read(document, settings.library_path) as source:
            size = source.seek(0, 2)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Fichier introuvable") from exc

    return StreamingResponse(
        library.stream_file(document, settings.library_path),
        media_type="application/octet-stream",
        headers={
            "Content-Length": str(size),
            "Content-Disposition": (
                f"attachment; filename*=UTF-8''{quote(document.display_name, safe='')}"
            ),
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post(
    "/properties/{property_id}/documents/zip",
)
async def zip_documents(
    property_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    form = await request.form()
    try:
        document_ids = [int(value) for value in form.getlist("document_ids")]
        zip_path = create_zip(
            session, property_id, document_ids, settings.data_dir,
            settings.library_path,
        )
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    def content():
        try:
            with zip_path.open("rb") as source:
                while chunk := source.read(CHUNK_SIZE):
                    yield chunk
        finally:
            zip_path.unlink(missing_ok=True)

    return StreamingResponse(
        content(),
        media_type="application/zip",
        headers={
            "Content-Length": str(zip_path.stat().st_size),
            "Content-Disposition": "attachment; filename=documents.zip",
        },
    )


@router.post(
    "/properties/{property_id}/documents/{document_id}/edit",
    response_class=HTMLResponse,
)
async def edit_document(
    property_id: int,
    document_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    document = _member_document(session, property_id, document_id)
    form = await request.form()
    try:
        update_document_service(
            session,
            document,
            str(form.get("display_name", "")),
            str(form.get("category", "")),
            str(form.get("doc_date", "")),
            str(form.get("amount", "")),
            str(form.get("supplier", "")),
            str(form.get("notes", "")),
            str(form.get("tags", "")),
            rename_file=form.get("rename_file", "on") == "on",
            library_root=settings.library_path,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Fichier introuvable.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_activity(session, property_id, user.id, "document_edit",
                 f"Document modifié : {document.display_name}", "document", document_id)
    if not request.headers.get("HX-Request"):
        return RedirectResponse(_documents_back(form, property_id), status_code=303)
    referring_url = urlparse(request.headers.get("referer", ""))
    referring_filters = parse_qs(referring_url.query)
    if "/invoices" in referring_url.path or any(
        referring_filters.get(name)
        for name in ("category", "tag", "year", "search")
    ):
        return Response(status_code=204, headers={"HX-Refresh": "true"})
    return templates.TemplateResponse(
        request=request,
        name="partials/document_row.html",
        context={
            "property": property_,
            "document": document,
            "categories": list(DocumentCategory),
            "tags": list_document_tags(session, document.id),
            "invoices_only": "/invoices" in request.headers.get("referer", ""),
        },
    )


def _document_suggestions(session: Session, user_id: int, documents: list[Document]) -> list[dict]:
    """Suggested changes of these documents (only those with something to suggest)."""
    property_ids = [item.id for item in list_user_properties(session, user_id)]
    known = doc_suggest.known_suppliers(session, property_ids)
    rows = []
    for document in documents:
        content = doc_suggest.text_for(session, document, settings.library_path, settings.fts_index_sensitive)
        changes = doc_suggest.changes(document, doc_suggest.suggest(document.display_name, content, known=known))
        if changes:
            rows.append({"document": document, "changes": changes})
    return rows


@router.get("/properties/{property_id}/documents/{document_id}/suggestions", response_class=HTMLResponse)
def document_suggestions(property_id: int, document_id: int, request: Request,
                         session: Session = Depends(get_session)):
    """Suggestions shown in the edit form, loaded when it opens (not for every row of the list)."""
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    document = _member_document(session, property_id, document_id)
    rows = _document_suggestions(session, user.id, [document])
    return templates.TemplateResponse(
        request=request, name="partials/document_suggestions.html",
        context={"property": property_, "rows": rows, "mode": "form", "suggest": doc_suggest},
    )


@router.post("/properties/{property_id}/documents/{document_id}/suggestions/apply")
async def apply_document_suggestions(property_id: int, document_id: int, request: Request,
                                     session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    document = _member_document(session, property_id, document_id)
    form = await request.form()
    wanted = set(form.getlist("field"))
    rows = _document_suggestions(session, user.id, [document])
    changes = {field: value for field, value in (rows[0]["changes"] if rows else {}).items()
               if not wanted or field in wanted}
    try:
        if changes:
            doc_suggest.apply(session, document, changes, settings.library_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Fichier introuvable.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if changes:
        log_activity(session, property_id, user.id, "document_edit",
                     f"Document modifié (suggestions) : {document.display_name}", "document", document_id)
    if request.headers.get("HX-Request"):
        return Response(status_code=204, headers={"HX-Refresh": "true"})
    return RedirectResponse(_documents_back(form, property_id), status_code=303)


@router.post("/properties/{property_id}/documents/suggestions/apply")
async def apply_all_document_suggestions(property_id: int, request: Request,
                                         session: Session = Depends(get_session)):
    """« Tout appliquer » after an upload: every suggestion of the documents just added."""
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    form = await request.form()
    try:
        ids = [int(value) for value in form.getlist("document_ids")][:MAX_UPLOAD_SUGGESTIONS]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Document invalide.") from exc
    documents = [_member_document(session, property_id, document_id) for document_id in ids]
    errors = []
    for row in _document_suggestions(session, user.id, documents):
        try:
            doc_suggest.apply(session, row["document"], row["changes"], settings.library_path)
        except (ValueError, FileNotFoundError) as exc:
            session.rollback()
            errors.append(f"{row['document'].display_name} : {exc}")
    if errors:
        raise HTTPException(status_code=400, detail=" ".join(errors))
    log_activity(session, property_id, user.id, "document_edit",
                 f"Suggestions appliquées à {len(documents)} document{s(len(documents))}", "property", property_id)
    if request.headers.get("HX-Request"):
        return Response(status_code=204, headers={"HX-Refresh": "true"})
    return RedirectResponse(_documents_back(form, property_id), status_code=303)


@router.post("/properties/{property_id}/documents/{document_id}/delete")
async def delete_document(
    property_id: int,
    document_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    document = _member_document(session, property_id, document_id)
    name = document.display_name
    delete_document_service(
        session, document, settings.data_dir, settings.library_path
    )
    log_activity(session, property_id, user.id, "document_delete",
                 f"Document supprimé : {name}", "document", document_id)
    if request.headers.get("HX-Request"):
        return Response(status_code=204, headers={"HX-Refresh": "true"})
    return RedirectResponse(_documents_back(await request.form(), property_id), status_code=303)


@router.get("/properties/{property_id}/documents/{document_id}/thumbnail")
def document_thumbnail(
    property_id: int,
    document_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    document = _member_document(session, property_id, document_id)
    if not document.mime.startswith("image/"):
        raise HTTPException(status_code=404, detail="Miniature introuvable")
    path = settings.data_dir / "thumbs" / f"{document.sha256}.jpg"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Miniature introuvable")
    from fastapi.responses import FileResponse

    return FileResponse(path, media_type="image/jpeg")


@router.get("/properties/{property_id}/applications/new", response_class=HTMLResponse)
def new_application_page(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    return _render(
        request,
        "application_new.html",
        session,
        property=property_,
        contacts=list_contacts_for_property(session, property_id, user.id),
    )


@router.post("/properties/{property_id}/applications/new")
async def create_application_route(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    form = await request.form()
    bank_name = str(form.get("bank_name", "")).strip()
    if not bank_name or len(bank_name) > 150:
        raise HTTPException(
            status_code=400,
            detail="Le nom de la banque doit contenir entre 1 et 150 caractères.",
        )
    contact_text = str(form.get("bank_contact_id", "")).strip()
    try:
        bank_contact_id = int(contact_text) if contact_text else None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Contact bancaire invalide.") from exc
    if bank_contact_id is not None and bank_contact_id not in {
        contact.id for contact in list_contacts_for_property(session, property_id, user.id)
    }:
        raise HTTPException(status_code=400, detail="Le contact doit être lié à ce bien.")
    if form.get("create_bank_contact") == "on":
        if bank_contact_id is not None:
            raise HTTPException(
                status_code=400,
                detail="Choisissez un contact bancaire existant ou créez-en un.",
            )
        try:
            bank_contact = create_contact(
                session,
                ContactKind.ORGANIZATION,
                str(form.get("new_bank_contact_name", "")).strip()
                or str(form.get("bank_name", "")),
                user.id,
                email=str(form.get("bank_email", "")),
                phone=str(form.get("bank_phone", "")),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        bank_contact_id = bank_contact.id
    try:
        application = create_application(
            session,
            property_id,
            bank_name,
            form.get("template") == "on",
            bank_contact_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if bank_contact_id is not None:
        link_contact_property(
            session, bank_contact_id, property_id, ContactRole.BANK
        )
    return RedirectResponse(f"/properties/{property_id}/applications/{application.id}", status_code=303)


def _member_application(session: Session, property_id: int, application_id: int) -> LoanApplication:
    application = session.get(LoanApplication, application_id)
    if application is None or application.property_id != property_id:
        raise HTTPException(status_code=404, detail="Demande de prêt introuvable")
    return application


@router.get("/properties/{property_id}/applications/compare", response_class=HTMLResponse)
def compare_applications_static(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    labels = {'draft':'Brouillon','submitted':'Envoyée','agreement':'Accord de principe','offer':'Offre reçue','accepted':'Acceptée','refused':'Refusée','withdrawn':'Retirée'}
    return _render(request, "application_comparison.html", session, property=property_, rows=compare(session, property_id), status_labels=labels)


@router.get("/properties/{property_id}/applications/{application_id}", response_class=HTMLResponse)
def application_page(property_id: int, application_id: int, request: Request, search: str = "", session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    application = _member_application(session, property_id, application_id)
    sections = list(session.exec(select(ApplicationSection).where(ApplicationSection.application_id == application.id).order_by(ApplicationSection.sort_order)).all())
    checklist = list(session.exec(select(ChecklistItem).where(ChecklistItem.application_id == application.id).order_by(ChecklistItem.sort_order)).all())
    links = list(session.exec(select(ApplicationDocument).where(ApplicationDocument.application_id == application.id).order_by(ApplicationDocument.sort_order)).all())
    document_ids = [link.document_id for link in links]
    documents_by_id = {document.id: document for document in session.exec(select(Document).where(Document.id.in_(document_ids), Document.trashed_at.is_(None))).all()} if document_ids else {}
    section_links = {section.id: [] for section in sections}
    done_item_ids = {link.checklist_item_id for link in links if link.checklist_item_id is not None}
    for link in links:
        document = documents_by_id.get(link.document_id)
        if document is not None:
            section_links.setdefault(link.section_id, []).append({"document": document, "link": link})
    query = select(Document).where(
        Document.property_id == property_id, Document.trashed_at.is_(None)
    )
    if search.strip():
        query = query.where(Document.display_name.ilike(f"%{search.strip()}%"))
    picker_documents = list(session.exec(query.order_by(Document.display_name).limit(100)).all())
    sensitive_count = sum(1 for document in documents_by_id.values() if document.is_sensitive)
    return _render(request, "application_detail.html", session, property=property_, application=application,
                   sections=sections, checklist=checklist, section_links=section_links,
                   progress=checklist_progress(session, application), done_item_ids=done_item_ids,
                   documents=picker_documents, search=search, sensitive_count=sensitive_count,
                   contacts=list_contacts_for_property(session, property_id, user.id))


@router.post("/properties/{property_id}/applications/{application_id}/edit")
async def edit_application(property_id: int, application_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    application = _member_application(session, property_id, application_id)
    form = await request.form()

    def euro_cents(name: str) -> int | None:
        raw = str(form.get(name, "")).strip()
        return int(Decimal(raw) * 100) if raw else None

    try:
        application.status = LoanStatus(str(form.get("status", application.status.value)))
        bank_contact_text = str(form.get("bank_contact_id", "")).strip()
        bank_contact_id = int(bank_contact_text) if bank_contact_text else None
        if bank_contact_id is not None and bank_contact_id not in {
            contact.id for contact in list_contacts_for_property(session, property_id, user.id)
        }:
            raise ValueError("Le contact bancaire doit être lié à ce bien.")
        create_bank_contact = form.get("create_bank_contact") == "on"
        if create_bank_contact and bank_contact_id is not None:
            raise ValueError("Choisissez un contact bancaire existant ou créez-en un.")
        application.notes = str(form.get("notes", "") or "") or None
        application.archived = form.get("archived") == "on"
        application.amount_cents = euro_cents("amount")
        application.monthly_payment_cents = euro_cents("monthly_payment")
        application.insurance_monthly_cents = euro_cents("insurance_monthly")
        application.fees_cents = euro_cents("fees")
        raw_rate = str(form.get("rate", "")).strip().replace(",", ".")
        application.rate_bp = int((Decimal(raw_rate) * 100).quantize(Decimal("1"))) if raw_rate else None
        raw_insurance_rate = str(form.get("insurance_rate", "")).strip().replace(",", ".")
        application.insurance_rate_mpct = (
            int((Decimal(raw_insurance_rate) * 1000).quantize(Decimal("1"))) if raw_insurance_rate else None)
        application.insurance_on_remaining = form.get("insurance_basis", "remaining") != "initial"
        raw_disbursed = str(form.get("disbursed_on", "")).strip()
        application.disbursed_on = date.fromisoformat(raw_disbursed) if raw_disbursed else None
        if any(value is not None and value < 0 for value in (
                application.fees_cents, application.rate_bp, application.insurance_rate_mpct)):
            raise ValueError("Les montants et les taux ne peuvent pas être négatifs.")
        raw_duration = str(form.get("duration_months", "")).strip()
        application.duration_months = int(raw_duration) if raw_duration else None
        raw_applied = str(form.get("applied_on", "")).strip()
        raw_decided = str(form.get("decided_on", "")).strip()
        application.applied_on = date.fromisoformat(raw_applied) if raw_applied else None
        application.decided_on = date.fromisoformat(raw_decided) if raw_decided else None
        raw_first = str(form.get("first_payment_on", "")).strip()
        application.first_payment_on = date.fromisoformat(raw_first) if raw_first else None
        if create_bank_contact:
            bank_contact = create_contact(
                session,
                ContactKind.ORGANIZATION,
                str(form.get("new_bank_contact_name", "")).strip()
                or application.bank_name,
                user.id,
                email=str(form.get("bank_email", "")),
                phone=str(form.get("bank_phone", "")),
            )
            application.bank_contact_id = bank_contact.id
        else:
            application.bank_contact_id = bank_contact_id
        session.add(application)
        session.commit()
    except InvalidOperation as exc:
        raise HTTPException(status_code=400, detail="Un montant ou un taux n’est pas un nombre valide.") from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if application.bank_contact_id is not None:
        link_contact_property(
            session,
            application.bank_contact_id,
            property_id,
            ContactRole.BANK,
        )
    return RedirectResponse(f"/properties/{property_id}/applications/{application_id}", status_code=303)


@router.post("/properties/{property_id}/applications/{application_id}/sections/create")
async def create_application_section(property_id: int, application_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    application = _member_application(session, property_id, application_id)
    form = await request.form()
    try:
        get_or_create_section(session, application, str(form.get("name", "")))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RedirectResponse(f"/properties/{property_id}/applications/{application_id}", status_code=303)


@router.post("/properties/{property_id}/applications/{application_id}/documents/attach")
async def attach_application_documents(property_id: int, application_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    application = _member_application(session, property_id, application_id)
    form = await request.form()
    section = None
    raw_section = str(form.get("section_id", "")).strip()
    if raw_section:
        section = session.get(ApplicationSection, int(raw_section))
        if section is None or section.application_id != application.id:
            raise HTTPException(status_code=400, detail="Section invalide")
    for raw_id in form.getlist("document_ids"):
        document = _member_document(session, property_id, int(raw_id))
        attach_document(session, application, document, section)
    return RedirectResponse(f"/properties/{property_id}/applications/{application_id}", status_code=303)


@router.post("/properties/{property_id}/applications/{application_id}/documents/{document_id}/detach")
def detach_application_document(property_id: int, application_id: int, document_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    application = _member_application(session, property_id, application_id)
    document = _member_document(session, property_id, document_id)
    detach_document(session, application, document)
    return RedirectResponse(f"/properties/{property_id}/applications/{application_id}", status_code=303)


@router.post("/properties/{property_id}/applications/{application_id}/documents/{document_id}/move")
async def move_application_document(property_id: int, application_id: int, document_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    application = _member_application(session, property_id, application_id)
    document = _member_document(session, property_id, document_id)
    form = await request.form()
    section = session.get(ApplicationSection, int(str(form.get("section_id", ""))))
    if section is None or section.application_id != application.id:
        raise HTTPException(status_code=400, detail="Section invalide")
    attach_document(session, application, document, section)
    return RedirectResponse(f"/properties/{property_id}/applications/{application_id}", status_code=303)


@router.post("/properties/{property_id}/applications/{application_id}/sections/{section_id}/upload")
async def upload_application_section(property_id: int, application_id: int, section_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    application = _member_application(session, property_id, application_id)
    section = session.get(ApplicationSection, section_id)
    if section is None or section.application_id != application.id:
        raise HTTPException(status_code=404, detail="Section introuvable")
    form = await request.form()
    for uploaded in form.getlist("files"):
        if not isinstance(uploaded, StarletteUploadFile) or not uploaded.filename:
            continue
        try:
            document, message = upload_document(
                session,
                property_id,
                user.id,
                uploaded.filename,
                uploaded.file,
                settings.data_dir,
                settings.max_upload_size_bytes,
                library_root=settings.library_path,
            )
            if document is None:
                raise HTTPException(status_code=409, detail=message)
            attach_document(session, application, document, section)
        finally:
            await uploaded.close()
    return RedirectResponse(f"/properties/{property_id}/applications/{application_id}", status_code=303)


@router.post("/properties/{property_id}/applications/{application_id}/checklist/{item_id}/waive")
def waive_checklist_item(property_id: int, application_id: int, item_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    application = _member_application(session, property_id, application_id)
    item = session.get(ChecklistItem, item_id)
    if item is None or item.application_id != application.id:
        raise HTTPException(status_code=404, detail="Point introuvable")
    item.waived = True
    session.add(item)
    session.commit()
    return RedirectResponse(f"/properties/{property_id}/applications/{application_id}", status_code=303)


@router.post("/properties/{property_id}/applications/{application_id}/export")
async def export_application(property_id: int, application_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    application = _member_application(session, property_id, application_id)
    form = await request.form()
    try:
        zip_path, _ = create_application_zip(
            session,
            application,
            settings.data_dir,
            form.get("include_sensitive") == "on",
            settings.library_path,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    def content():
        try:
            with zip_path.open("rb") as source:
                while chunk := source.read(CHUNK_SIZE):
                    yield chunk
        finally:
            zip_path.unlink(missing_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "-", application.bank_name).strip("-") or "demande"
    return StreamingResponse(content(), media_type="application/zip", headers={"Content-Length": str(zip_path.stat().st_size), "Content-Disposition": f"attachment; filename={safe_name}.zip"})


@router.get("/properties/{property_id}/applications/compare", response_class=HTMLResponse)
def compare_applications(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    labels = {'draft':'Brouillon','submitted':'Envoyée','agreement':'Accord de principe','offer':'Offre reçue','accepted':'Acceptée','refused':'Refusée','withdrawn':'Retirée'}
    return _render(request, "application_comparison.html", session, property=property_, rows=compare(session, property_id), status_labels=labels)


# ------------------------------------------------------------------- sharing


def _sharing_page(request, session, user, property_, error=None, status_code=200):
    members = sharing.list_members(session, property_.id)
    member_ids = {member.id for member, _ in members}
    response = _render(
        request, "sharing.html", session,
        property=property_, members=members, role_labels=sharing.ROLE_LABELS,
        my_role=sharing.member_role(session, property_.id, user.id),
        candidates=[other for other in list_users(session) if other.id not in member_ids],
        error=error,
    )
    response.status_code = status_code
    return response


def _owned_property(session: Session, property_id: int, user_id: int) -> Property:
    property_ = _member_property(session, property_id, user_id)
    if sharing.member_role(session, property_id, user_id) != MemberRole.OWNER:
        raise HTTPException(status_code=403, detail="Seul un propriétaire du bien peut le partager.")
    return property_


@router.get("/properties/{property_id}/sharing", response_class=HTMLResponse)
def sharing_page(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    return _sharing_page(request, session, user, _member_property(session, property_id, user.id))


@router.post("/properties/{property_id}/sharing")
async def sharing_set(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _owned_property(session, property_id, user.id)
    form = await request.form()
    raw_user, raw_role = str(form.get("user_id", "")), str(form.get("role", ""))
    try:
        if raw_role not in {role.value for role in MemberRole}:
            raise ValueError("Choisissez un rôle.")
        if not raw_user.isdigit():
            raise ValueError("Choisissez un utilisateur.")
        sharing.set_member(session, property_, int(raw_user), MemberRole(raw_role))
    except ValueError as exc:
        return _sharing_page(request, session, user, property_, str(exc), 400)
    log_activity(session, property_id, user.id, "sharing", "Partage du bien modifié", "property", property_id)
    return RedirectResponse(f"/properties/{property_id}/sharing", status_code=303)


@router.post("/properties/{property_id}/sharing/{member_id}/remove")
def sharing_remove(property_id: int, member_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _owned_property(session, property_id, user.id)
    try:
        sharing.remove_member(session, property_, member_id)
    except ValueError as exc:
        return _sharing_page(request, session, user, property_, str(exc), 400)
    log_activity(session, property_id, user.id, "sharing", "Partage du bien modifié", "property", property_id)
    if member_id == user.id:
        return RedirectResponse("/", status_code=303)
    return RedirectResponse(f"/properties/{property_id}/sharing", status_code=303)
