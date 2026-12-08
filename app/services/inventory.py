import csv
import io
import re
import tomllib
from datetime import date
from pathlib import Path

from sqlalchemy import func
from sqlmodel import Session, select

from app.inventory_enums import InventoryCategory, InventoryCondition
from app.models import (
    Document,
    InventoryItem,
    InventoryItemPhoto,
    InventoryRoom,
    Photo,
)
from app.services.text import normalize


_TEMPLATE_PATH = Path(__file__).parent.parent / "data" / "inventory_templates.toml"


def load_templates() -> list[dict]:
    with _TEMPLATE_PATH.open("rb") as source:
        return tomllib.load(source)["rooms"]


def _validate_name(value: str, label: str, max_length: int) -> tuple[str, str]:
    name = str(value or "").strip()
    if not name or len(name) > max_length:
        raise ValueError(f"{label} obligatoire (maximum {max_length} caractères).")
    return name, normalize(name)


def _room_for_property(session: Session, property_id: int, room_id: int) -> InventoryRoom:
    room = session.exec(
        select(InventoryRoom).where(
            InventoryRoom.id == room_id,
            InventoryRoom.property_id == property_id,
        )
    ).first()
    if room is None:
        raise LookupError("Pièce introuvable")
    return room


def get_inventory(session: Session, property_id: int) -> dict:
    rooms = list(
        session.exec(
            select(InventoryRoom)
            .where(InventoryRoom.property_id == property_id)
            .order_by(InventoryRoom.sort_order, InventoryRoom.id)
        ).all()
    )
    items = list(
        session.exec(
            select(InventoryItem)
            .where(InventoryItem.property_id == property_id)
            .order_by(InventoryItem.sort_order, InventoryItem.id)
        ).all()
    )
    from app.services import photo_edits  # noqa: PLC0415

    # One query for every link: the photos of each item, in order, with their crop and drawing.
    links = session.exec(
        select(InventoryItemPhoto.item_id, InventoryItemPhoto.photo_id, InventoryItemPhoto.edits)
        .join(InventoryItem, InventoryItem.id == InventoryItemPhoto.item_id)
        .where(InventoryItem.property_id == property_id)
        .order_by(InventoryItemPhoto.item_id, InventoryItemPhoto.sort_order, InventoryItemPhoto.id)
    ).all()
    photos_by_item: dict[int, list[int]] = {}
    photo_views = {}
    for item_id, photo_id, edits in links:
        photos_by_item.setdefault(item_id, []).append(photo_id)
        if edits:
            photo_views[f"{item_id}-{photo_id}"] = photo_edits.view(edits)
    photo_counts = {item_id: len(ids) for item_id, ids in photos_by_item.items()}
    items_by_room: dict[int, list[InventoryItem]] = {room.id: [] for room in rooms}
    for item in items:
        items_by_room.setdefault(item.room_id, []).append(item)
    return {
        "rooms": rooms,
        "items": items,
        "items_by_room": items_by_room,
        "photo_counts": photo_counts,
        "photos_by_item": photos_by_item,
        "photo_views": photo_views,  # "item-photo" -> crop and drawing to show
        "totals": inventory_totals(items),
    }


def report_photos(rooms, items_by_room: dict, photos_by_item: dict, photo_views: dict) -> dict[int, list[dict]]:
    """Photos of the printed inventory, room by room: a photo shown the same way (same file, same
    crop and drawing) for several items is printed once, captioned with all of them. It goes in
    the room of its first item; the items of other rooms are named with their room."""
    by_room: dict[int, list[dict]] = {}
    seen: dict[tuple, dict] = {}
    for room in rooms:
        for item in items_by_room.get(room.id, []):
            for photo_id in photos_by_item.get(item.id, []):
                view = photo_views.get(f"{item.id}-{photo_id}")
                key = (photo_id, view["json"] if view else None)
                entry = seen.get(key)
                if entry is None:
                    entry = seen[key] = {"photo_id": photo_id, "view": view, "room_id": room.id, "items": []}
                    by_room.setdefault(room.id, []).append(entry)
                label = item.label if entry["room_id"] == room.id else f"{room.name} — {item.label}"
                if label not in entry["items"]:
                    entry["items"].append(label)
    return by_room


def inventory_totals(items: list[InventoryItem]) -> dict[str, int]:
    active_items = [item for item in items if item.is_active]
    return {
        "item_count": len(active_items),
        "total_quantity": sum(item.quantity for item in active_items),
        "total_purchase_value_cents": sum(
            (item.purchase_price_cents or 0) * item.quantity for item in active_items
        ),
    }


