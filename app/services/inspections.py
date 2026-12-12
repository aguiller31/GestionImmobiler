from datetime import date, datetime

from app.timeutil import utcnow
from decimal import Decimal

from sqlmodel import Session, select

from app.inventory_enums import InventoryCategory, InventoryCondition
from app.models import (
    Document,
    Inspection,
    InspectionIssue,
    InspectionIssueResponsibility,
    InspectionIssueStatus,
    InspectionItem,
    InspectionKind,
    InspectionMeter,
    InspectionPhoto,
    InspectionRoom,
    InspectionStatus,
    InventoryItem,
    InventoryItemPhoto,
    InventoryRoom,
    Photo,
    Property,
    Tenant,
)
from app.services.text import normalize


_UNSET = object()

CONDITION_RANK = {
    InventoryCondition.NEW: 0,
    InventoryCondition.GOOD: 1,
    InventoryCondition.WORN: 2,
    InventoryCondition.POOR: 3,
    InventoryCondition.BROKEN: 4,
    InventoryCondition.MISSING: 5,
}


def _inspection(session: Session, inspection_id: int) -> Inspection:
    inspection = session.get(Inspection, inspection_id)
    if inspection is None:
        raise LookupError("État des lieux introuvable.")
    return inspection


def _draft(inspection: Inspection) -> None:
    if inspection.status != InspectionStatus.DRAFT:
        raise ValueError("Cet état des lieux est finalisé et verrouillé.")


def _validate_tenant(session: Session, property_id: int, tenant_id: int | None):
    if tenant_id is None:
        return None
    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.property_id != property_id:
        raise ValueError("Locataire introuvable pour ce bien.")
    return tenant


def create_entry(
    session: Session,
    property_id: int,
    tenant_id: int | None,
    inspection_date: date,
    created_by: int | None = None,
) -> Inspection:
    _validate_tenant(session, property_id, tenant_id)
    inventory_rooms = list(
        session.exec(
            select(InventoryRoom)
            .where(InventoryRoom.property_id == property_id)
            .order_by(InventoryRoom.sort_order, InventoryRoom.id)
        ).all()
    )
    inventory_items = list(
        session.exec(
            select(InventoryItem)
            .where(
                InventoryItem.property_id == property_id,
                InventoryItem.is_active.is_(True),
            )
            .order_by(InventoryItem.sort_order, InventoryItem.id)
        ).all()
    )
    property_ = session.get(Property, property_id)
    if property_ is None:
        raise LookupError("Bien introuvable.")
    inspection = Inspection(
        property_id=property_id,
        tenant_id=tenant_id,
        kind=InspectionKind.ENTRY,
        inspection_date=inspection_date,
        is_furnished=bool(property_.is_furnished),
        created_by=created_by,
    )
    session.add(inspection)
    session.flush()
    inspection_rooms: dict[int, InspectionRoom] = {}
    for room in inventory_rooms:
        snapshot = InspectionRoom(
            inspection_id=inspection.id,
            name=room.name,
            name_norm=room.name_norm,
            sort_order=room.sort_order,
        )
        session.add(snapshot)
        inspection_rooms[room.id] = snapshot
    session.flush()
    for item in inventory_items:
        room = inspection_rooms.get(item.room_id)
        if room is None:
            continue
        session.add(
            InspectionItem(
                inspection_id=inspection.id,
                room_id=room.id,
                inventory_item_id=item.id,
                label=item.label,
                category=item.category,
                quantity=item.quantity,
                condition=item.condition,
                checked=False,
                sort_order=item.sort_order,
            )
        )
    session.commit()
    session.refresh(inspection)
    return inspection


