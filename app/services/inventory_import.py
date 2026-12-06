"""Importing an inventory (rooms and their items) from JSON or CSV.

Used by the JSON import (section ``inventory`` of ``gestion-locative/1``) and
by the « Importer » button of a property's inventory page, which also reads
the CSV produced by « Exporter en CSV ».

Two modes, chosen by the user:
- ``complete``: rooms are matched by name; in a matched room, an item with
  the same label is updated (according to the policy), others are added.
  Nothing is removed.
- ``replace``: the current inventory of the property (rooms, items and their
  photo links) is deleted, then the imported one is created.

The apply step does not commit: the caller owns the transaction (and records
the changes so that the import can be undone).
"""

import csv
import io
import json
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlmodel import Session, select

from app.inventory_enums import (
    INVENTORY_CATEGORY_LABELS,
    INVENTORY_CONDITION_LABELS,
    InventoryCategory,
    InventoryCondition,
)
from app.models import Document, InventoryItem, InventoryItemPhoto, InventoryRoom
from app.services.text import normalize

MODES = {"complete": "Compléter l’inventaire actuel", "replace": "Remplacer l’inventaire actuel"}
POLICIES = {"fill_empty_only", "overwrite", "skip_existing"}
MAX_ROOMS = 100
MAX_ITEMS = 2000
MAX_PRICE_CENTS = 10**12
UPDATABLE = ("category", "quantity", "condition", "brand_model", "purchase_date",
             "purchase_price_cents", "purchase_document_id", "notes", "is_active")

# Accept the database values, the French labels and a few common words.
_CATEGORY_WORDS = {
    **{normalize(value.value): value for value in InventoryCategory},
    **{normalize(label): value for value, label in INVENTORY_CATEGORY_LABELS.items()},
    **{normalize(word): InventoryCategory.FURNITURE for word in ("meuble", "meubles", "mobilier")},
    **{normalize(word): InventoryCategory.APPLIANCE for word in ("electromenager", "appareil")},
    **{normalize(word): InventoryCategory.KITCHENWARE for word in ("vaisselle", "ustensiles", "cuisine")},
    **{normalize(word): InventoryCategory.TEXTILE for word in ("linge", "textiles", "rideaux")},
    **{normalize(word): InventoryCategory.DECORATION for word in ("deco", "decoration")},
    **{normalize(word): InventoryCategory.ELECTRICAL for word in ("electricite", "eclairage")},
    **{normalize(word): InventoryCategory.PLUMBING for word in ("plomberie", "sanitaire", "sanitaires")},
    **{normalize(word): InventoryCategory.HEATING_VENTILATION for word in ("chauffage", "ventilation")},
    **{normalize(word): InventoryCategory.OPENINGS for word in ("ouvertures", "menuiseries", "fenetres", "portes")},
    **{normalize(word): InventoryCategory.STRUCTURE for word in ("murs", "sols", "revetements")},
}
_CONDITION_WORDS = {
    **{normalize(value.value): value for value in InventoryCondition},
    **{normalize(label): value for value, label in INVENTORY_CONDITION_LABELS.items()},
    normalize("bon"): InventoryCondition.GOOD,
    normalize("tres bon etat"): InventoryCondition.GOOD,
    normalize("usage"): InventoryCondition.WORN,
    normalize("use"): InventoryCondition.WORN,
    normalize("usé"): InventoryCondition.WORN,
    normalize("mauvais"): InventoryCondition.POOR,
    normalize("abime"): InventoryCondition.POOR,
    normalize("casse"): InventoryCondition.BROKEN,
    normalize("hs"): InventoryCondition.BROKEN,
    normalize("manquant"): InventoryCondition.MISSING,
}
_TRUE = {"1", "oui", "yes", "true", "vrai", "actif", "x"}
_FALSE = {"0", "non", "no", "false", "faux", "inactif", ""}


def _category(value):
    if value in (None, ""):
        return None
    found = _CATEGORY_WORDS.get(normalize(str(value)))
    if found is None:
        raise ValueError(f"catégorie inconnue « {value} »")
    return found


def _condition(value):
    if value in (None, ""):
        return None
    found = _CONDITION_WORDS.get(normalize(str(value)))
    if found is None:
        raise ValueError(f"état inconnu « {value} »")
    return found


