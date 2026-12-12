import json
import re
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from sqlalchemy import func
from sqlmodel import Session, select
from starlette.datastructures import UploadFile as StarletteUploadFile
from starlette.templating import Jinja2Templates

from app.config import settings
from app.db import get_session
from app.models import (
    ApplicationSection,
    Contact,
    ContactAlias,
    ContactEmail,
    ContactKind,
    ContactPhone,
    ContactProperty,
    ContactRole,
    Document,
    DocumentCategory,
    DocumentContact,
    DocumentContactSource,
    DocumentTag,
    Event,
    EventKind,
    Folder,
    ImportBatch,
    InventoryItem,
    InventoryItemPhoto,
    InventoryRoom,
    KeyInfo,
    LoanApplication,
    LoanStatus,
    MemberRole,
    Photo,
    Property,
    PropertyKind,
    PropertyMember,
    Tag,
    Tenant,
    User,
)
from app.schemas.import_v1 import ImportEnvelope, NESTED_FIELD_MODELS, SECTION_MODELS, template_dict
from app.services.contacts import add_alias, find_candidates, missing_point_rows
from app.services.json_import import (
    euros_to_cents,
    has_import_content,
    parse_import,
    percent_to_basis_points,
)
from app.services.folders import apply_template, effective_defaults
from app.services.formatting import plural, s
from app.services.library import allocate_property_directory
from app.services import inventory_import
from app.services.text import normalize
from app.services.text_index import clear_document_index
from app.services.formatting import register_filters


router = APIRouter()
APP_DIR = Path(__file__).parent.parent
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
register_filters(templates.env)
MAX_RAW_FIELD = 5 * 1024 * 1024
SECTION_NAMES = {
    "property": "Bien",
    "key_infos": "Informations pratiques",
    "tenants": "Locataires",
    "events": "Événements",
    "documents": "Documents",
    "photos": "Photos",
    "loan_applications": "Demandes de prêt",
    "contacts": "Contacts",
    "inventory": "Inventaire",
}
TABLE_MODELS = {
    "properties": Property,
    "key_infos": KeyInfo,
    "tenants": Tenant,
    "events": Event,
    "documents": Document,
    "property_members": PropertyMember,
    "photos": Photo,
    "loan_applications": LoanApplication,
    "contacts": Contact,
    "contact_aliases": ContactAlias,
    "contact_emails": ContactEmail,
    "contact_phones": ContactPhone,
    "contact_properties": ContactProperty,
    "document_contacts": DocumentContact,
    "tags": Tag,
    "document_tags": DocumentTag,
    "folders": Folder,
    "inventory_rooms": InventoryRoom,
    "inventory_items": InventoryItem,
    "inventory_item_photos": InventoryItemPhoto,
}


def _current_user(request: Request, session: Session) -> User:
    raw_id = request.cookies.get("current_user_id", "")
    user = session.get(User, int(raw_id)) if raw_id.isdigit() else None
    if user is None:
        raise HTTPException(status_code=303, headers={"Location": "/users"})
    return user


def _owner_property(session: Session, property_id: int, user_id: int) -> Property:
    membership = session.get(PropertyMember, (user_id, property_id))
    property_ = session.get(Property, property_id)
    if membership is None or membership.role != MemberRole.OWNER or property_ is None:
        raise HTTPException(status_code=404, detail="Bien introuvable")
    return property_


def _page_context(request: Request, session: Session, **values):
    return {
        "request": request,
        "users": list(session.exec(select(User).order_by(User.name)).all()),
        "current_user": _current_user(request, session),
        **values,
    }