def create_exit(
    session: Session, entry_id: int, created_by: int | None = None
) -> Inspection:
    entry = _inspection(session, entry_id)
    if entry.kind != InspectionKind.ENTRY:
        raise ValueError("L’état des lieux de référence doit être un état d’entrée.")
    inspection = Inspection(
        property_id=entry.property_id,
        tenant_id=entry.tenant_id,
        kind=InspectionKind.EXIT,
        inspection_date=date.today(),
        is_furnished=entry.is_furnished,
        linked_entry_id=entry.id,
        created_by=created_by,
    )
    session.add(inspection)
    session.flush()
    entry_rooms = list(
        session.exec(
            select(InspectionRoom)
            .where(InspectionRoom.inspection_id == entry.id)
            .order_by(InspectionRoom.sort_order, InspectionRoom.id)
        ).all()
    )
    entry_items = list(
        session.exec(
            select(InspectionItem)
            .where(InspectionItem.inspection_id == entry.id)
            .order_by(InspectionItem.sort_order, InspectionItem.id)
        ).all()
    )
    rooms_by_id: dict[int, InspectionRoom] = {}
    for entry_room in entry_rooms:
        room = InspectionRoom(
            inspection_id=inspection.id,
            name=entry_room.name,
            name_norm=entry_room.name_norm,
            sort_order=entry_room.sort_order,
        )
        session.add(room)
        rooms_by_id[entry_room.id] = room
    session.flush()
    for item in entry_items:
        room = rooms_by_id[item.room_id]
        session.add(
            InspectionItem(
                inspection_id=inspection.id,
                room_id=room.id,
                reference_item_id=item.id,
                label=item.label,
                category=item.category,
                quantity=item.quantity,
                condition=None,
                checked=False,
                sort_order=item.sort_order,
            )
        )
    session.commit()
    session.refresh(inspection)
    return inspection


def create_legacy(
    session: Session,
    property_id: int,
    tenant_id: int | None,
    kind: InspectionKind | str,
    inspection_date: date,
    document_id: int,
    created_by: int | None = None,
) -> Inspection:
    try:
        kind = InspectionKind(kind)
    except ValueError as exc:
        raise ValueError("Type d’état des lieux invalide.") from exc
    if session.get(Property, property_id) is None:
        raise LookupError("Bien introuvable.")
    _validate_tenant(session, property_id, tenant_id)
    document = session.get(Document, document_id)
    if (
        document is None
        or document.property_id != property_id
        or document.trashed_at is not None
    ):
        raise ValueError("Document introuvable pour ce bien.")
    if document.mime != "application/pdf":
        raise ValueError("Le document associé doit être un PDF.")
    inspection = Inspection(
        property_id=property_id,
        tenant_id=tenant_id,
        kind=kind,
        inspection_date=inspection_date,
        source_document_id=document_id,
        created_by=created_by,
    )
    session.add(inspection)
    session.commit()
    session.refresh(inspection)
    return inspection


def compare(session: Session, exit_id: int) -> list[dict]:
    exit_inspection = _inspection(session, exit_id)
    if exit_inspection.kind != InspectionKind.EXIT or exit_inspection.linked_entry_id is None:
        raise ValueError("Cet état des lieux de sortie n’a pas d’état d’entrée associé.")
    entry_rooms = list(
        session.exec(
            select(InspectionRoom).where(
                InspectionRoom.inspection_id == exit_inspection.linked_entry_id
            )
        ).all()
    )
    exit_rooms = list(
        session.exec(
            select(InspectionRoom).where(InspectionRoom.inspection_id == exit_id)
        ).all()
    )
    entry_items = list(
        session.exec(
            select(InspectionItem).where(
                InspectionItem.inspection_id == exit_inspection.linked_entry_id
            )
        ).all()
    )
    exit_items = list(
        session.exec(
            select(InspectionItem).where(InspectionItem.inspection_id == exit_id)
        ).all()
    )
    entry_room_names = {room.id: room.name for room in entry_rooms}
    exit_room_names = {room.id: room.name for room in exit_rooms}
    entry_by_id = {item.id: item for item in entry_items}
    entry_room_by_norm = {normalize(room.name): room.name for room in entry_rooms}
    rows = []
    for item in exit_items:
        reference = entry_by_id.get(item.reference_item_id)
        room_name = exit_room_names[item.room_id]
        if reference is None:
            status = "added"
        elif not item.checked:
            status = "unchecked"
        elif item.quantity < reference.quantity or item.condition == InventoryCondition.MISSING:
            status = "missing"
        elif item.condition is None:
            status = "missing"
        elif reference.condition is not None and CONDITION_RANK[item.condition] > CONDITION_RANK[reference.condition]:
            status = "degraded"
        elif reference.condition is not None and CONDITION_RANK[item.condition] < CONDITION_RANK[reference.condition]:
            status = "improved"
        else:
            status = "identical"
        rows.append(
            {
                "room": room_name,
                "entry_room": (
                    entry_room_names.get(reference.room_id)
                    if reference is not None
                    else entry_room_by_norm.get(normalize(room_name))
                ),
                "item": item,
                "entry_item": reference,
                "status": status,
            }
        )
    return rows