def _date(value):
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    text = str(value).strip()
    try:
        return date.fromisoformat(text)
    except ValueError:
        pass
    match = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", text)
    if match:
        try:
            return date(int(match.group(3)), int(match.group(2)), int(match.group(1)))
        except ValueError:
            pass
    raise ValueError(f"date invalide « {value} » (attendu JJ/MM/AAAA ou AAAA-MM-JJ)")


def _euros_to_cents(value) -> int | None:
    if value in (None, ""):
        return None
    text = str(value).strip().replace(" ", "").replace("\xa0", "").replace(" ", "").replace("€", "")
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"prix invalide « {value} »") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"prix invalide « {value} »")
    cents = int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if cents > MAX_PRICE_CENTS:
        raise ValueError(f"prix invalide « {value} »")
    return cents


class InventoryItemData(BaseModel):
    """One object of a room. Only label is required; empty values are ignored."""

    model_config = ConfigDict(extra="ignore")

    label: str = Field(description="Object name, for example « Réfrigérateur ».", min_length=1, max_length=200)
    category: InventoryCategory | None = Field(
        default=None,
        description="structure, openings, electrical, plumbing, heating_ventilation, furniture, appliance, "
                    "kitchenware, textile, decoration or other (French labels are accepted).",
    )
    quantity: int | None = Field(default=None, ge=0, le=100_000, description="Number of identical objects.")
    condition: InventoryCondition | None = Field(
        default=None, description="new, good, worn, poor, broken or missing (French labels are accepted).",
    )
    brand_model: str | None = Field(default=None, max_length=200, description="Brand and model.")
    purchase_date: date | None = Field(default=None, description="Purchase date (YYYY-MM-DD).")
    purchase_price_eur: Decimal | None = Field(default=None, description="Unit purchase price in decimal euros.")
    purchase_document: str | None = Field(
        default=None, max_length=300, description="Name of the receipt document already in the property, if any.",
    )
    notes: str | None = Field(default=None, max_length=5000, description="Free notes.")
    active: bool | None = Field(default=None, description="False for an object no longer in the property.")

    @field_validator("label", "brand_model", "purchase_document", "notes", mode="before")
    @classmethod
    def _strip(cls, value):
        if value is None:
            return None
        value = str(value).strip()
        return value or None

    _category = field_validator("category", mode="before")(lambda cls, value: _category(value))
    _condition = field_validator("condition", mode="before")(lambda cls, value: _condition(value))
    _date = field_validator("purchase_date", mode="before")(lambda cls, value: _date(value))

    @field_validator("purchase_price_eur", mode="before")
    @classmethod
    def _price(cls, value):
        cents = _euros_to_cents(value)
        return None if cents is None else Decimal(cents) / 100


class InventoryRoomData(BaseModel):
    model_config = ConfigDict(extra="ignore")

    room: str = Field(description="Room name, for example « Cuisine ».", min_length=1, max_length=50)
    items: list[InventoryItemData] = Field(default_factory=list, description="Objects of the room.")

    @field_validator("room", mode="before")
    @classmethod
    def _strip_room(cls, value):
        return str(value or "").strip()


def _format_error(prefix: str, error: dict) -> str:
    location = ".".join(str(part) for part in error["loc"])
    message = error["msg"].removeprefix("Value error, ")
    return f"{prefix}.{location} : {message}" if location else f"{prefix} : {message}"


def validate_rooms(raw_rooms: Any, path: str = "inventory") -> tuple[list[dict], list[str]]:
    """Validated rooms (merged by name) and readable errors."""
    if not isinstance(raw_rooms, list):
        return [], [f"{path} : une liste de pièces est attendue."]
    rooms: dict[str, dict] = {}
    errors: list[str] = []
    item_count = 0
    for index, raw in enumerate(raw_rooms):
        try:
            room = InventoryRoomData.model_validate(raw)
        except ValidationError as exc:
            errors.extend(_format_error(f"{path}[{index}]", error) for error in exc.errors())
            continue
        key = normalize(room.room)
        if not key:
            errors.append(f"{path}[{index}].room : nom de pièce vide.")
            continue
        target = rooms.setdefault(key, {"room": room.room, "items": []})
        target["items"].extend(item.model_dump() for item in room.items)
        item_count += len(room.items)
    if len(rooms) > MAX_ROOMS:
        errors.append(f"{path} : {MAX_ROOMS} pièces au maximum.")
    if item_count > MAX_ITEMS:
        errors.append(f"{path} : {MAX_ITEMS} objets au maximum.")
    return list(rooms.values()), errors