def create_room(
    session: Session, property_id: int, name: str, sort_order: int | None = None
) -> InventoryRoom:
    clean_name, name_norm = _validate_name(name, "Le nom de la pièce est", 50)
    if session.exec(
        select(InventoryRoom.id).where(
            InventoryRoom.property_id == property_id,
            InventoryRoom.name_norm == name_norm,
        )
    ).first():
        raise ValueError("Une pièce de ce nom existe déjà.")
    if sort_order is None:
        sort_order = session.exec(
            select(func.coalesce(func.max(InventoryRoom.sort_order), -1)).where(
                InventoryRoom.property_id == property_id
            )
        ).one() + 1
    room = InventoryRoom(
        property_id=property_id,
        name=clean_name,
        name_norm=name_norm,
        sort_order=sort_order,
    )
    session.add(room)
    session.commit()
    session.refresh(room)
    return room


def rename_room(session: Session, property_id: int, room_id: int, name: str) -> InventoryRoom:
    room = _room_for_property(session, property_id, room_id)
    clean_name, name_norm = _validate_name(name, "Le nom de la pièce est", 50)
    duplicate = session.exec(
        select(InventoryRoom.id).where(
            InventoryRoom.property_id == property_id,
            InventoryRoom.name_norm == name_norm,
            InventoryRoom.id != room_id,
        )
    ).first()
    if duplicate:
        raise ValueError("Une pièce de ce nom existe déjà.")
    room.name = clean_name
    room.name_norm = name_norm
    session.add(room)
    session.commit()
    session.refresh(room)
    return room


def reorder_room(
    session: Session, property_id: int, room_id: int, direction: str
) -> None:
    if direction not in {"up", "down"}:
        raise ValueError("Ordre de déplacement invalide.")
    rooms = list(
        session.exec(
            select(InventoryRoom)
            .where(InventoryRoom.property_id == property_id)
            .order_by(InventoryRoom.sort_order, InventoryRoom.id)
        ).all()
    )
    index = next((index for index, room in enumerate(rooms) if room.id == room_id), None)
    if index is None:
        raise LookupError("Pièce introuvable")
    target_index = index - 1 if direction == "up" else index + 1
    if 0 <= target_index < len(rooms):
        rooms[index].sort_order, rooms[target_index].sort_order = (
            rooms[target_index].sort_order,
            rooms[index].sort_order,
        )
        session.add_all((rooms[index], rooms[target_index]))
        session.commit()


def reorder_item(
    session: Session, property_id: int, item_id: int, direction: str
) -> None:
    if direction not in {"up", "down"}:
        raise ValueError("Ordre de déplacement invalide.")
    item = session.exec(
        select(InventoryItem).where(
            InventoryItem.id == item_id,
            InventoryItem.property_id == property_id,
        )
    ).first()
    if item is None:
        raise LookupError("Objet introuvable")
    items = list(
        session.exec(
            select(InventoryItem)
            .where(
                InventoryItem.property_id == property_id,
                InventoryItem.room_id == item.room_id,
            )
            .order_by(InventoryItem.sort_order, InventoryItem.id)
        ).all()
    )
    index = next(index for index, candidate in enumerate(items) if candidate.id == item_id)
    target_index = index - 1 if direction == "up" else index + 1
    if 0 <= target_index < len(items):
        items[index].sort_order, items[target_index].sort_order = (
            items[target_index].sort_order,
            items[index].sort_order,
        )
        session.add_all((items[index], items[target_index]))
        session.commit()


def delete_room(session: Session, property_id: int, room_id: int) -> None:
    room = _room_for_property(session, property_id, room_id)
    if session.exec(
        select(InventoryItem.id).where(InventoryItem.room_id == room_id).limit(1)
    ).first():
        raise ValueError("Déplacez ou supprimez les objets avant de supprimer la pièce.")
    session.delete(room)
    session.commit()