def finalize(
    session: Session, inspection_id: int, ignore_unchecked: bool = False
) -> Inspection:
    inspection = _inspection(session, inspection_id)
    _draft(inspection)
    unchecked = session.exec(
        select(InspectionItem.id).where(
            InspectionItem.inspection_id == inspection_id,
            InspectionItem.checked.is_(False),
        ).limit(1)
    ).first()
    if unchecked is not None and not ignore_unchecked:
        raise ValueError("Vérifiez tous les éléments ou confirmez l’ignorance des éléments non vérifiés.")
    inspection.status = InspectionStatus.FINALIZED
    inspection.finalized_at = utcnow()
    session.add(inspection)
    session.commit()
    session.refresh(inspection)
    return inspection


def reopen(
    session: Session, inspection_id: int, confirmed: bool = False
) -> Inspection:
    inspection = _inspection(session, inspection_id)
    if inspection.status != InspectionStatus.FINALIZED:
        raise ValueError("Cet état des lieux n’est pas finalisé.")
    if not confirmed:
        raise ValueError("La réouverture doit être explicitement confirmée.")
    inspection.status = InspectionStatus.DRAFT
    inspection.finalized_at = None
    session.add(inspection)
    session.commit()
    session.refresh(inspection)
    return inspection


def update_item(
    session: Session,
    inspection_id: int,
    item_id: int,
    *,
    condition: InventoryCondition | str | None | object = _UNSET,
    quantity: int | None = None,
    comment: str | None = None,
    checked: bool | None = None,
) -> InspectionItem:
    inspection = _inspection(session, inspection_id)
    _draft(inspection)
    item = session.get(InspectionItem, item_id)
    if item is None or item.inspection_id != inspection_id:
        raise LookupError("Élément introuvable.")
    if condition is not _UNSET:
        if condition is None:
            item.condition = None
        else:
            try:
                item.condition = InventoryCondition(condition)
            except ValueError as exc:
                raise ValueError("État de conservation invalide.") from exc
    if quantity is not None:
        if isinstance(quantity, bool) or quantity < 0 or quantity > 1_000_000:
            raise ValueError("La quantité doit être un entier positif.")
        item.quantity = quantity
    if comment is not None:
        if len(comment) > 3000:
            raise ValueError("Le commentaire est trop long.")
        item.comment = comment.strip() or None
    if checked is not None:
        item.checked = checked
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def add_item(
    session: Session,
    inspection_id: int,
    room_id: int,
    label: str,
    category: InventoryCategory | str = InventoryCategory.OTHER,
    quantity: int = 1,
) -> InspectionItem:
    inspection = _inspection(session, inspection_id)
    _draft(inspection)
    room = session.get(InspectionRoom, room_id)
    if room is None or room.inspection_id != inspection_id:
        raise LookupError("Pièce introuvable.")
    label = label.strip()
    if not label or len(label) > 200:
        raise ValueError("Le nom de l’élément doit contenir 1 à 200 caractères.")
    try:
        category = InventoryCategory(category)
    except ValueError as exc:
        raise ValueError("Catégorie invalide.") from exc
    if isinstance(quantity, bool) or quantity < 0 or quantity > 1_000_000:
        raise ValueError("La quantité doit être un entier positif.")
    item = InspectionItem(
        inspection_id=inspection_id,
        room_id=room_id,
        label=label,
        category=category,
        quantity=quantity,
        checked=False,
        sort_order=1 + (session.exec(
            select(InspectionItem.sort_order)
            .where(InspectionItem.room_id == room_id)
            .order_by(InspectionItem.sort_order.desc())
            .limit(1)
        ).first() or 0),
    )
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def update_room(
    session: Session,
    inspection_id: int,
    room_id: int,
    *,
    general_condition: InventoryCondition | str | None | object = _UNSET,
    notes: str | None = None,
) -> InspectionRoom:
    inspection = _inspection(session, inspection_id)
    _draft(inspection)
    room = session.get(InspectionRoom, room_id)
    if room is None or room.inspection_id != inspection_id:
        raise LookupError("Pièce introuvable.")
    if general_condition is not _UNSET:
        if general_condition is None:
            room.general_condition = None
        else:
            try:
                room.general_condition = InventoryCondition(general_condition)
            except ValueError as exc:
                raise ValueError("État de la pièce invalide.") from exc
    if notes is not None:
        if len(notes) > 5000:
            raise ValueError("Les notes de la pièce sont trop longues.")
        room.notes = notes.strip() or None
    session.add(room)
    session.commit()
    session.refresh(room)
    return room