def parse_json(raw: str | bytes) -> tuple[list[dict], list[str]]:
    """Accepts a gestion-locative/1 file with an ``inventory`` section, an
    object ``{"inventory": [...]}`` or directly the list of rooms."""
    try:
        text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw.lstrip("﻿")
        data = json.loads(text, parse_float=Decimal)
    except (UnicodeDecodeError, ValueError) as exc:
        return [], [f"JSON invalide : {exc}"]
    if isinstance(data, dict):
        if "inventory" not in data:
            return [], ["Le fichier ne contient pas de section « inventory »."]
        data = data["inventory"]
    return validate_rooms(data)


_CSV_COLUMNS = {
    "room": ("piece", "room", "salle"),
    "label": ("objet", "libelle", "label", "element", "designation"),
    "category": ("categorie", "category"),
    "quantity": ("quantite", "quantity", "qte", "nombre"),
    "condition": ("etat", "condition"),
    "brand_model": ("marque / modele", "marque", "modele", "brand_model"),
    "purchase_date": ("date d'achat", "date d’achat", "purchase_date", "date"),
    "price_cents": ("prix unitaire d'achat (centimes)", "prix unitaire d’achat (centimes)"),
    "price_eur": ("prix", "prix unitaire", "prix d'achat", "prix unitaire d'achat", "prix (eur)",
                  "purchase_price_eur", "valeur"),
    "purchase_document": ("justificatif", "facture", "purchase_document"),
    "notes": ("notes", "note", "commentaire", "remarques"),
    "active": ("actif", "active", "present"),
}


def parse_csv(raw: bytes | str) -> tuple[list[dict], list[str]]:
    """CSV exported by the application (or edited in a spreadsheet): one row
    per object, columns « Pièce » and « Objet » at least."""
    try:
        text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw.lstrip("﻿")
    except UnicodeDecodeError:
        try:
            text = raw.decode("cp1252")  # saved by Excel on Windows
        except UnicodeDecodeError:
            return [], ["Le fichier CSV n’est pas lisible (encodage inconnu)."]
    first_line = text.split("\n", 1)[0]
    delimiter = ";" if first_line.count(";") >= first_line.count(",") else ","
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    header = next(reader, None)
    if not header:
        return [], ["Le fichier CSV est vide."]
    wanted = {normalize(alias): key for key, aliases in _CSV_COLUMNS.items() for alias in aliases}
    columns: dict[str, int] = {}
    for index, name in enumerate(header):
        key = wanted.get(normalize(name.strip()))
        if key and key not in columns:
            columns[key] = index
    if "room" not in columns or "label" not in columns:
        return [], ["Le CSV doit avoir au moins les colonnes « Pièce » et « Objet »."]
    rooms: list[dict] = []
    errors: list[str] = []
    by_room: dict[str, dict] = {}
    for line_number, row in enumerate(reader, start=2):
        if not any(cell.strip() for cell in row):
            continue

        def cell(key):
            index = columns.get(key)
            return row[index].strip() if index is not None and index < len(row) else ""

        try:
            if columns.get("price_cents") is not None and cell("price_cents"):
                cents = int(cell("price_cents").replace(" ", ""))
                price = Decimal(cents) / 100
            else:
                price = cell("price_eur") or None
            active_text = normalize(cell("active"))
            if active_text in _TRUE:
                active = True
            elif active_text in _FALSE:
                active = None if not active_text else False
            else:
                raise ValueError(f"valeur « Actif » invalide « {cell('active')} » (oui ou non)")
            quantity = cell("quantity")
            item = {
                "label": cell("label"), "category": cell("category") or None,
                "quantity": int(quantity) if quantity else None, "condition": cell("condition") or None,
                "brand_model": cell("brand_model") or None, "purchase_date": cell("purchase_date") or None,
                "purchase_price_eur": price, "purchase_document": cell("purchase_document") or None,
                "notes": cell("notes") or None, "active": active,
            }
        except ValueError as exc:
            errors.append(f"Ligne {line_number} : {str(exc).removeprefix('invalid literal for int() with base 10: ')}")
            continue
        room_name = cell("room")
        key = normalize(room_name)
        if key not in by_room:
            by_room[key] = {"room": room_name, "items": [], "line": line_number}
            rooms.append(by_room[key])
        by_room[key]["items"].append(item)
    validated, validation_errors = validate_rooms(
        [{"room": room["room"], "items": room["items"]} for room in rooms], path="csv")
    # Translate "csv[3].items[2]" into a line number would need a map; keep it readable.
    errors.extend(validation_errors)
    return validated, errors