def apply_room_template(session: Session, property_id: int, room_name: str) -> InventoryRoom:
    template = next(
        (
            room
            for room in load_templates()
            if normalize(room["name"]) == normalize(room_name)
        ),
        None,
    )
    if template is None:
        raise LookupError("Modèle de pièce introuvable")
    name_norm = normalize(template["name"])
    existing = session.exec(
        select(InventoryRoom).where(
            InventoryRoom.property_id == property_id,
            InventoryRoom.name_norm == name_norm,
        )
    ).first()
    if existing is not None:
        return existing
    room = InventoryRoom(
        property_id=property_id,
        name=template["name"],
        name_norm=name_norm,
        sort_order=session.exec(
            select(func.coalesce(func.max(InventoryRoom.sort_order), -1)).where(
                InventoryRoom.property_id == property_id
            )
        ).one()
        + 1,
    )
    session.add(room)
    session.flush()
    for order, entry in enumerate(template["items"]):
        label, label_norm = _validate_name(entry["label"], "Le libellé est", 200)
        session.add(
            InventoryItem(
                property_id=property_id,
                room_id=room.id,
                label=label,
                label_norm=label_norm,
                category=InventoryCategory(entry["category"]),
                quantity=1,
                condition=InventoryCondition.GOOD,
                is_active=True,
                sort_order=order,
            )
        )
    session.commit()
    session.refresh(room)
    return room


def apply_all_templates(session: Session, property_id: int) -> list[InventoryRoom]:
    return [
        apply_room_template(session, property_id, template["name"])
        for template in load_templates()
    ]


def create_item(
    session: Session,
    property_id: int,
    room_id: int,
    label: str,
    *,
    category: InventoryCategory | str = InventoryCategory.OTHER,
    quantity: int = 1,
    condition: InventoryCondition | str = InventoryCondition.GOOD,
    sort_order: int | None = None,
) -> InventoryItem:
    room = _room_for_property(session, property_id, room_id)
    clean_label, label_norm = _validate_name(label, "Le libellé est", 200)
    try:
        category = InventoryCategory(category)
        condition = InventoryCondition(condition)
        quantity = int(quantity)
    except (ValueError, TypeError) as exc:
        raise ValueError("Catégorie, état ou quantité invalide.") from exc
    if quantity < 0:
        raise ValueError("La quantité ne peut pas être négative.")
    if sort_order is None:
        sort_order = session.exec(
            select(func.coalesce(func.max(InventoryItem.sort_order), -1)).where(
                InventoryItem.room_id == room.id
            )
        ).one() + 1
    item = InventoryItem(
        property_id=property_id,
        room_id=room.id,
        label=clean_label,
        label_norm=label_norm,
        category=category,
        quantity=quantity,
        condition=condition,
        sort_order=sort_order,
    )
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def update_item(
    session: Session, property_id: int, item_id: int, **values
) -> InventoryItem:
    item = session.exec(
        select(InventoryItem).where(
            InventoryItem.id == item_id,
            InventoryItem.property_id == property_id,
        )
    ).first()
    if item is None:
        raise LookupError("Objet introuvable")
    if "room_id" in values:
        _room_for_property(session, property_id, int(values["room_id"]))
    if "label" in values:
        item.label, item.label_norm = _validate_name(values["label"], "Le libellé est", 200)
    if "quantity" in values:
        try:
            quantity = int(values["quantity"])
        except (ValueError, TypeError) as exc:
            raise ValueError("La quantité doit être un entier positif ou nul.") from exc
        if quantity < 0:
            raise ValueError("La quantité ne peut pas être négative.")
        item.quantity = quantity
    if "category" in values:
        try:
            item.category = InventoryCategory(values["category"])
        except ValueError as exc:
            raise ValueError("Catégorie invalide.") from exc
    if "condition" in values:
        try:
            item.condition = InventoryCondition(values["condition"])
        except ValueError as exc:
            raise ValueError("État invalide.") from exc
    for field in ("brand_model", "notes"):
        if field in values:
            value = str(values[field] or "").strip() or None
            max_length = 200 if field == "brand_model" else 5000
            if value is not None and len(value) > max_length:
                raise ValueError(f"Champ trop long (maximum {max_length} caractères).")
            setattr(item, field, value)
    if "purchase_date" in values:
        raw_date = str(values["purchase_date"] or "").strip()
        try:
            item.purchase_date = date.fromisoformat(raw_date) if raw_date else None
        except ValueError as exc:
            raise ValueError("Date d’achat invalide.") from exc
    if "purchase_price_cents" in values:
        price = values["purchase_price_cents"]
        try:
            price = int(price) if price not in (None, "") else None
        except (ValueError, TypeError) as exc:
            raise ValueError("Le prix doit être exprimé en centimes.") from exc
        if price is not None and price < 0:
            raise ValueError("Le prix ne peut pas être négatif.")
        item.purchase_price_cents = price
    if "purchase_document_id" in values:
        document_id = values["purchase_document_id"]
        if document_id in (None, ""):
            item.purchase_document_id = None
        else:
            try:
                document_id = int(document_id)
            except (ValueError, TypeError) as exc:
                raise ValueError("Justificatif invalide.") from exc
            document = session.exec(
                select(Document).where(
                    Document.id == document_id,
                    Document.property_id == property_id,
                    Document.trashed_at.is_(None),
                )
            ).first()
            if document is None:
                raise LookupError("Le justificatif doit appartenir au même bien.")
            item.purchase_document_id = document_id
    for field in ("is_active", "sort_order"):
        if field in values:
            setattr(item, field, bool(values[field]) if field == "is_active" else int(values[field]))
    if "room_id" in values:
        item.room_id = int(values["room_id"])
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def move_item(
    session: Session, property_id: int, item_id: int, room_id: int
) -> InventoryItem:
    return update_item(session, property_id, item_id, room_id=room_id)