def update_header(
    session: Session,
    inspection_id: int,
    *,
    inspection_date: date | None = None,
    present_people: str | None = None,
    keys_count: int | None | object = _UNSET,
    keys_notes: str | None = None,
    general_notes: str | None = None,
    is_furnished: bool | None = None,
) -> Inspection:
    inspection = _inspection(session, inspection_id)
    _draft(inspection)
    if inspection_date is not None:
        inspection.inspection_date = inspection_date
    if present_people is not None:
        if len(present_people) > 2000:
            raise ValueError("La liste des personnes présentes est trop longue.")
        inspection.present_people = present_people.strip() or None
    if keys_count is not _UNSET:
        if keys_count is not None and (keys_count < 0 or keys_count > 10000):
            raise ValueError("Le nombre de clés est invalide.")
        inspection.keys_count = keys_count
    if keys_notes is not None:
        if len(keys_notes) > 2000:
            raise ValueError("Les notes sur les clés sont trop longues.")
        inspection.keys_notes = keys_notes.strip() or None
    if general_notes is not None:
        if len(general_notes) > 10000:
            raise ValueError("Les notes générales sont trop longues.")
        inspection.general_notes = general_notes.strip() or None
    if is_furnished is not None:
        inspection.is_furnished = is_furnished
    session.add(inspection)
    session.commit()
    session.refresh(inspection)
    return inspection


def add_meter(
    session: Session,
    inspection_id: int,
    kind: str,
    label: str,
    reading: str,
    unit: str = "",
) -> InspectionMeter:
    from app.models import InspectionMeterKind

    inspection = _inspection(session, inspection_id)
    _draft(inspection)
    try:
        kind_value = InspectionMeterKind(kind)
    except ValueError as exc:
        raise ValueError("Type de compteur invalide.") from exc
    label, reading, unit = label.strip(), reading.strip(), unit.strip()
    if not label or not reading or len(label) > 100 or len(reading) > 100 or len(unit) > 30:
        raise ValueError("Renseignez un libellé et un relevé de compteur valides.")
    meter = InspectionMeter(
        inspection_id=inspection_id, kind=kind_value, label=label, reading=reading, unit=unit
    )
    session.add(meter)
    session.commit()
    session.refresh(meter)
    return meter


def delete_meter(session: Session, inspection_id: int, meter_id: int) -> None:
    inspection = _inspection(session, inspection_id)
    _draft(inspection)
    meter = session.get(InspectionMeter, meter_id)
    if meter is None or meter.inspection_id != inspection_id:
        raise LookupError("Relevé de compteur introuvable.")
    session.delete(meter)
    session.commit()


def add_issue(
    session: Session,
    inspection_id: int,
    description: str,
    *,
    room_id: int | None = None,
    item_id: int | None = None,
) -> InspectionIssue:
    inspection = _inspection(session, inspection_id)
    _draft(inspection)
    description = description.strip()
    if not description or len(description) > 3000:
        raise ValueError("La description du problème est obligatoire (3 000 caractères maximum).")
    if room_id is not None:
        room = session.get(InspectionRoom, room_id)
        if room is None or room.inspection_id != inspection_id:
            raise ValueError("Pièce introuvable.")
    if item_id is not None:
        item = session.get(InspectionItem, item_id)
        if item is None or item.inspection_id != inspection_id:
            raise ValueError("Élément introuvable.")
        if room_id is None:
            room_id = item.room_id
    issue = InspectionIssue(
        inspection_id=inspection_id, room_id=room_id, item_id=item_id, description=description
    )
    session.add(issue)
    session.commit()
    session.refresh(issue)
    return issue