# ---------------------------------------------------------------- planning


@dataclass
class InventoryPlan:
    mode: str
    rooms: list[dict] = field(default_factory=list)  # one entry per imported room
    removed_rooms: int = 0
    removed_items: int = 0
    removed_photo_links: int = 0

    @property
    def added_items(self) -> int:
        return sum(len(room["add"]) for room in self.rooms)

    @property
    def updated_items(self) -> int:
        return sum(len(room["update"]) for room in self.rooms)

    @property
    def new_rooms(self) -> int:
        return sum(1 for room in self.rooms if room["existing"] is None)

    @property
    def has_changes(self) -> bool:
        return bool(self.added_items or self.updated_items or self.new_rooms or self.removed_items
                    or self.removed_rooms)


def _documents_by_name(session: Session, property_id: int) -> dict[str, int | None]:
    """Display or original name -> document id (None when ambiguous)."""
    found: dict[str, int | None] = {}
    rows = session.exec(
        select(Document.id, Document.display_name, Document.original_name)
        .where(Document.property_id == property_id, Document.trashed_at.is_(None))
    ).all()
    for document_id, display_name, original_name in rows:
        for name in {normalize(display_name or ""), normalize(original_name or "")} - {""}:
            found[name] = document_id if name not in found else None
    return found


def _item_values(item: dict, documents: dict[str, int | None]) -> dict:
    """Database values given by the import (None = not given)."""
    price = item.get("purchase_price_eur")
    document_name = item.get("purchase_document")
    return {
        "category": item.get("category"),
        "quantity": item.get("quantity"),
        "condition": item.get("condition"),
        "brand_model": item.get("brand_model"),
        "purchase_date": item.get("purchase_date"),
        "purchase_price_cents": None if price is None else int(Decimal(price) * 100),
        "purchase_document_id": documents.get(normalize(document_name)) if document_name else None,
        "notes": item.get("notes"),
        "is_active": item.get("active"),
    }


_EMPTY_DEFAULTS = {"category": InventoryCategory.OTHER, "condition": InventoryCondition.GOOD, "quantity": 1,
                   "is_active": True}


def _changes_for(existing: InventoryItem, values: dict, policy: str) -> dict:
    changes = {}
    if policy == "skip_existing":
        return changes
    for name in UPDATABLE:
        value = values.get(name)
        if value is None:
            continue
        current = getattr(existing, name)
        if current == value:
            continue
        empty = current in (None, "") or (name in _EMPTY_DEFAULTS and current == _EMPTY_DEFAULTS[name])
        if policy == "fill_empty_only" and not empty:
            continue
        changes[name] = (current, value)
    return changes


def plan(session: Session, property_id: int, rooms: list[dict], mode: str,
         policy: str = "overwrite") -> InventoryPlan:
    """What applying ``rooms`` would do (no change is made). Three queries."""
    if mode not in MODES:
        raise ValueError("Mode d’import inconnu.")
    if policy not in POLICIES:
        raise ValueError("Règle d’import inconnue.")
    result = InventoryPlan(mode=mode)
    existing_rooms = session.exec(
        select(InventoryRoom).where(InventoryRoom.property_id == property_id)
    ).all()
    existing_items = session.exec(
        select(InventoryItem).where(InventoryItem.property_id == property_id)
        .order_by(InventoryItem.sort_order, InventoryItem.id)
    ).all()
    documents = _documents_by_name(session, property_id)
    if mode == "replace":
        result.removed_rooms = len(existing_rooms)
        result.removed_items = len(existing_items)
        if existing_items:
            result.removed_photo_links = len(session.exec(
                select(InventoryItemPhoto.id).where(
                    InventoryItemPhoto.item_id.in_([item.id for item in existing_items]))
            ).all())
        rooms_by_name: dict[str, InventoryRoom] = {}
        items_by_room: dict[int, list[InventoryItem]] = {}
    else:
        rooms_by_name = {room.name_norm: room for room in existing_rooms}
        items_by_room = {}
        for item in existing_items:
            items_by_room.setdefault(item.room_id, []).append(item)
    for room in rooms:
        target = rooms_by_name.get(normalize(room["room"]))
        available = list(items_by_room.get(target.id, [])) if target else []
        entry = {"name": room["room"], "existing": target, "add": [], "update": [], "unchanged": 0}
        for item in room["items"]:
            values = _item_values(item, documents)
            match = next((candidate for candidate in available
                          if candidate.label_norm == normalize(item["label"])), None)
            if match is None:
                entry["add"].append({"label": item["label"], "values": values})
                continue
            available.remove(match)
            changes = _changes_for(match, values, policy)
            if changes:
                entry["update"].append({"item": match, "changes": changes})
            else:
                entry["unchanged"] += 1
        result.rooms.append(entry)
    return result