def _jsonable(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if hasattr(value, "value"):
        return value.value
    return value


def _snapshot(record) -> dict:
    return {key: _jsonable(value) for key, value in record.model_dump().items()}


def _track(record, changes: list[dict], *, created: bool) -> None:
    identity = _record_identity(record)
    key = f"{record.__tablename__}:{identity}"
    existing = next((change for change in changes if change["key"] == key), None)
    if existing is not None:
        existing["after"] = _snapshot(record)
        return
    changes.append({
        "key": key,
        "table": record.__tablename__,
        "id": identity,
        "created": created,
        "before": None if created else _snapshot(record),
        "after": _snapshot(record),
    })


def _record_identity(record):
    primary_keys = [column.name for column in type(record).__table__.primary_key.columns]
    values = tuple(getattr(record, name) for name in primary_keys)
    return values[0] if len(values) == 1 else list(values)


def _save(session: Session, record, changes: list[dict], *, created: bool = False) -> None:
    session.add(record)
    session.flush()
    _track(record, changes, created=created)


class ChangeTracker:
    """Records created, modified and deleted rows so that an import can be undone."""

    def __init__(self, changes: list[dict]):
        self.changes = changes

    def created(self, record) -> None:
        _track(record, self.changes, created=True)

    def changed(self, record, before: dict) -> None:
        _record_mutation(record, self.changes, {key: _jsonable(value) for key, value in before.items()})

    def deleting(self, record) -> None:
        identity = _record_identity(record)
        self.changes.append({
            # Distinct key: SQLite may give the same id to a row created afterwards.
            "key": f"{record.__tablename__}:{identity}:deleted", "table": record.__tablename__,
            "id": identity, "created": False, "deleted": True,
            "before": _snapshot(record), "after": None,
        })


def apply_inventory(session: Session, property_id: int, rooms: list[dict], mode: str, policy: str,
                    changes: list[dict]) -> inventory_import.InventoryPlan:
    return inventory_import.apply(session, property_id, rooms, mode, policy, ChangeTracker(changes))


def record_batch(session: Session, user: User, property_id: int | None, scope: str, raw: str,
                 changes: list[dict], summary: str | None = None) -> ImportBatch:
    batch = ImportBatch(
        user_id=user.id, property_id=property_id, scope=scope, raw_json=raw,
        summary=summary or plural(len(changes), "changement"), changes=json.dumps(changes, ensure_ascii=False),
    )
    session.add(batch)
    return batch


def inventory_summary(result: inventory_import.InventoryPlan) -> str:
    parts = []
    if result.mode == "replace":
        parts.append(f"inventaire remplacé ({result.removed_items} objet{s(result.removed_items)} retiré{s(result.removed_items)})")
    parts.append(f"{result.added_items} objet{s(result.added_items)} ajouté{s(result.added_items)}")
    if result.updated_items:
        parts.append(f"{result.updated_items} mis à jour")
    if result.new_rooms:
        parts.append(f"{result.new_rooms} pièce{s(result.new_rooms)} créée{s(result.new_rooms)}")
    return "Inventaire : " + ", ".join(parts)


def _export_inventory(session: Session, property_id: int) -> list[dict]:
    rooms = session.exec(select(InventoryRoom).where(InventoryRoom.property_id == property_id)
                         .order_by(InventoryRoom.sort_order, InventoryRoom.id)).all()
    items = session.exec(select(InventoryItem).where(InventoryItem.property_id == property_id)
                         .order_by(InventoryItem.sort_order, InventoryItem.id)).all()
    document_ids = {item.purchase_document_id for item in items if item.purchase_document_id}
    documents = dict(session.exec(select(Document.id, Document.display_name)
                                  .where(Document.id.in_(document_ids))).all()) if document_ids else {}
    by_room: dict[int, list[dict]] = {room.id: [] for room in rooms}
    for item in items:
        by_room.setdefault(item.room_id, []).append({
            "label": item.label, "category": item.category.value, "quantity": item.quantity,
            "condition": item.condition.value, "brand_model": item.brand_model,
            "purchase_date": item.purchase_date,
            "purchase_price_eur": Decimal(item.purchase_price_cents) / 100 if item.purchase_price_cents is not None else None,
            "purchase_document": documents.get(item.purchase_document_id),
            "notes": item.notes, "active": item.is_active,
        })
    return [{"room": room.name, "items": by_room[room.id]} for room in rooms]


def _property_folder_paths(session: Session, property_id: int) -> dict[str, Folder]:
    folders = session.exec(select(Folder).where(Folder.property_id == property_id)).all()
    by_id = {folder.id: folder for folder in folders}
    paths = {}
    for folder in folders:
        names = [folder.name]
        parent_id = folder.parent_id
        while parent_id is not None and parent_id in by_id:
            parent = by_id[parent_id]
            names.append(parent.name)
            parent_id = parent.parent_id
        paths["/".join(reversed(names))] = folder
    return paths


def _document_manifest(session: Session, property_id: int, include_sensitive: bool = False) -> list[dict]:
    docs = session.exec(
        select(Document)
        .where(Document.property_id == property_id, Document.trashed_at.is_(None))
        .order_by(Document.id)
    ).all()
    paths = _property_folder_paths(session, property_id)
    folder_names = {folder.id: path for path, folder in paths.items()}
    return [
        {
            "id": doc.id,
            "display_name": doc.display_name,
            "original_name": doc.original_name,
            "folder": folder_names.get(doc.folder_id, ""),
            "category": doc.category.value,
        }
        for doc in docs
        if include_sensitive or not doc.is_sensitive
    ]


def _export_property(session: Session, property_: Property) -> dict:
    property_data = {
        "name": property_.name,
        "kind": property_.kind.value,
        "address": property_.address,
        "lot": property_.lot,
        "surface_m2": property_.surface_m2,
        "floor": property_.floor,
        "purchase_price_eur": Decimal(property_.purchase_price_cents) / 100 if property_.purchase_price_cents is not None else None,
        "purchase_date": property_.purchase_date,
        "notes": property_.notes,
    }
    key_infos = [
        {"label": row.label, "value": row.value, "source": "", "confidence": "high"}
        for row in session.exec(select(KeyInfo).where(KeyInfo.property_id == property_.id).order_by(KeyInfo.sort_order)).all()
    ]
    tenants = []
    for row in session.exec(select(Tenant).where(Tenant.property_id == property_.id).order_by(Tenant.id)).all():
        tenants.append({
            "name": row.name, "phone": row.phone, "email": row.email,
            "rent_eur": Decimal(row.rent_cents) / 100,
            "charges_eur": Decimal(row.charges_cents) / 100,
            "deposit_eur": Decimal(row.deposit_cents) / 100,
            "lease_start": row.lease_start, "lease_end": row.lease_end,
            "notice_date": row.notice_date, "notes": row.notes, "source": "", "confidence": "high",
        })
    events = [
        {"kind": row.kind.value, "date": row.date, "title": row.title, "description": row.description, "source": "", "confidence": "high"}
        for row in session.exec(select(Event).where(Event.property_id == property_.id).order_by(Event.date, Event.id)).all()
    ]
    paths = _property_folder_paths(session, property_.id)
    folder_names = {folder.id: path for path, folder in paths.items()}
    documents = []
    for doc in session.exec(select(Document).where(Document.property_id == property_.id, Document.trashed_at.is_(None)).order_by(Document.id)).all():
        if doc.is_sensitive:
            continue
        tags = session.exec(
            select(Tag.name).join(DocumentTag, DocumentTag.tag_id == Tag.id).where(DocumentTag.document_id == doc.id)
        ).all()
        documents.append({
            "match": {"document_id": doc.id, "file_name": doc.original_name},
            "display_name": doc.display_name, "category": doc.category.value,
            "folder": folder_names.get(doc.folder_id, ""), "doc_date": doc.doc_date,
            "supplier": doc.supplier,
            "amount_eur": Decimal(doc.amount_cents) / 100 if doc.amount_cents is not None else None,
            "tags": tags, "sensitive": None, "notes": doc.notes, "source": "", "confidence": "high",
        })
    photos = [
        {"match": {"photo_id": row.id, "file_name": ""}, "room": row.room, "caption": row.caption, "taken_at": row.taken_at.date() if row.taken_at else None}
        for row in session.exec(select(Photo).where(Photo.property_id == property_.id, Photo.trashed_at.is_(None)).order_by(Photo.id)).all()
    ]
    loans = [
        {
            "bank_name": row.bank_name, "status": row.status.value,
            "amount_eur": Decimal(row.amount_cents) / 100 if row.amount_cents is not None else None,
            "rate_percent": Decimal(row.rate_bp) / 100 if row.rate_bp is not None else None,
            "duration_months": row.duration_months,
            "monthly_payment_eur": Decimal(row.monthly_payment_cents) / 100 if row.monthly_payment_cents is not None else None,
            "insurance_monthly_eur": Decimal(row.insurance_monthly_cents) / 100 if row.insurance_monthly_cents is not None else None,
            "insurance_rate_percent": Decimal(row.insurance_rate_mpct) / 1000 if row.insurance_rate_mpct is not None else None,
            "insurance_basis": ("remaining" if row.insurance_on_remaining else "initial") if row.insurance_rate_mpct is not None else None,
            "fees_eur": Decimal(row.fees_cents) / 100 if row.fees_cents is not None else None,
            "applied_on": row.applied_on, "decided_on": row.decided_on,
            "disbursed_on": row.disbursed_on, "first_payment_on": row.first_payment_on, "notes": row.notes,
            "source": "", "confidence": "high",
        }
        for row in session.exec(select(LoanApplication).where(LoanApplication.property_id == property_.id).order_by(LoanApplication.id)).all()
    ]
    contact_rows = session.exec(
        select(ContactProperty, Contact).join(Contact, Contact.id == ContactProperty.contact_id).where(ContactProperty.property_id == property_.id).order_by(Contact.display_name)
    ).all()
    contacts = []
    for association, contact in contact_rows:
        aliases = session.exec(select(ContactAlias.alias).where(ContactAlias.contact_id == contact.id)).all()
        roles = session.exec(select(ContactProperty).where(ContactProperty.contact_id == contact.id, ContactProperty.property_id == property_.id)).all()
        appears = []
        linked_docs = session.exec(select(DocumentContact).where(DocumentContact.contact_id == contact.id)).all()
        for link in linked_docs:
            doc = session.get(Document, link.document_id)
            if doc and doc.property_id == property_.id and not doc.is_sensitive:
                appears.append({"file_name": doc.original_name, "document_id": doc.id, "role": link.role.value if link.role else "", "page": link.page_hint, "note": link.note or ""})
        contacts.append({
            "kind": contact.kind.value, "display_name": contact.display_name,
            "first_name": contact.first_name, "last_name": contact.last_name,
            "organization_name": contact.organization_name, "gender": contact.gender if contact.gender != "unknown" else None, "email": contact.email,
            "phone": contact.phone, "address": contact.address, "aliases": aliases,
            "roles": [{"role": role.role.value, "start_date": role.start_date, "end_date": role.end_date, "former": role.former} for role in roles],
            "appears_in": appears, "notes": contact.notes, "source": "", "confidence": "high",
        })
    return ImportEnvelope(
        schema="gestion-locative/1", property=property_data, key_infos=key_infos,
        tenants=tenants, events=events, documents=documents, photos=photos,
        loan_applications=loans, contacts=contacts, inventory=_export_inventory(session, property_.id),
    ).model_dump(mode="json", by_alias=True, exclude_none=False)


def _build_prompt(session: Session, property_: Property | None, scope: str, include_sensitive: bool) -> str:
    manifest = _document_manifest(session, property_.id, include_sensitive) if property_ else []
    folders = sorted(_property_folder_paths(session, property_.id)) if property_ else []
    banks = []
    sections = []
    contact_names = []
    if property_:
        banks = session.exec(select(LoanApplication.bank_name).where(LoanApplication.property_id == property_.id).distinct()).all()
        apps = session.exec(select(LoanApplication).where(LoanApplication.property_id == property_.id)).all()
        sections = [section.name for application in apps for section in session.exec(select(ApplicationSection).where(ApplicationSection.application_id == application.id)).all()]
        contact_names = session.exec(select(Contact.display_name).join(ContactProperty).where(ContactProperty.property_id == property_.id).distinct()).all()
    data = template_dict(scope)
    field_rules = []
    for section, model in SECTION_MODELS.items():
        if scope != "bundle" and section != scope:
            continue
        for field_name, definition in model.model_fields.items():
            if definition.description:
                field_rules.append(f"- {section}.{field_name}: {definition.description}")
        if section in NESTED_FIELD_MODELS:
            nested_name, nested_model = NESTED_FIELD_MODELS[section]
            for field_name, definition in nested_model.model_fields.items():
                if definition.description:
                    field_rules.append(f"- {section}.{nested_name}[].{field_name}: {definition.description}")
    instruction = [
        "Output ONE valid JSON object and nothing else (no Markdown, no commentary). Same keys as the template, no extra keys, null when unknown, never guess.",
        "Dates YYYY-MM-DD; amounts as decimal euros without symbols; rate as a percentage number.",
        'Fill source with "<file name>, page <n>: short quote" and confidence high|medium|low.',
        "Do NOT extract national ID numbers, IBAN or account numbers, social security numbers, passwords or card numbers.",
        "One entry per distinct person/organization, name variants in aliases, every file where they appear in appears_in.",
        "Loan applications: take amount, rate, duration, monthly payment and insurance only from offer/agreement documents.",
        "Keep text values in the language of the source (French). For folder, use only the listed paths when one fits.",
        "Inventory: one entry per room, one item per distinct object (identical objects: one item with quantity); "
        "describe only what is visible or written, condition from the observed state.",
    ]
    return "\n".join([
        "Instructions",
        *instruction,
        "",
        "Per-field rules",
        *field_rules,
        "",
        "Existing document manifest (sensitive files excluded unless explicitly included):",
        json.dumps(manifest, ensure_ascii=False, indent=2),
        "",
        "Existing folder paths:",
        json.dumps(folders, ensure_ascii=False),
        "Existing loan application banks:",
        json.dumps(banks, ensure_ascii=False),
        "Existing loan application sections:",
        json.dumps(sections, ensure_ascii=False),
        "Existing contact names:",
        json.dumps(contact_names, ensure_ascii=False),
        "",
        "Compact JSON template:",
        json.dumps(data, ensure_ascii=False, separators=(",", ":")),
    ])


def _item_label(section: str, item: dict) -> str:
    return str(item.get("name") or item.get("title") or item.get("label") or item.get("display_name") or item.get("bank_name") or item.get("match", {}).get("file_name") or section)


def _appears_document_matches(session: Session, property_id: int | None, appears: dict) -> list[Document]:
    if property_id is None:
        return []
    document_id = appears.get("document_id")
    if document_id:
        document = session.get(Document, document_id)
        return [document] if document and document.property_id == property_id else []
    file_name = appears.get("file_name")
    if not file_name:
        return []
    return list(session.exec(select(Document).where(
        Document.property_id == property_id,
        Document.original_name == file_name,
    )).all())


def _preview_differences(session: Session, section: str, item: dict, record, property_id: int | None, policy: str):
    if record is None:
        return [], False
    fields = {
        "property": {
            "name": "name", "kind": "kind", "address": "address", "lot": "lot",
            "surface_m2": "surface_m2", "floor": "floor",
            "purchase_date": "purchase_date", "notes": "notes",
        },
        "key_infos": {"label": "label", "value": "value"},
        "tenants": {
            "name": "name", "phone": "phone", "email": "email",
            "lease_start": "lease_start", "lease_end": "lease_end",
            "notice_date": "notice_date", "notes": "notes",
        },
        "events": {"kind": "kind", "date": "date", "title": "title", "description": "description"},
        "documents": {
            "display_name": "display_name", "category": "category", "doc_date": "doc_date",
            "supplier": "supplier", "notes": "notes",
        },
        "photos": {"room": "room", "caption": "caption"},
        "loan_applications": {
            "bank_name": "bank_name", "status": "status", "duration_months": "duration_months",
            "applied_on": "applied_on", "decided_on": "decided_on", "notes": "notes",
        },
        "contacts": {
            "kind": "kind", "display_name": "display_name", "first_name": "first_name",
            "last_name": "last_name", "organization_name": "organization_name", "gender": "gender",
            "email": "email", "phone": "phone", "address": "address", "notes": "notes",
        },
    }.get(section, {})
    money_fields = {
        "property": {"purchase_price_eur": ("purchase_price_cents", 100)},
        "tenants": {
            "rent_eur": ("rent_cents", 100), "charges_eur": ("charges_cents", 100),
            "deposit_eur": ("deposit_cents", 100),
        },
        "documents": {"amount_eur": ("amount_cents", 100)},
        "loan_applications": {
            "amount_eur": ("amount_cents", 100),
            "rate_percent": ("rate_bp", 100),
            "monthly_payment_eur": ("monthly_payment_cents", 100),
            "insurance_monthly_eur": ("insurance_monthly_cents", 100),
            "insurance_rate_percent": ("insurance_rate_mpct", 1000),
            "fees_eur": ("fees_cents", 100),
        },
    }.get(section, {})
    differences = []
    conflict = False

    def comparable(value):
        if isinstance(value, Enum):
            return value.value
        if isinstance(value, float):
            return Decimal(str(value))
        return value

    for field_name, model_field in fields.items():
        incoming = item.get(field_name)
        if incoming is None or incoming == "" or incoming == []:
            continue
        current = getattr(record, model_field)
        if comparable(current) == incoming:
            continue
        if _default_date(record, model_field):
            current = None
        if current is None or current == "":
            after = incoming
        else:
            after = comparable(current)
        before = comparable(current)
        if before == incoming:
            continue
        field_conflict = current not in (None, "") and policy == "fill_empty_only"
        conflict = conflict or field_conflict
        differences.append({
            "field": field_name, "before": _jsonable(before),
            "after": _jsonable(incoming), "conflict": field_conflict,
        })

    for field_name, (model_field, divisor) in money_fields.items():
        incoming = item.get(field_name)
        if incoming is None:
            continue
        current = getattr(record, model_field)
        before = Decimal(current) / divisor if current is not None else None
        if before == incoming:
            continue
        field_conflict = current is not None and policy == "fill_empty_only"
        conflict = conflict or field_conflict
        differences.append({
            "field": field_name, "before": str(before) if before is not None else None,
            "after": str(incoming), "conflict": field_conflict,
        })
    if section == "documents":
        folder = item.get("folder")
        if folder:
            current_path = next(
                (path for path, folder_record in _property_folder_paths(session, property_id).items()
                 if folder_record.id == record.folder_id),
                "",
            ) if property_id else ""
            if folder != current_path:
                field_conflict = bool(current_path) and policy == "fill_empty_only"
                conflict = conflict or field_conflict
                differences.append({
                    "field": "folder", "before": current_path, "after": folder,
                    "conflict": field_conflict,
                })
        if item.get("sensitive") is True and not record.is_sensitive:
            differences.append({"field": "sensitive", "before": False, "after": True, "conflict": False})
        existing_tags = set(session.exec(
            select(Tag.name).join(DocumentTag, DocumentTag.tag_id == Tag.id)
            .where(DocumentTag.document_id == record.id)
        ).all())
        missing_tags = [tag for tag in item.get("tags", []) if tag not in existing_tags]
        if missing_tags:
            differences.append({"field": "tags", "before": sorted(existing_tags), "after": sorted(existing_tags | set(missing_tags)), "conflict": False})
    elif section == "photos" and item.get("taken_at"):
        current = record.taken_at.date() if record.taken_at else None
        if current != item["taken_at"]:
            differences.append({"field": "taken_at", "before": current.isoformat() if current else None, "after": item["taken_at"].isoformat(), "conflict": False})
    elif section == "contacts":
        aliases = set(session.exec(select(ContactAlias.alias).where(ContactAlias.contact_id == record.id)).all())
        missing_aliases = set(item.get("aliases", [])) - aliases
        if missing_aliases:
            differences.append({"field": "aliases", "before": sorted(aliases), "after": sorted(aliases | missing_aliases), "conflict": False})
        if property_id:
            role_rows = session.exec(select(ContactProperty).where(
                    ContactProperty.contact_id == record.id,
                    ContactProperty.property_id == property_id,
                )).all()
            roles = {row.role.value: row for row in role_rows}
            for role_data in item.get("roles", []):
                current_role = roles.get(role_data["role"])
                if current_role is None:
                    differences.append({
                        "field": f"roles.{role_data['role']}", "before": None,
                        "after": {"start_date": _jsonable(role_data.get("start_date")), "end_date": _jsonable(role_data.get("end_date")),
                                  **({"former": True} if role_data.get("former") else {})},
                        "conflict": False,
                    })
                    continue
                if role_data.get("former") and not current_role.former:
                    differences.append({"field": f"roles.{role_data['role']}.former", "before": False, "after": True, "conflict": False})
                for role_field in ("start_date", "end_date"):
                    incoming = role_data.get(role_field)
                    current = getattr(current_role, role_field)
                    if incoming is None or incoming == "" or current == incoming:
                        continue
                    field_conflict = current is not None and policy == "fill_empty_only"
                    conflict = conflict or field_conflict
                    differences.append({
                        "field": f"roles.{role_data['role']}.{role_field}",
                        "before": _jsonable(current), "after": _jsonable(incoming),
                        "conflict": field_conflict,
                    })
        for appears in item.get("appears_in", []):
            documents = _appears_document_matches(session, property_id, appears)
            if len(documents) != 1:
                continue
            linked = session.exec(select(DocumentContact).where(
                DocumentContact.document_id == documents[0].id,
                DocumentContact.contact_id == record.id,
            )).first()
            if linked is None:
                differences.append({
                    "field": f"appears_in.{documents[0].original_name}",
                    "before": None, "after": appears, "conflict": False,
                })
            else:
                for source_field, target_field in (("role", "role"), ("page", "page_hint"), ("note", "note")):
                    incoming = appears.get(source_field)
                    current = getattr(linked, target_field)
                    if source_field == "role" and current is not None:
                        current = current.value
                    if incoming in (None, "") or current == incoming:
                        continue
                    field_conflict = current is not None and policy == "fill_empty_only"
                    conflict = conflict or field_conflict
                    differences.append({
                        "field": f"appears_in.{documents[0].original_name}.{source_field}",
                        "before": _jsonable(current), "after": _jsonable(incoming),
                        "conflict": field_conflict,
                    })
    if policy == "skip_existing":
        return differences, False
    return differences, conflict


def _find_matches(session: Session, section: str, item: dict, property_id: int | None, user_id: int):
    if section == "property":
        if property_id:
            return [session.get(Property, property_id)]
        name = normalize(item.get("name") or "")
        rows = session.exec(
            select(Property)
            .join(PropertyMember, PropertyMember.property_id == Property.id)
            .where(PropertyMember.user_id == user_id, PropertyMember.role == MemberRole.OWNER)
        ).all()
        return [row for row in rows if normalize(row.name) == name] if name else []
    if property_id is None:
        return []
    if section == "key_infos":
        rows = session.exec(select(KeyInfo).where(KeyInfo.property_id == property_id)).all()
        return [row for row in rows if normalize(row.label) == normalize(item.get("label") or "")]
    if section == "tenants":
        rows = session.exec(select(Tenant).where(Tenant.property_id == property_id)).all()
        direct = [row for row in rows if normalize(row.name) == normalize(item.get("name") or "") and row.lease_start == item.get("lease_start")]
        if direct:
            return direct
        contacts = find_candidates(session, item.get("name"), item.get("email"), item.get("phone"), user_id=user_id)
        contact_ids = {contact.id for contact in contacts}
        return [row for row in rows if row.contact_id in contact_ids] if len(contact_ids) == 1 else []
    if section == "events":
        rows = session.exec(select(Event).where(Event.property_id == property_id)).all()
        return [row for row in rows if row.kind.value == item.get("kind") and row.date == item.get("date") and normalize(row.title) == normalize(item.get("title") or "")]
    if section == "loan_applications":
        rows = session.exec(select(LoanApplication).where(LoanApplication.property_id == property_id)).all()
        matching = [row for row in rows if normalize(row.bank_name) == normalize(item.get("bank_name") or "")]
        if len(matching) > 1 and item.get("applied_on"):
            matching = [row for row in matching if row.applied_on == item["applied_on"]]
        return matching
    if section == "documents":
        match = item.get("match") or {}
        rows = session.exec(select(Document).where(Document.property_id == property_id, Document.trashed_at.is_(None))).all()
        if match.get("document_id"):
            return [row for row in rows if row.id == match["document_id"]]
        file_name = match.get("file_name") or ""
        if file_name:
            candidates = [row for row in rows if row.original_name == file_name]
            if candidates:
                return candidates
        display_name = item.get("display_name") or ""
        return [row for row in rows if row.display_name == display_name] if display_name else []
    if section == "photos":
        match = item.get("match") or {}
        rows = session.exec(select(Photo).where(Photo.property_id == property_id, Photo.trashed_at.is_(None))).all()
        if match.get("photo_id"):
            return [row for row in rows if row.id == match["photo_id"]]
        return []
    if section == "contacts":
        return find_candidates(session, item.get("display_name"), item.get("email"), item.get("phone"), user_id=user_id)
    return []


def _inventory_preview(session: Session, rooms: list[dict], property_id: int | None, policy: str, mode: str):
    """One row per imported room, plus one for what « replace » removes."""
    rows = []
    if property_id is None:
        result = inventory_import.InventoryPlan(mode=mode)
        for room in rooms:
            result.rooms.append({"name": room["room"], "existing": None, "unchanged": 0, "update": [],
                                 "add": [{"label": item["label"]} for item in room["items"]]})
    else:
        result = inventory_import.plan(session, property_id, rooms, mode, policy)
    if mode == "replace" and (result.removed_items or result.removed_rooms):
        rows.append({
            "key": "inventory:replace", "section": "inventory", "index": -1,
            "label": f"Inventaire actuel — {result.removed_rooms} pièce{s(result.removed_rooms)} et {result.removed_items} objet{s(result.removed_items)} "
                     f"supprimé{s(result.removed_rooms + result.removed_items)}, {result.removed_photo_links} lien{s(result.removed_photo_links)} photo retiré{s(result.removed_photo_links)}",
            "action": "delete", "confidence": "—", "source": "",
            "fields": {"pièces supprimées": result.removed_rooms, "objets supprimés": result.removed_items,
                       "liens photo retirés": result.removed_photo_links},
            "matches": [], "sensitive": False, "unknown_folder": None, "checked": False,
            "ambiguous_reference": False, "differences": [], "current": None, "informative": True,
            "note": "Supprimé si au moins une pièce importée est cochée (annulable).",
        })
    for room, planned in zip(rooms, result.rooms):
        index = room.get("__source_index", 0)
        differences = [
            {"field": f"{update['item'].label} · {name}", "before": _jsonable(old), "after": _jsonable(new),
             "conflict": False}
            for update in planned["update"] for name, (old, new) in update["changes"].items()
        ]
        if planned["existing"] is None:
            action = "create"
        elif planned["add"] or planned["update"]:
            action = "update"
        else:
            action = "unchanged"
        rows.append({
            "key": f"inventory:{index}", "section": "inventory", "index": index,
            "label": f"{planned['name']} — {len(planned['add'])} objet{s(len(planned['add']))} ajouté{s(len(planned['add']))}, "
                     f"{len(planned['update'])} mis à jour, {planned['unchanged']} inchangé{s(planned['unchanged'])}",
            "action": action, "confidence": "high", "source": "",
            "fields": json.loads(json.dumps(room, default=_jsonable)), "matches": [], "sensitive": False,
            "unknown_folder": None, "checked": action != "unchanged", "ambiguous_reference": False,
            "differences": differences, "current": {} if planned["existing"] is not None else None,
        })
    return rows


def _build_preview(session: Session, data: dict, property_id: int | None, user_id: int, policy: str,
                   inventory_mode: str = "complete"):
    preview = []
    for section, items in data.items():
        if section == "schema" or items is None:
            continue
        if section == "inventory":
            preview.extend(_inventory_preview(session, items, property_id, policy, inventory_mode))
            continue
        if section == "property":
            items = [items]
        if not isinstance(items, list):
            continue
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            source_index = item.get("__source_index", index)
            matches = _find_matches(session, section, item, property_id, user_id)
            target = matches[0] if len(matches) == 1 else None
            differences, policy_conflict = _preview_differences(
                session, section, item, target, property_id, policy
            )
            folder_unknown = None
            sensitive_match = False
            ambiguous_reference = False
            if section == "documents":
                sensitive_match = bool(target and target.is_sensitive)
                folder = item.get("folder")
                if folder and (property_id is None or folder not in _property_folder_paths(session, property_id)):
                    folder_unknown = folder
            elif section == "contacts":
                for appears in item.get("appears_in", []):
                    appeared_documents = _appears_document_matches(session, property_id, appears)
                    if len(appeared_documents) > 1:
                        ambiguous_reference = True
                    if appeared_documents and appeared_documents[0].is_sensitive:
                        sensitive_match = True
            if len(matches) > 1 or policy_conflict or ambiguous_reference:
                action = "conflict"
            elif not matches:
                action = "create"
            elif policy == "skip_existing":
                action = "skip"
            else:
                action = "update" if differences else "unchanged"
            if section in {"documents", "photos"} and not matches:
                action = "skip"
            confidence = item.get("confidence", "high")
            if not has_import_content(item):
                action = "unchanged"
            include = confidence != "low" and action not in {"skip", "conflict", "unchanged"}
            preview.append({
                "key": f"{section}:{source_index}", "section": section, "index": source_index,
                "label": _item_label(section, item), "action": action,
                "confidence": confidence, "source": item.get("source", ""),
                "fields": json.loads(json.dumps(item, default=_jsonable)),
                "matches": matches, "sensitive": sensitive_match,
                "unknown_folder": folder_unknown, "checked": include,
                "ambiguous_reference": ambiguous_reference,
                "differences": differences,
                "current": json.loads(json.dumps(_snapshot(target), default=_jsonable)) if target else None,
            })
    return preview


def _invalid_preview_rows(errors: list[str]) -> list[dict]:
    rows = []
    pattern = re.compile(r"^(property|[a-z_]+)\[(\d+)\](?:\.([^:]+))?:")
    for error in errors:
        match = pattern.match(error)
        if not match:
            continue
        section, index, field = match.groups()
        rows.append({
            "key": f"invalid:{section}:{index}:{field or len(rows)}",
            "section": section, "index": int(index),
            "label": f"{section}[{index}]" + (f".{field}" if field else ""),
            "action": "invalid", "confidence": "—", "source": "",
            "fields": {"error": error}, "matches": [], "sensitive": False,
            "unknown_folder": None, "checked": False,
        })
    return rows


def _default_date(record, field: str) -> bool:
    """A document date that is only its import date, or a contact's unknown gender, counts as not given."""
    if field == "gender":
        return getattr(record, "gender", None) == "unknown"
    return field == "doc_date" and bool(getattr(record, "date_is_default", False))


def _assign_nonempty(record, values: dict, fields: dict, policy: str, changes: list[dict]):
    before = _snapshot(record)
    for source, target in fields.items():
        value = values.get(source)
        if value is None or value == "":
            continue
        current = getattr(record, target)
        empty = current is None or current == "" or _default_date(record, target)
        if policy == "skip_existing" and not empty:
            continue
        if policy == "fill_empty_only" and not empty:
            continue
        if isinstance(current, Enum) and not isinstance(value, type(current)):
            value = type(current)(value)
        if current != value:
            setattr(record, target, value)
        if target == "doc_date" and _default_date(record, target):
            record.date_is_default = False
    if _snapshot(record) != before:
        key = f"{record.__tablename__}:{_record_identity(record)}"
        existing = next((change for change in changes if change["key"] == key), None)
        if existing is None:
            changes.append({
                "key": key, "table": record.__tablename__, "id": _record_identity(record),
                "created": False, "before": before, "after": _snapshot(record),
            })
        else:
            existing["after"] = _snapshot(record)


def _record_mutation(record, changes: list[dict], before: dict) -> None:
    key = f"{record.__tablename__}:{_record_identity(record)}"
    existing = next((change for change in changes if change["key"] == key), None)
    if existing is None:
        changes.append({
            "key": key, "table": record.__tablename__, "id": _record_identity(record),
            "created": False, "before": before, "after": _snapshot(record),
        })
    else:
        existing["after"] = _snapshot(record)


def _folder_for_import(session: Session, property_id: int, path: str, changes: list[dict]) -> Folder | None:
    if not path:
        return None
    parts = path.split("/")
    if "\\" in path or len(parts) > 4:
        raise ValueError(f"Invalid folder path: {path}")
    parent_id = None
    folder = None
    for part in parts:
        part = part.strip()
        if not part or part in {".", ".."} or len(part) > 100:
            raise ValueError(f"Invalid folder path: {path}")
        name_norm = normalize(part)
        if not name_norm:
            raise ValueError(f"Invalid folder path: {path}")
        query = select(Folder).where(Folder.property_id == property_id, Folder.name_norm == name_norm)
        query = query.where(Folder.parent_id.is_(None)) if parent_id is None else query.where(Folder.parent_id == parent_id)
        folder = session.exec(query).first()
        if folder is None:
            folder = Folder(property_id=property_id, parent_id=parent_id, name=part, name_norm=name_norm)
            _save(session, folder, changes, created=True)
        parent_id = folder.id
    return folder


def _apply_data(session: Session, data: dict, selected: set[str], property_id: int | None, user: User, policy: str, resolutions: dict[str, str] | None = None, inventory_mode: str = "complete"):
    changes: list[dict] = []
    resolutions = resolutions or {}
    property_ = session.get(Property, property_id) if property_id else None
    prop_data = data.get("property")
    if prop_data and has_import_content(prop_data) and "property:0" in selected:
        matches = _find_matches(session, "property", prop_data, property_id, user.id)
        if len(matches) > 1:
            raise ValueError("Ambiguous property match.")
        if matches:
            property_ = matches[0]
            fields = {
                "name": "name", "kind": "kind", "address": "address", "lot": "lot",
                "surface_m2": "surface_m2", "floor": "floor",
                "purchase_date": "purchase_date", "notes": "notes",
            }
            values = dict(prop_data)
            if values.get("surface_m2") is not None:
                values["surface_m2"] = float(values["surface_m2"])
            values["purchase_price_cents"] = euros_to_cents(values.pop("purchase_price_eur", None))
            fields["purchase_price_cents"] = "purchase_price_cents"
            _assign_nonempty(property_, values, fields, policy, changes)
        elif prop_data.get("name") and prop_data.get("kind") and prop_data.get("address") is not None:
            property_ = Property(
                name=prop_data["name"], kind=PropertyKind(prop_data["kind"]), address=prop_data["address"] or "",
                lot=prop_data.get("lot"), surface_m2=float(prop_data["surface_m2"]) if prop_data.get("surface_m2") is not None else None,
                floor=prop_data.get("floor"), purchase_price_cents=euros_to_cents(prop_data.get("purchase_price_eur")),
                purchase_date=prop_data.get("purchase_date"), notes=prop_data.get("notes"),
                library_dir=allocate_property_directory(
                    prop_data["name"],
                    reserved_names={d for d in session.exec(select(Property.library_dir)).all() if d},
                ),
            )
            _save(session, property_, changes, created=True)
            # Same filing folders as a property created by hand, recorded so undo removes them.
            apply_template(session, property_, commit=False,
                           on_create=lambda folder: _track(folder, changes, created=True))
            _save(session, PropertyMember(user_id=user.id, property_id=property_.id, role=MemberRole.OWNER), changes, created=True)
        else:
            raise ValueError("A new property requires name, kind and address.")

    for section, rows in data.items():
        if section in {"schema", "property", "inventory"} or not isinstance(rows, list):
            continue
        for index, item in enumerate(rows):
            source_index = item.get("__source_index", index)
            if f"{section}:{source_index}" not in selected or not has_import_content(item):
                continue
            if property_ is None and section != "contacts":
                continue
            matches = _find_matches(session, section, item, property_.id if property_ else None, user.id)
            item_key = f"{section}:{source_index}"
            if section == "contacts" and len(matches) > 1:
                resolution = resolutions.get(item_key, "skip")
                if resolution == "create":
                    matches = []
                elif resolution.startswith("merge:"):
                    candidate_id = resolution.removeprefix("merge:")
                    matches = [contact for contact in matches if str(contact.id) == candidate_id]
                    if len(matches) != 1:
                        continue
                else:
                    continue
            if len(matches) > 1:
                continue
            record = matches[0] if matches else None
            created = record is None
            if record is not None and policy == "skip_existing":
                continue
            if section == "key_infos":
                if created:
                    if not item.get("label") or not item.get("value"):
                        continue
                    record = KeyInfo(property_id=property_.id, label=item["label"], value=item["value"])
                else:
                    _assign_nonempty(record, item, {"label": "label", "value": "value"}, policy, changes)
            elif section == "tenants":
                values = {
                    "name": item.get("name"), "phone": item.get("phone"), "email": item.get("email"),
                    "rent_cents": euros_to_cents(item.get("rent_eur")),
                    "charges_cents": euros_to_cents(item.get("charges_eur")),
                    "deposit_cents": euros_to_cents(item.get("deposit_eur")),
                    "lease_start": item.get("lease_start"), "lease_end": item.get("lease_end"),
                    "notice_date": item.get("notice_date"), "notes": item.get("notes"),
                }
                contact_candidates = find_candidates(
                    session, item.get("name"), item.get("email"), item.get("phone"), user_id=user.id
                )
                if len(contact_candidates) == 1:
                    values["contact_id"] = contact_candidates[0].id
                fields = {key: key for key in values}
                if created:
                    required = ("name", "rent_cents", "charges_cents", "deposit_cents", "lease_start")
                    if any(values[key] is None or values[key] == "" for key in required):
                        continue
                    record = Tenant(property_id=property_.id, **values)
                else:
                    _assign_nonempty(record, values, fields, policy, changes)
            elif section == "events":
                values = {"kind": item.get("kind"), "date": item.get("date"), "title": item.get("title"), "description": item.get("description")}
                if created:
                    if not values["kind"] or not values["date"] or not values["title"]:
                        continue
                    record = Event(property_id=property_.id, kind=EventKind(values["kind"]), date=values["date"], title=values["title"], description=values["description"])
                else:
                    _assign_nonempty(record, values, {key: key for key in values}, policy, changes)
            elif section == "loan_applications":
                values = {
                    "bank_name": item.get("bank_name"), "status": item.get("status"),
                    "amount_cents": euros_to_cents(item.get("amount_eur")),
                    "rate_bp": percent_to_basis_points(item.get("rate_percent")),
                    "duration_months": item.get("duration_months"),
                    "monthly_payment_cents": euros_to_cents(item.get("monthly_payment_eur")),
                    "insurance_monthly_cents": euros_to_cents(item.get("insurance_monthly_eur")),
                    "insurance_rate_mpct": (int((Decimal(str(item["insurance_rate_percent"])) * 1000).quantize(Decimal("1")))
                                            if item.get("insurance_rate_percent") is not None else None),
                    "insurance_on_remaining": (item.get("insurance_basis") != "initial") if item.get("insurance_basis") else None,
                    "fees_cents": euros_to_cents(item.get("fees_eur")),
                    "applied_on": item.get("applied_on"), "decided_on": item.get("decided_on"),
                    "disbursed_on": item.get("disbursed_on"), "first_payment_on": item.get("first_payment_on"),
                    "notes": item.get("notes"),
                }
                if created:
                    if not values["bank_name"]:
                        continue
                    values["status"] = LoanStatus(values["status"]) if values["status"] else LoanStatus.DRAFT
                    if values["insurance_on_remaining"] is None:
                        values["insurance_on_remaining"] = True
                    record = LoanApplication(property_id=property_.id, **values)
                else:
                    _assign_nonempty(record, values, {key: key for key in values}, policy, changes)
            elif section == "documents":
                if record is None:
                    continue
                values = {
                    "display_name": item.get("display_name"), "category": item.get("category"),
                    "doc_date": item.get("doc_date"), "supplier": item.get("supplier"),
                    "amount_cents": euros_to_cents(item.get("amount_eur")), "notes": item.get("notes"),
                }
                _assign_nonempty(record, values, {key: key for key in values}, policy, changes)
                if item.get("sensitive") is True and not record.is_sensitive:
                    before = _snapshot(record)
                    record.is_sensitive = True
                    clear_document_index(session, record.id, status="skipped")
                    _record_mutation(record, changes, before)
                if item.get("folder"):
                    target_folder = _folder_for_import(session, property_.id, item["folder"], changes)
                    if target_folder and record.folder_id != target_folder.id and policy != "skip_existing":
                        before = _snapshot(record)
                        record.folder_id = target_folder.id
                        _record_mutation(record, changes, before)
                    if target_folder:
                        default_category, sensitive_default = effective_defaults(session, target_folder)
                        if not item.get("category") and default_category is not None:
                            before = _snapshot(record)
                            record.category = default_category
                            _record_mutation(record, changes, before)
                        if sensitive_default and not record.is_sensitive:
                            before = _snapshot(record)
                            record.is_sensitive = True
                            clear_document_index(session, record.id, status="skipped")
                            _record_mutation(record, changes, before)
                for tag_name in item.get("tags", []):
                    tag_name = tag_name.strip()
                    if not tag_name:
                        continue
                    tag = session.exec(select(Tag).where(Tag.name == tag_name)).first()
                    if tag is None:
                        tag = Tag(name=tag_name)
                        _save(session, tag, changes, created=True)
                    link = session.get(DocumentTag, (record.id, tag.id))
                    if link is None:
                        _save(session, DocumentTag(document_id=record.id, tag_id=tag.id), changes, created=True)
            elif section == "photos":
                if record is None:
                    continue
                values = {"room": item.get("room"), "caption": item.get("caption")}
                _assign_nonempty(record, values, {key: key for key in values}, policy, changes)
                taken_at = item.get("taken_at")
                if taken_at and (record.taken_at is None or policy == "overwrite"):
                    before = _snapshot(record)
                    record.taken_at = datetime.combine(taken_at, datetime.min.time())
                    _record_mutation(record, changes, before)
            elif section == "contacts":
                if record is None:
                    if not item.get("display_name"):
                        continue
                    record = Contact(
                        kind=ContactKind(item.get("kind", "person")), display_name=item["display_name"],
                        first_name=item.get("first_name"), last_name=item.get("last_name"),
                        organization_name=item.get("organization_name"), email=item.get("email"),
                        gender=item.get("gender") or "unknown",
                        phone=item.get("phone"), address=item.get("address"), notes=item.get("notes"),
                        user_id=user.id, created_by=user.id,
                    )
                else:
                    values = {key: item.get(key) for key in ("display_name", "first_name", "last_name", "organization_name", "gender", "email", "phone", "address", "notes")}
                    _assign_nonempty(record, values, {key: key for key in values}, policy, changes)
                if created:
                    _save(session, record, changes, created=True)
                # The contact page lists e-mails and phones from their own tables.
                for point in missing_point_rows(session, record):
                    _save(session, point, changes, created=True)
                for alias in item.get("aliases", []):
                    alias = alias.strip()
                    if alias:
                        existing_alias = session.exec(select(ContactAlias).where(ContactAlias.contact_id == record.id, ContactAlias.alias_norm == normalize(alias))).first()
                        if existing_alias is None:
                            alias_record = ContactAlias(contact_id=record.id, alias=alias, alias_norm=normalize(alias))
                            _save(session, alias_record, changes, created=True)
                for role_data in item.get("roles", []):
                    if property_ is None:
                        continue
                    try:
                        role = ContactRole(role_data.get("role", "other"))
                    except ValueError:
                        continue
                    exists = session.exec(select(ContactProperty).where(
                        ContactProperty.contact_id == record.id,
                        ContactProperty.property_id == property_.id,
                        ContactProperty.role == role,
                    )).first()
                    if exists is None:
                        _save(session, ContactProperty(
                            contact_id=record.id, property_id=property_.id, role=role,
                            start_date=role_data.get("start_date"), end_date=role_data.get("end_date"),
                            former=bool(role_data.get("former")),
                        ), changes, created=True)
                    elif role_data.get("former") and not exists.former:
                        # A role now marked former (« ancien syndic »); never turned back to current.
                        _assign_nonempty(exists, {"former": True}, {"former": "former"}, "overwrite", changes)
                for appears in item.get("appears_in", []):
                    if property_ is None:
                        continue
                    doc_id = appears.get("document_id")
                    document = session.get(Document, doc_id) if doc_id else None
                    if document is None and appears.get("file_name"):
                        matches_by_name = session.exec(select(Document).where(
                            Document.property_id == property_.id,
                            Document.original_name == appears["file_name"],
                        )).all()
                        document = matches_by_name[0] if len(matches_by_name) == 1 else None
                    if document is None or document.property_id != property_.id:
                        continue
                    link_exists = session.exec(select(DocumentContact).where(
                        DocumentContact.document_id == document.id,
                        DocumentContact.contact_id == record.id,
                    )).first()
                    if link_exists is None:
                        role = appears.get("role") or None
                        try:
                            role = ContactRole(role) if role else None
                        except ValueError:
                            role = None
                        _save(session, DocumentContact(
                            document_id=document.id, contact_id=record.id, role=role,
                            source=DocumentContactSource.AI_IMPORT,
                            page_hint=appears.get("page"), note=appears.get("note") or None,
                        ), changes, created=True)
            if section not in {"documents", "photos", "contacts"}:
                if created:
                    _save(session, record, changes, created=True)
                elif record is not None and not any(change["key"] == f"{record.__tablename__}:{record.id}" for change in changes):
                    # Preserve a before/after record only when fields were actually changed.
                    session.add(record)
    rooms = [room for room in data.get("inventory") or []
             if f"inventory:{room.get('__source_index', 0)}" in selected]
    if rooms:
        if property_ is None:
            raise ValueError("Choisissez le bien auquel ajouter l’inventaire.")
        apply_inventory(session, property_.id, rooms, inventory_mode, policy, changes)
    return property_, changes


def _page_data(session: Session, property_id: int | None, scope: str, user_id: int):
    properties = session.exec(
        select(Property)
        .join(PropertyMember, PropertyMember.property_id == Property.id)
        .where(PropertyMember.user_id == user_id, PropertyMember.role == MemberRole.OWNER)
        .order_by(Property.name)
    ).all()
    return {"properties": properties, "property_id": property_id, "scope": scope, "scopes": SECTION_NAMES}


def _external_reference_conflicts(session: Session, changes: list[dict]) -> list[str]:
    created = [change for change in changes if change["created"]]
    conflicts = []
    model_by_table = {model.__tablename__: model for model in set(TABLE_MODELS.values())}
    for target in created:
        target_model = model_by_table.get(target["table"])
        if target_model is None:
            continue
        target_identity = target["id"]
        target_keys = (
            target_identity if isinstance(target_identity, list) else [target_identity]
        )
        target_pk_names = [column.name for column in target_model.__table__.primary_key.columns]
        for model in model_by_table.values():
            if model.__tablename__ == "import_batches":
                continue
            for column in model.__table__.columns:
                for foreign_key in column.foreign_keys:
                    if foreign_key.column.table.name != target["table"]:
                        continue
                    target_column = foreign_key.column.name
                    if target_column not in target_pk_names:
                        continue
                    target_value = target_keys[target_pk_names.index(target_column)]
                    current_count = session.exec(
                        select(func.count()).select_from(model).where(column == target_value)
                    ).one()
                    expected_count = sum(
                        1
                        for change in changes
                        if change["table"] == model.__tablename__
                        and change["after"] is not None
                        and change["after"].get(column.name) == target_value
                    )
                    if current_count != expected_count:
                        conflicts.append(
                            f"{model.__tablename__}.{column.name} → {target['key']}"
                        )
    return conflicts


@router.get("/imports", response_class=HTMLResponse)
def import_page(request: Request, property_id: int | None = None, scope: str = "bundle", session: Session = Depends(get_session)):
    user = _current_user(request, session)
    if scope not in {"bundle", *SECTION_NAMES.keys()}:
        raise HTTPException(status_code=400, detail="Invalid import scope.")
    if property_id is not None:
        _owner_property(session, property_id, user.id)
    batches = session.exec(select(ImportBatch).where(ImportBatch.user_id == user.id).order_by(ImportBatch.created_at.desc()).limit(100)).all()
    return templates.TemplateResponse(
        request=request,
        name="imports.html",
        context=_page_context(request, session, **_page_data(session, property_id, scope, user.id), batches=batches, max_import_mb=settings.max_json_import_size_bytes // (1024 * 1024)),
    )


@router.get("/import/template")
def import_template(request: Request, scope: str = "bundle", property_id: int | None = None, prefill: int = 0, session: Session = Depends(get_session)):
    if scope not in {"bundle", *SECTION_NAMES.keys()}:
        raise HTTPException(status_code=400, detail="Invalid import scope.")
    template = template_dict(scope)
    if prefill and property_id is not None:
        user = _current_user(request, session)
        property_ = _owner_property(session, property_id, user.id)
        exported = _export_property(session, property_)
        template = exported if scope == "bundle" else {"schema": exported["schema"], scope: exported.get(scope)}
    return JSONResponse(template, headers={"Content-Disposition": f'attachment; filename="gestion-locative-{scope}-template.json"'})


@router.get("/import/schema")
def import_schema():
    return JSONResponse(ImportEnvelope.model_json_schema(by_alias=True))


@router.get("/import/ai-prompt")
def ai_prompt(request: Request, scope: str = "bundle", property_id: int | None = None, include_sensitive: int = 0, session: Session = Depends(get_session)):
    if scope not in {"bundle", *SECTION_NAMES.keys()}:
        raise HTTPException(status_code=400, detail="Invalid import scope.")
    property_ = None
    if property_id is not None:
        user = _current_user(request, session)
        property_ = _owner_property(session, property_id, user.id)
    prompt = _build_prompt(session, property_, scope, bool(include_sensitive))
    return PlainTextResponse(prompt)


@router.get("/properties/{property_id}/manifest.json")
def property_manifest(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _current_user(request, session)
    property_ = _owner_property(session, property_id, user.id)
    return JSONResponse({"documents": _document_manifest(session, property_.id)})


@router.get("/properties/{property_id}/export.json")
def property_export(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _current_user(request, session)
    property_ = _owner_property(session, property_id, user.id)
    return JSONResponse(_export_property(session, property_))


@router.post("/imports/preview", response_class=HTMLResponse)
async def import_preview(request: Request, session: Session = Depends(get_session)):
    user = _current_user(request, session)
    form = await request.form()
    scope = str(form.get("scope", "bundle"))
    if scope not in {"bundle", *SECTION_NAMES.keys()}:
        raise HTTPException(status_code=400, detail="Invalid import scope.")
    raw_text = str(form.get("raw_json", ""))
    upload = form.get("file")
    raw: bytes | str = raw_text
    if isinstance(upload, StarletteUploadFile) and upload.filename:
        if Path(upload.filename).suffix.casefold() != ".json":
            raise HTTPException(status_code=400, detail="Seuls les fichiers .json sont acceptés.")
        if upload.content_type and upload.content_type not in {
            "application/json", "text/json", "text/plain", "application/octet-stream",
        }:
            raise HTTPException(status_code=400, detail="Le type du fichier doit être JSON.")
        raw = await upload.read(settings.max_json_import_size_bytes + 1)
        await upload.close()
    if len(raw.encode("utf-8") if isinstance(raw, str) else raw) > settings.max_json_import_size_bytes:
        raise HTTPException(status_code=413, detail="Le JSON dépasse la limite configurée.")
    parsed = parse_import(raw, settings.max_json_import_size_bytes)
    errors = parsed.errors
    if scope != "bundle":
        parsed.data = {"schema": parsed.data.get("schema"), scope: parsed.data.get(scope)} if parsed.data else parsed.data
    property_id_raw = str(form.get("property_id", "")).strip()
    if property_id_raw and not property_id_raw.isdigit():
        raise HTTPException(status_code=400, detail="Invalid property ID.")
    property_id = int(property_id_raw) if property_id_raw.isdigit() else None
    if property_id is not None:
        _owner_property(session, property_id, user.id)
    policy = str(form.get("policy", "fill_empty_only"))
    if policy not in {"fill_empty_only", "overwrite", "skip_existing"}:
        errors.append("policy: invalid conflict policy")
        policy = "fill_empty_only"
    inventory_mode = str(form.get("inventory_mode", "complete"))
    if inventory_mode not in inventory_import.MODES:
        raise HTTPException(status_code=400, detail="Invalid inventory mode.")
    preview = _build_preview(session, parsed.data, property_id, user.id, policy, inventory_mode) if parsed.data else []
    for row in preview:
        if row["action"] == "conflict":
            parsed.warnings.append(f"{row['section']}[{row['index']}]: ambiguous match")
    preview.extend(_invalid_preview_rows(errors))
    return templates.TemplateResponse(
        request=request,
        name="import_preview.html",
        context=_page_context(
            request, session, preview=preview, raw_json=raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw,
            errors=errors, warnings=parsed.warnings, property_id=property_id, scope=scope,
            policy=policy, include_sensitive=bool(form.get("include_sensitive")), scopes=SECTION_NAMES,
            inventory_mode=inventory_mode, inventory_modes=inventory_import.MODES,
        ),
    )


@router.post("/imports/apply")
async def import_apply(request: Request, session: Session = Depends(get_session)):
    user = _current_user(request, session)
    form = await request.form()
    raw = str(form.get("raw_json", ""))
    if len(raw.encode("utf-8")) > settings.max_json_import_size_bytes:
        raise HTTPException(status_code=413, detail="Le JSON dépasse la limite configurée.")
    parsed = parse_import(raw, settings.max_json_import_size_bytes)
    if parsed.errors:
        raise HTTPException(status_code=422, detail=parsed.errors)
    scope = str(form.get("scope", "bundle"))
    if scope not in {"bundle", *SECTION_NAMES.keys()}:
        raise HTTPException(status_code=400, detail="Invalid import scope.")
    if scope != "bundle":
        parsed.data = {"schema": parsed.data.get("schema"), scope: parsed.data.get(scope)}
    property_id_raw = str(form.get("property_id", "")).strip()
    if property_id_raw and not property_id_raw.isdigit():
        raise HTTPException(status_code=400, detail="Invalid property ID.")
    property_id = int(property_id_raw) if property_id_raw.isdigit() else None
    if property_id is not None:
        _owner_property(session, property_id, user.id)
    policy = str(form.get("policy", "fill_empty_only"))
    if policy not in {"fill_empty_only", "overwrite", "skip_existing"}:
        raise HTTPException(status_code=400, detail="Invalid conflict policy.")
    inventory_mode = str(form.get("inventory_mode", "complete"))
    if inventory_mode not in inventory_import.MODES:
        raise HTTPException(status_code=400, detail="Invalid inventory mode.")
    selected = set(form.getlist("selected"))
    resolutions = {
        key.removeprefix("resolution_"): value
        for key, value in form.multi_items()
        if key.startswith("resolution_")
    }
    session.rollback()
    try:
        with session.begin():
            property_, changes = _apply_data(session, parsed.data, selected, property_id, user, policy,
                                             resolutions, inventory_mode)
            record_batch(session, user, property_.id if property_ else property_id, scope, raw, changes)
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception:
        session.rollback()
        raise
    return RedirectResponse("/imports?success=1", status_code=303)


@router.post("/imports/{batch_id}/undo", response_class=HTMLResponse)
async def undo_import(batch_id: int, request: Request, session: Session = Depends(get_session)):
    user = _current_user(request, session)
    batch = session.get(ImportBatch, batch_id)
    if batch is None or batch.user_id != user.id:
        raise HTTPException(status_code=404, detail="Import introuvable.")
    if batch.status == "undone":
        raise HTTPException(status_code=409, detail="Cet import est déjà annulé.")
    changes = json.loads(batch.changes)
    conflicts = []
    for change in changes:
        model = TABLE_MODELS.get(change["table"])
        if model is None:
            conflicts.append(change["key"])
            continue
        primary_keys = [column.name for column in model.__table__.primary_key.columns]
        identity = tuple(change["id"]) if len(primary_keys) > 1 else change["id"]
        record = session.get(model, identity)
        if change.get("deleted"):
            # The id may have been reused by a row this import created (undone first).
            reused = any(other["created"] and other["table"] == change["table"] and other["id"] == change["id"]
                         for other in changes)
            if record is not None and not reused:
                conflicts.append(change["key"])
        elif change["created"]:
            if record is None:
                conflicts.append(change["key"])
        elif record is None or _snapshot(record) != change["after"]:
            conflicts.append(change["key"])
    conflicts.extend(_external_reference_conflicts(session, changes))
    form = await request.form()
    if conflicts and form.get("confirm") != "yes":
        return templates.TemplateResponse(
            request=request, name="import_undo_confirm.html",
            context=_page_context(request, session, batch=batch, conflicts=conflicts),
            status_code=409,
        )
    session.rollback()
    try:
        with session.begin():
            batch = session.get(ImportBatch, batch_id)
            if batch is None or batch.user_id != user.id:
                raise HTTPException(status_code=404, detail="Import introuvable.")
            for change in reversed(changes):
                model = TABLE_MODELS.get(change["table"])
                if model is None:
                    continue
                primary_keys = [column.name for column in model.__table__.primary_key.columns]
                identity = tuple(change["id"]) if len(primary_keys) > 1 else change["id"]
                record = session.get(model, identity)
                if change.get("deleted"):
                    if record is None:
                        session.add(model.model_validate(change["before"]))
                        session.flush()
                    continue
                if record is None:
                    continue
                if change["created"]:
                    session.delete(record)
                    session.flush()
                else:
                    restored = model.model_validate(change["before"])
                    for field_name in model.model_fields:
                        if field_name != "id" and hasattr(restored, field_name):
                            setattr(record, field_name, getattr(restored, field_name))
            batch.status = "undone"
            session.add(batch)
    except Exception:
        session.rollback()
        raise
    return RedirectResponse("/imports?undone=1", status_code=303)