def update_issue(
    session: Session,
    inspection_id: int,
    issue_id: int,
    *,
    severity: str | None = None,
    responsibility: str | None = None,
    estimated_cost_cents: int | None | object = _UNSET,
    status: str | None = None,
    note: str | None = None,
) -> InspectionIssue:
    inspection = _inspection(session, inspection_id)
    issue = session.get(InspectionIssue, issue_id)
    if issue is None or issue.inspection_id != inspection_id:
        raise LookupError("Problème introuvable.")
    if inspection.status == InspectionStatus.FINALIZED:
        if any(value is not None for value in (severity, responsibility, note)) or estimated_cost_cents is not _UNSET:
            raise ValueError("Un état des lieux finalisé ne permet que le changement de statut du problème.")
    else:
        if severity is not None:
            from app.models import InspectionIssueSeverity

            try:
                issue.severity = InspectionIssueSeverity(severity)
            except ValueError as exc:
                raise ValueError("Gravité invalide.") from exc
        if responsibility is not None:
            try:
                issue.responsibility = InspectionIssueResponsibility(responsibility)
            except ValueError as exc:
                raise ValueError("Responsabilité invalide.") from exc
        if estimated_cost_cents is not _UNSET:
            if estimated_cost_cents is not None and (
                estimated_cost_cents < 0
                or estimated_cost_cents > 9_223_372_036_854_775_807
            ):
                raise ValueError("Montant estimé invalide.")
            issue.estimated_cost_cents = estimated_cost_cents
        if note is not None:
            if len(note) > 3000:
                raise ValueError("La note est trop longue.")
            issue.note = note.strip() or None
    if status is not None:
        try:
            issue.status = InspectionIssueStatus(status)
        except ValueError as exc:
            raise ValueError("Statut de problème invalide.") from exc
    session.add(issue)
    session.commit()
    session.refresh(issue)
    return issue


def link_photo(
    session: Session,
    inspection_id: int,
    photo_id: int,
    *,
    room_id: int | None = None,
    item_id: int | None = None,
    issue_id: int | None = None,
    caption: str = "",
) -> InspectionPhoto:
    inspection = _inspection(session, inspection_id)
    _draft(inspection)
    photo = session.get(Photo, photo_id)
    if photo is None or photo.property_id != inspection.property_id:
        raise ValueError("Photo introuvable pour ce bien.")
    room = session.get(InspectionRoom, room_id) if room_id is not None else None
    item = session.get(InspectionItem, item_id) if item_id is not None else None
    issue = session.get(InspectionIssue, issue_id) if issue_id is not None else None
    if room_id is not None and (room is None or room.inspection_id != inspection_id):
        raise ValueError("Pièce introuvable.")
    if item_id is not None and (item is None or item.inspection_id != inspection_id):
        raise ValueError("Élément introuvable.")
    if issue_id is not None and (
        issue is None or issue.inspection_id != inspection_id
    ):
        raise ValueError("Problème introuvable.")
    if issue is not None:
        if item_id is None and issue.item_id is not None:
            item_id = issue.item_id
            item = session.get(InspectionItem, item_id)
            if item is None or item.inspection_id != inspection_id:
                raise ValueError("Élément introuvable.")
        if room_id is None:
            room_id = issue.room_id or (item.room_id if item is not None else None)
    if item is not None and room_id is not None and item.room_id != room_id:
        raise ValueError("L’élément n’appartient pas à cette pièce.")
    if issue is not None:
        issue_room_id = issue.room_id or (item.room_id if item is not None else None)
        if room_id is not None and issue_room_id is not None and issue_room_id != room_id:
            raise ValueError("Le problème n’appartient pas à cette pièce.")
    caption = caption.strip()
    if len(caption) > 500:
        raise ValueError("La légende ne peut pas dépasser 500 caractères.")
    existing = session.exec(
        select(InspectionPhoto).where(
            InspectionPhoto.inspection_id == inspection_id,
            InspectionPhoto.room_id == room_id,
            InspectionPhoto.item_id == item_id,
            InspectionPhoto.issue_id == issue_id,
            InspectionPhoto.photo_id == photo_id,
        )
    ).first()
    if existing is not None:
        return existing
    link = InspectionPhoto(
        inspection_id=inspection_id,
        room_id=room_id,
        item_id=item_id,
        issue_id=issue_id,
        photo_id=photo_id,
        caption=caption,
    )
    session.add(link)
    session.commit()
    session.refresh(link)
    return link