def duplicate_item(
    session: Session, property_id: int, item_id: int, room_id: int | None = None
) -> InventoryItem:
    item = session.exec(
        select(InventoryItem).where(
            InventoryItem.id == item_id,
            InventoryItem.property_id == property_id,
        )
    ).first()
    if item is None:
        raise LookupError("Objet introuvable")
    target_room_id = room_id or item.room_id
    _room_for_property(session, property_id, target_room_id)
    label, label_norm = _validate_name(f"{item.label} (copie)", "Le libellé est", 200)
    duplicate = InventoryItem(
        property_id=property_id,
        room_id=target_room_id,
        label=label,
        label_norm=label_norm,
        category=item.category,
        quantity=item.quantity,
        brand_model=item.brand_model,
        condition=item.condition,
        purchase_date=item.purchase_date,
        purchase_price_cents=item.purchase_price_cents,
        purchase_document_id=item.purchase_document_id,
        notes=item.notes,
        is_active=item.is_active,
        sort_order=session.exec(
            select(func.coalesce(func.max(InventoryItem.sort_order), -1)).where(
                InventoryItem.room_id == target_room_id
            )
        ).one()
        + 1,
    )
    session.add(duplicate)
    session.commit()
    session.refresh(duplicate)
    return duplicate


def bulk_set_condition(
    session: Session,
    property_id: int,
    item_ids: list[int],
    condition: InventoryCondition | str,
) -> int:
    try:
        condition = InventoryCondition(condition)
    except ValueError as exc:
        raise ValueError("État invalide.") from exc
    items = list(
        session.exec(
            select(InventoryItem).where(
                InventoryItem.property_id == property_id,
                InventoryItem.id.in_(item_ids),
            )
        ).all()
    ) if item_ids else []
    for item in items:
        item.condition = condition
    session.add_all(items)
    session.commit()
    return len(items)


def attach_photo(
    session: Session, property_id: int, item_id: int, photo_id: int
) -> InventoryItemPhoto:
    item = session.exec(
        select(InventoryItem).where(
            InventoryItem.id == item_id,
            InventoryItem.property_id == property_id,
        )
    ).first()
    photo = session.exec(
        select(Photo).where(Photo.id == photo_id, Photo.property_id == property_id)
    ).first()
    if item is None or photo is None:
        raise LookupError("Objet ou photo introuvable")
    existing = session.exec(
        select(InventoryItemPhoto).where(
            InventoryItemPhoto.item_id == item_id,
            InventoryItemPhoto.photo_id == photo_id,
        )
    ).first()
    if existing is not None:
        return existing
    link = InventoryItemPhoto(item_id=item_id, photo_id=photo_id)
    session.add(link)
    session.commit()
    session.refresh(link)
    return link


def set_photo_edits(session: Session, property_id: int, item_id: int, photo_id: int, raw) -> InventoryItemPhoto:
    """Crop and drawing of a photo for an item; links the photo first when it is not yet (edited
    from the gallery before being assigned). ValueError on malformed edits."""
    from app.services import photo_edits  # noqa: PLC0415

    edits = photo_edits.normalize(raw)
    link = attach_photo(session, property_id, item_id, photo_id)
    link.edits = edits
    session.add(link)
    session.commit()
    session.refresh(link)
    return link


def photo_link(session: Session, property_id: int, item_id: int, photo_id: int):
    """(item, photo, link or None) of a photo of the property for an item; LookupError."""
    item = session.exec(select(InventoryItem).where(InventoryItem.id == item_id,
                                                    InventoryItem.property_id == property_id)).first()
    photo = session.exec(select(Photo).where(Photo.id == photo_id, Photo.property_id == property_id)).first()
    if item is None or photo is None:
        raise LookupError("Objet ou photo introuvable")
    link = session.exec(select(InventoryItemPhoto).where(InventoryItemPhoto.item_id == item_id,
                                                         InventoryItemPhoto.photo_id == photo_id)).first()
    return item, photo, link