# ---------------------------------------------------------------- applying


class Tracker(Protocol):
    def created(self, record) -> None: ...
    def changed(self, record, before: dict) -> None: ...
    def deleting(self, record) -> None: ...


class _NoTracker:
    def created(self, record) -> None:
        pass

    def changed(self, record, before: dict) -> None:
        pass

    def deleting(self, record) -> None:
        pass


def _snapshot(record) -> dict:
    return record.model_dump()


def apply(session: Session, property_id: int, rooms: list[dict], mode: str, policy: str = "overwrite",
          tracker: Tracker | None = None) -> InventoryPlan:
    """Apply the import inside the caller's transaction (no commit)."""
    tracker = tracker or _NoTracker()
    result = plan(session, property_id, rooms, mode, policy)
    if mode == "replace":
        items = session.exec(select(InventoryItem).where(InventoryItem.property_id == property_id)).all()
        if items:
            links = session.exec(select(InventoryItemPhoto).where(
                InventoryItemPhoto.item_id.in_([item.id for item in items]))).all()
            for link in links:
                tracker.deleting(link)
                session.delete(link)
            session.flush()
        for item in items:
            tracker.deleting(item)
            session.delete(item)
        session.flush()
        for room in session.exec(select(InventoryRoom).where(InventoryRoom.property_id == property_id)).all():
            tracker.deleting(room)
            session.delete(room)
        session.flush()
    next_room_order = (max((room.sort_order for room in session.exec(
        select(InventoryRoom).where(InventoryRoom.property_id == property_id)).all()), default=-1) + 1)
    for entry in result.rooms:
        room = entry["existing"]
        if room is None:
            name = entry["name"].strip()
            room = InventoryRoom(property_id=property_id, name=name, name_norm=normalize(name),
                                 sort_order=next_room_order)
            next_room_order += 1
            session.add(room)
            session.flush()
            tracker.created(room)
            entry["existing"] = None
        for update in entry["update"]:
            item = update["item"]
            before = _snapshot(item)
            for name, (_old, new) in update["changes"].items():
                setattr(item, name, new)
            session.add(item)
            session.flush()
            tracker.changed(item, before)
        next_order = max((item.sort_order for item in session.exec(
            select(InventoryItem).where(InventoryItem.room_id == room.id)).all()), default=-1) + 1
        for new in entry["add"]:
            values = {name: value for name, value in new["values"].items() if value is not None}
            label = new["label"].strip()
            item = InventoryItem(
                property_id=property_id, room_id=room.id, label=label, label_norm=normalize(label),
                category=values.pop("category", InventoryCategory.OTHER),
                condition=values.pop("condition", InventoryCondition.GOOD),
                quantity=values.pop("quantity", 1), sort_order=next_order, **values,
            )
            next_order += 1
            session.add(item)
            session.flush()
            tracker.created(item)
    return result


def example() -> list[dict]:
    """Small example shown in the documentation and the JSON template."""
    return [
        {"room": "Cuisine", "items": [
            {"label": "Réfrigérateur", "category": "appliance", "quantity": 1, "condition": "good",
             "brand_model": "Bosch KGN36", "purchase_date": "2023-05-12", "purchase_price_eur": "549.00",
             "purchase_document": None, "notes": None, "active": True},
            {"label": "Assiettes plates", "category": "kitchenware", "quantity": 6, "condition": "worn"},
        ]},
        {"room": "Séjour", "items": [{"label": "Canapé 3 places", "category": "furniture", "condition": "good"}]},
    ]