def unlink_photo(session: Session, inspection_id: int, link_id: int) -> None:
    inspection = _inspection(session, inspection_id)
    _draft(inspection)
    link = session.get(InspectionPhoto, link_id)
    if link is None or link.inspection_id != inspection_id:
        raise LookupError("Lien photo introuvable.")
    session.delete(link)
    session.commit()


def inventory_photo_counts(session: Session, inspection_id: int) -> dict[int, int]:
    """Number of photos of each inventory item the report's elements come from (one query)."""
    from sqlalchemy import func  # noqa: PLC0415

    rows = session.exec(
        select(InventoryItemPhoto.item_id, func.count(InventoryItemPhoto.photo_id))
        .join(InspectionItem, InspectionItem.inventory_item_id == InventoryItemPhoto.item_id)
        .where(InspectionItem.inspection_id == inspection_id)
        .group_by(InventoryItemPhoto.item_id)
    ).all()
    return dict(rows)


def inventory_photos_for_item(session: Session, item: InspectionItem) -> list[tuple[str, list[dict]]]:
    """Photos of the inventory to reuse for an element of a report, instead of taking new ones.

    First those of the inventory item the element comes from, then those of the other items of
    the same inventory room, each photo once, with the crop and drawing it has in the inventory
    (to show it the same way). Empty for an element added during the visit.
    """
    from app.services import photo_edits  # noqa: PLC0415

    source = session.get(InventoryItem, item.inventory_item_id) if item.inventory_item_id else None
    if source is None:
        return []
    rows = session.exec(
        select(InventoryItemPhoto.item_id, InventoryItemPhoto.photo_id, InventoryItemPhoto.edits, InventoryItem.label)
        .join(InventoryItem, InventoryItem.id == InventoryItemPhoto.item_id)
        .where(InventoryItem.room_id == source.room_id)
        .order_by(InventoryItem.sort_order, InventoryItem.id, InventoryItemPhoto.sort_order, InventoryItemPhoto.id)
    ).all()
    own: list[dict] = []
    others: list[dict] = []
    seen: set[int] = set()
    for owner in (True, False):
        for item_id, photo_id, edits, label in rows:
            if (item_id == source.id) != owner or photo_id in seen:
                continue
            seen.add(photo_id)
            entry = {"photo_id": photo_id, "label": label, "view": photo_edits.view(edits) if edits else None}
            (own if owner else others).append(entry)
    groups = []
    if own:
        groups.append(("Cet objet" if others else "", own))
    if others:
        room = session.get(InventoryRoom, source.room_id)
        groups.append((f"Autres objets de la pièce « {room.name} »" if room else "Autres objets de la pièce", others))
    return groups


def list_inspections(
    session: Session, property_id: int, tenant_id: int | None = None
) -> list[Inspection]:
    statement = select(Inspection).where(Inspection.property_id == property_id)
    if tenant_id is not None:
        statement = statement.where(Inspection.tenant_id == tenant_id)
    return list(
        session.exec(
            statement.order_by(
                Inspection.inspection_date.desc(), Inspection.id.desc()
            )
        ).all()
    )