PHOTO_CHOICES_LIMIT = 300
# Gallery rooms (app.services.photos.ROOMS) and the inventory room names they cover.
GALLERY_ROOM_NAMES = {
    "kitchen": ("cuisine", "kitchenette", "coin cuisine"),
    "living_room": ("salon", "sejour", "piece a vivre", "piece principale", "salle a manger"),
    "bedroom": ("chambre",),
    "bathroom": ("salle de bain", "salle d eau", "sdb", "toilettes", "wc"),
    "outdoor": ("exterieur", "balcon", "terrasse", "jardin", "loggia", "cour"),
}


# Words that say nothing about what a photo shows.
_PHOTO_NOISE = frozenset(
    "avec dans des du et la le les pour sur une un aux au en de photo photos image img dsc pxl "
    "jpg jpeg png heic webp scan whatsapp screenshot capture".split()
)


def _words(text: str) -> set[str]:
    """Meaningful words of a label, caption or file name, singular."""
    words = set()
    for word in re.split(r"[^a-z0-9]+", normalize(text or "")):
        if len(word) < 3 or word.isdigit() or word in _PHOTO_NOISE:
            continue
        if len(word) > 3 and word[-1] in "sx":
            word = word[:-1]
        words.add(word)
    return words


def photo_score(item_words: set[str], photo: Photo) -> int:
    """How many words of the item appear in the photo's caption or file name.

    « Fourchettes » matches a photo named « fourchette.jpg »; a long word also
    matches its beginning (« réfrigérateur » and « refrigerateur_cuisine »).
    """
    photo_words = _words(f"{photo.caption or ''} {photo.original_name or ''}")
    score = 0
    for word in item_words:
        if word in photo_words or (
            len(word) >= 5 and any(
                len(other) >= 5 and (other.startswith(word) or word.startswith(other))
                for other in photo_words
            )
        ):
            score += 1
    return score


def photo_in_room(photo_room: str, room_name: str) -> bool:
    """Whether a gallery photo was taken in an inventory room.

    A photo added from the inventory carries the room's name; one added to the
    gallery carries a gallery room (kitchen, bedroom…), matched with the usual
    names (« Séjour » for the living room, « Chambre 2 » for a bedroom…).
    """
    room = normalize(room_name).replace("'", " ")
    if not room or not photo_room:
        return False
    if normalize(photo_room) == room:
        return True
    return any(
        room == name or room.startswith(name + " ")
        for name in GALLERY_ROOM_NAMES.get(photo_room, ())
    )


def photo_choices(session: Session, property_id: int, item_id: int) -> dict:
    """The gallery photos offered for an item: suggested ones, then its room's.

    Returns the item, its room, the ids already linked, the photos whose caption
    or file name holds a word of the item (best match first), the other photos
    taken in the item's room and the rest grouped by room (most recent first).
    Four queries whatever the size of the gallery.
    """
    item = session.exec(
        select(InventoryItem).where(
            InventoryItem.id == item_id, InventoryItem.property_id == property_id
        )
    ).first()
    if item is None:
        raise LookupError("Objet introuvable")
    room = session.get(InventoryRoom, item.room_id)
    linked = list(
        session.exec(
            select(InventoryItemPhoto.photo_id).where(InventoryItemPhoto.item_id == item_id)
        ).all()
    )
    photos = session.exec(
        select(Photo)
        .where(Photo.property_id == property_id, Photo.trashed_at.is_(None))
        .order_by(Photo.id.desc())
        .limit(PHOTO_CHOICES_LIMIT)
    ).all()
    from app.services.photos import ROOMS

    room_name = room.name if room is not None else ""
    item_words = _words(f"{item.label} {item.brand_model or ''}")
    scored = [(photo_score(item_words, photo), photo) for photo in photos]
    suggested = [
        photo
        for score, photo in sorted(
            (pair for pair in scored if pair[0]),
            key=lambda pair: (-pair[0], not photo_in_room(pair[1].room, room_name), -pair[1].id),
        )
    ]
    suggested_ids = {photo.id for photo in suggested}
    same_room = []
    others: dict[str, list[Photo]] = {}
    for photo in photos:
        if photo.id in suggested_ids:
            continue
        if photo_in_room(photo.room, room_name):
            same_room.append(photo)
        else:
            others.setdefault(ROOMS.get(photo.room, photo.room or "Sans pièce"), []).append(photo)
    return {
        "item": item,
        "room": room,
        "linked": set(linked),
        "suggested": suggested,
        "same_room": same_room,
        "other_rooms": sorted(others.items(), key=lambda pair: normalize(pair[0])),
        "other_count": len(photos) - len(same_room) - len(suggested),
    }