def get_inspection_bundle(session: Session, inspection_id: int) -> dict:
    inspection = _inspection(session, inspection_id)
    rooms = list(
        session.exec(
            select(InspectionRoom)
            .where(InspectionRoom.inspection_id == inspection_id)
            .order_by(InspectionRoom.sort_order, InspectionRoom.id)
        ).all()
    )
    items = list(
        session.exec(
            select(InspectionItem)
            .where(InspectionItem.inspection_id == inspection_id)
            .order_by(InspectionItem.sort_order, InspectionItem.id)
        ).all()
    )
    meters = list(
        session.exec(
            select(InspectionMeter).where(
                InspectionMeter.inspection_id == inspection_id
            )
        ).all()
    )
    issues = list(
        session.exec(
            select(InspectionIssue)
            .where(InspectionIssue.inspection_id == inspection_id)
            .order_by(InspectionIssue.id)
        ).all()
    )
    links = list(
        session.exec(
            select(InspectionPhoto)
            .where(InspectionPhoto.inspection_id == inspection_id)
            .order_by(InspectionPhoto.id)
        ).all()
    )
    photo_ids = {link.photo_id for link in links}
    photos = (
        {
            photo.id: photo
            for photo in session.exec(select(Photo).where(Photo.id.in_(photo_ids))).all()
        }
        if photo_ids
        else {}
    )
    tenant = session.get(Tenant, inspection.tenant_id) if inspection.tenant_id else None
    items_by_room = {room.id: [] for room in rooms}
    for item in items:
        items_by_room[item.room_id].append(item)
    return {
        "inspection": inspection,
        "tenant": tenant,
        "rooms": rooms,
        "items": items,
        "items_by_room": items_by_room,
        "meters": meters,
        "issues": issues,
        "photos": photos,
        "photos_by_item": _group_links(links, "item_id"),
        "photos_by_room": _group_links(links, "room_id"),
        # Photos of the room itself, not of one of its elements or problems (fill page).
        "room_photos": _group_links(
            [link for link in links if link.item_id is None and link.issue_id is None], "room_id"
        ),
        "photos_by_issue": _group_links(links, "issue_id"),
        "photos_by_meter": {
            meter.id: [
                link for link in links if link.caption == f"Compteur: {meter.label}"
            ]
            for meter in meters
        },
        "progress": {
            "checked": sum(item.checked for item in items),
            "total": len(items),
        },
    }


def _group_links(links: list[InspectionPhoto], key: str) -> dict[int, list[InspectionPhoto]]:
    grouped: dict[int, list[InspectionPhoto]] = {}
    for link in links:
        value = getattr(link, key)
        if value is not None:
            grouped.setdefault(value, []).append(link)
    return grouped


def issue_deposit_summary(session: Session, inspection_id: int) -> dict[str, int | None]:
    inspection = _inspection(session, inspection_id)
    issues = list(
        session.exec(
            select(InspectionIssue).where(
                InspectionIssue.inspection_id == inspection_id,
                InspectionIssue.responsibility == InspectionIssueResponsibility.TENANT,
                InspectionIssue.status.in_(
                    [InspectionIssueStatus.OPEN, InspectionIssueStatus.DEDUCTED]
                ),
            )
        ).all()
    )
    tenant = session.get(Tenant, inspection.tenant_id) if inspection.tenant_id else None
    total = sum(issue.estimated_cost_cents or 0 for issue in issues)
    return {
        "proposed_cents": total,
        "deposit_cents": tenant.deposit_cents if tenant is not None else None,
        "remaining_cents": (
            tenant.deposit_cents - total if tenant is not None else None
        ),
    }