def set_item_photos(
    session: Session, property_id: int, item_id: int, photo_ids: list[int]
) -> tuple[int, int]:
    """Make the item's photos exactly the ones chosen; returns (added, removed)."""
    item = session.exec(
        select(InventoryItem).where(
            InventoryItem.id == item_id, InventoryItem.property_id == property_id
        )
    ).first()
    if item is None:
        raise LookupError("Objet introuvable")
    wanted = set(photo_ids)
    valid = set(
        session.exec(
            select(Photo.id).where(Photo.property_id == property_id, Photo.id.in_(wanted))
        ).all()
    ) if wanted else set()
    if wanted - valid:
        raise LookupError("Photo introuvable")
    links = session.exec(
        select(InventoryItemPhoto).where(InventoryItemPhoto.item_id == item_id)
    ).all()
    current = {link.photo_id for link in links}
    for link in links:
        if link.photo_id not in wanted:
            session.delete(link)
    for photo_id in sorted(wanted - current):
        session.add(InventoryItemPhoto(item_id=item_id, photo_id=photo_id))
    session.commit()
    return len(wanted - current), len(current - wanted)


def detach_photo(session: Session, property_id: int, item_id: int, photo_id: int) -> None:
    link = session.exec(
        select(InventoryItemPhoto)
        .join(InventoryItem, InventoryItem.id == InventoryItemPhoto.item_id)
        .where(
            InventoryItemPhoto.item_id == item_id,
            InventoryItemPhoto.photo_id == photo_id,
            InventoryItem.property_id == property_id,
        )
    ).first()
    if link is not None:
        session.delete(link)
        session.commit()


def link_purchase_document(
    session: Session, property_id: int, item_id: int, document_id: int
) -> InventoryItem:
    document = session.exec(
        select(Document).where(
            Document.id == document_id,
            Document.property_id == property_id,
            Document.trashed_at.is_(None),
        )
    ).first()
    if document is None:
        raise LookupError("Le justificatif doit appartenir au même bien.")
    return update_item(session, property_id, item_id, purchase_document_id=document_id)


def unlink_purchase_document(
    session: Session, property_id: int, item_id: int
) -> InventoryItem:
    return update_item(session, property_id, item_id, purchase_document_id=None)


def delete_item(session: Session, property_id: int, item_id: int) -> None:
    item = session.exec(
        select(InventoryItem).where(
            InventoryItem.id == item_id,
            InventoryItem.property_id == property_id,
        )
    ).first()
    if item is None:
        raise LookupError("Objet introuvable")
    session.delete(item)
    session.commit()


def export_inventory_csv(session: Session, property_id: int) -> bytes:
    inventory = get_inventory(session, property_id)
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=";")
    writer.writerow(
        [
            "Pièce",
            "Objet",
            "Catégorie",
            "Quantité",
            "État",
            "Marque / modèle",
            "Date d’achat",
            "Prix unitaire d’achat (centimes)",
            "Justificatif",
            "Notes",
            "Actif",
        ]
    )
    rooms_by_id = {room.id: room.name for room in inventory["rooms"]}
    document_ids = {
        item.purchase_document_id
        for item in inventory["items"]
        if item.purchase_document_id is not None
    }
    documents = {
        document.id: document.display_name
        for document in session.exec(
            select(Document).where(
                Document.property_id == property_id,
                Document.id.in_(document_ids),
            )
        ).all()
    } if document_ids else {}
    for item in inventory["items"]:
        writer.writerow(
            [
                rooms_by_id.get(item.room_id, ""),
                item.label,
                item.category.value,
                item.quantity,
                item.condition.value,
                item.brand_model or "",
                item.purchase_date.isoformat() if item.purchase_date else "",
                item.purchase_price_cents if item.purchase_price_cents is not None else "",
                documents.get(item.purchase_document_id, "") if item.purchase_document_id else "",
                item.notes or "",
                "oui" if item.is_active else "non",
            ]
        )
    return ("\ufeff" + output.getvalue()).encode("utf-8")