def apply_to_inventory(
    session: Session, inspection_id: int, preview: bool = True
) -> list[dict]:
    inspection = _inspection(session, inspection_id)
    rooms = list(
        session.exec(
            select(InspectionRoom).where(
                InspectionRoom.inspection_id == inspection_id
            )
        ).all()
    )
    items = list(
        session.exec(
            select(InspectionItem).where(
                InspectionItem.inspection_id == inspection_id
            )
        ).all()
    )
    inventory_rooms = list(
        session.exec(
            select(InventoryRoom).where(
                InventoryRoom.property_id == inspection.property_id
            )
        ).all()
    )
    rooms_by_norm = {room.name_norm: room for room in inventory_rooms}
    changes = []
    for room in rooms:
        norm = normalize(room.name)
        target_room = rooms_by_norm.get(norm)
        if target_room is None:
            changes.append(
                {"action": "create_room", "room": room.name, "room_id": None}
            )
    inventory_items = list(
        session.exec(
            select(InventoryItem).where(
                InventoryItem.property_id == inspection.property_id
            )
        ).all()
    )
    items_by_id = {item.id: item for item in inventory_items}
    for item in items:
        target = items_by_id.get(item.inventory_item_id)
        if target is not None:
            changes.append(
                {
                    "action": "update_item",
                    "label": item.label,
                    "room": next(room.name for room in rooms if room.id == item.room_id),
                    "inventory_item_id": target.id,
                    "quantity_before": target.quantity,
                    "quantity_after": item.quantity,
                    "condition_before": target.condition.value,
                    "condition_after": (
                        item.condition.value if item.condition is not None else None
                    ),
                }
            )
        else:
            changes.append(
                {
                    "action": "create_item",
                    "label": item.label,
                    "room": next(room.name for room in rooms if room.id == item.room_id),
                    "quantity_after": item.quantity,
                    "condition_after": (
                        item.condition.value if item.condition is not None else None
                    ),
                }
            )
    if preview:
        return changes

    created_rooms: dict[int, InventoryRoom] = {}
    next_order = max((room.sort_order for room in inventory_rooms), default=-1) + 1
    for room in rooms:
        norm = normalize(room.name)
        target_room = rooms_by_norm.get(norm)
        if target_room is None:
            target_room = InventoryRoom(
                property_id=inspection.property_id,
                name=room.name,
                name_norm=norm,
                sort_order=next_order,
            )
            next_order += 1
            session.add(target_room)
            session.flush()
            rooms_by_norm[norm] = target_room
        created_rooms[room.id] = target_room
    for item in items:
        target = items_by_id.get(item.inventory_item_id)
        if target is not None:
            target.quantity = item.quantity
            if item.condition is not None:
                target.condition = item.condition
            session.add(target)
        else:
            target = InventoryItem(
                property_id=inspection.property_id,
                room_id=created_rooms[item.room_id].id,
                label=item.label,
                label_norm=normalize(item.label),
                category=item.category,
                quantity=item.quantity,
                condition=item.condition or InventoryCondition.GOOD,
                is_active=True,
                sort_order=item.sort_order,
            )
            session.add(target)
            session.flush()
            item.inventory_item_id = target.id
            session.add(item)
    session.commit()
    return changes


def attach_source_document(
    session: Session, inspection_id: int, document_id: int
) -> Inspection:
    inspection = _inspection(session, inspection_id)
    document = session.get(Document, document_id)
    if (
        document is None
        or document.property_id != inspection.property_id
        or document.trashed_at is not None
    ):
        raise ValueError("Document introuvable pour ce bien.")
    inspection.source_document_id = document_id
    session.add(inspection)
    session.commit()
    session.refresh(inspection)
    return inspection


def cost_cents_to_euros(cents: int | None) -> str:
    return f"{Decimal(cents or 0) / 100:.2f}"


# Surfaces every room has, added to a blank paper form unless the inventory already lists them.
BLANK_FORM_SURFACES = ("Sol", "Murs", "Plafond", "Portes", "Fenêtres", "Prises et interrupteurs")


def blank_form(session: Session, property_id: int, surfaces: bool = True) -> list[dict]:
    """The rooms of a paper report to fill by hand, from the property's inventory.

    One entry per inventory room, in its order: ``{"name", "items": [{"label", "quantity",
    "condition", "notes"}]}``. The items are the active inventory items with their quantity, their
    condition and notes in the inventory (what the landlord states on the contradictory form;
    ``None`` for the standard surfaces); with ``surfaces``, the room's
    floor, walls, ceiling… come first unless the inventory already has an item of that name.
    Two queries whatever the size of the inventory.
    """
    rooms = list(session.exec(
        select(InventoryRoom).where(InventoryRoom.property_id == property_id)
        .order_by(InventoryRoom.sort_order, InventoryRoom.id)
    ).all())
    items = session.exec(
        select(InventoryItem)
        .where(InventoryItem.property_id == property_id, InventoryItem.is_active.is_(True))
        .order_by(InventoryItem.sort_order, InventoryItem.id)
    ).all()
    by_room: dict[int, list[InventoryItem]] = {}
    for item in items:
        by_room.setdefault(item.room_id, []).append(item)
    result = []
    for room in rooms:
        room_items = by_room.get(room.id, [])
        known = {item.label_norm for item in room_items}
        entries = []
        if surfaces:
            entries = [{"label": label, "quantity": None, "condition": None, "notes": ""} for label in BLANK_FORM_SURFACES
                       if normalize(label) not in known]
        entries += [{"label": item.label, "quantity": item.quantity, "condition": item.condition,
                     "notes": (item.notes or "").strip()} for item in room_items]
        result.append({"name": room.name, "items": entries})
    return result
