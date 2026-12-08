"""Merge two properties: everything of the *source* moves to the *target*,
then the source is deleted.

Conflict rules (nothing is lost):

* Property card: chosen field by field (``choices``); by default the target
  value, or the source one when the target field is empty. Notes can be
  combined.
* Folders with the same name at the same level are merged (recursively);
  other folders move as they are.
* Files keep their place in the folder tree; a name already taken in the
  target gets a " (2)" suffix. Files on disk that the application does not
  track move too. Identical files (same content) are kept and reported.
* Inventory rooms with the same name are merged.
* Members: union; a user member of both keeps the highest role.
* Contacts linked to both with the same role and identical key infos
  (same label and value) are not duplicated.
* Lots attached to the source are attached to the target.
* Every other record (tenants, events, documents, photos, expenses…) is
  re-attached to the target, whatever table it lives in.

Files are moved first; if the database update fails, they are moved back.
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path, PurePosixPath

from sqlalchemy import func, update
from sqlmodel import Session, SQLModel, select

from app.models import (
    ContactProperty,
    Document,
    Folder,
    InventoryItem,
    InventoryRoom,
    KeyInfo,
    MemberRole,
    Photo,
    Property,
    PropertyKind,
    PropertyMember,
    User,
)
from app.services import library
from app.services.text import normalize

KIND_LABELS = {
    PropertyKind.APARTMENT: "Appartement / maison",
    PropertyKind.PARKING: "Parking / garage",
    PropertyKind.CELLAR: "Cave",
    PropertyKind.OTHER: "Autre",
}

FIELDS = (
    ("name", "Nom"),
    ("kind", "Type"),
    ("address", "Adresse"),
    ("lot", "Numéro de lot"),
    ("surface_m2", "Surface"),
    ("floor", "Étage"),
    ("purchase_price_cents", "Prix d’achat"),
    ("purchase_date", "Date d’achat"),
    ("is_furnished", "Loué meublé"),
    ("archived", "Archivé"),
    ("notes", "Notes"),
)

# Tables handled one by one; every other table pointing to properties is
# simply re-attached.
_SPECIAL_TABLES = {"properties", "folders", "inventory_rooms", "property_members",
                   "contact_properties", "key_infos"}

COUNT_LABELS = {
    "documents": "documents",
    "photos": "photos",
    "tenants": "locataires et baux",
    "events": "événements",
    "tasks": "tâches",
    "expenses": "dépenses",
    "inspections": "états des lieux",
    "inventory_items": "objets d’inventaire",
    "listings": "annonces",
    "loan_applications": "demandes de prêt",
    "interactions": "échanges (appels, e-mails)",
    "key_infos": "informations clés",
    "contact_properties": "liens avec des contacts",
    "folders": "dossiers",
    "activity_log": "entrées d’historique",
}


def _display(field: str, value) -> str:
    if value is None or value == "":
        return "—"
    if field == "kind":
        return KIND_LABELS.get(PropertyKind(value), str(value))
    if field in {"is_furnished", "archived"}:
        return "oui" if value else "non"
    if field == "purchase_price_cents":
        return f"{value / 100:,.2f} €".replace(",", " ").replace(".", ",")
    if field == "surface_m2":
        return f"{value:g} m²".replace(".", ",")
    if isinstance(value, date):
        return value.strftime("%d/%m/%Y")
    return str(value)


def _empty(value) -> bool:
    return value is None or value == "" or value is False


def field_conflicts(target: Property, source: Property) -> list[dict]:
    """Fields whose values differ, with the default choice."""
    conflicts = []
    for field, label in FIELDS:
        kept, other = getattr(target, field), getattr(source, field)
        if kept == other or _empty(other):
            continue
        if _empty(kept):
            default = "source"
        elif field == "notes":
            default = "both"
        else:
            default = "target"
        conflicts.append({
            "field": field, "label": label, "default": default,
            "target": _display(field, kept), "source": _display(field, other),
            "can_combine": field == "notes",
        })
    return conflicts


def _role_rank(role: MemberRole) -> int:
    return {MemberRole.OWNER: 3, MemberRole.MANAGER: 2}.get(MemberRole(role), 1)


def _property_tables() -> list[tuple]:
    tables = []
    for table in SQLModel.metadata.sorted_tables:
        for fk in table.foreign_keys:
            if fk.column.table.name == "properties" and table.name not in _SPECIAL_TABLES:
                tables.append((table, fk.parent))
    return tables


def preview(session: Session, target: Property, source: Property) -> dict:
    """What a merge of ``source`` into ``target`` would do (read only)."""
    counts = []
    tables = {table.name: (table, column) for table, column in _property_tables()}
    for name in ("key_infos", "contact_properties", "folders"):
        table = SQLModel.metadata.tables[name]
        tables[name] = (table, table.c.property_id)
    for name, label in COUNT_LABELS.items():
        table, column = tables[name]
        count = session.exec(select(func.count()).select_from(table).where(column == source.id)).one()
        if count:
            counts.append({"label": label, "count": count})

    folders = session.exec(select(Folder).where(Folder.property_id.in_([target.id, source.id]))).all()
    target_folders = {(item.parent_id, item.name_norm): item for item in folders if item.property_id == target.id}
    merged_folders = []

    def walk(parent_source_id, parent_target_id, prefix):
        for item in folders:
            if item.property_id != source.id or item.parent_id != parent_source_id:
                continue
            match = target_folders.get((parent_target_id, item.name_norm))
            if match is not None:
                merged_folders.append(prefix + item.name)
                walk(item.id, match.id, prefix + item.name + " / ")

    walk(None, None, "")

    rooms = session.exec(select(InventoryRoom).where(InventoryRoom.property_id.in_([target.id, source.id]))).all()
    target_rooms = {item.name_norm for item in rooms if item.property_id == target.id}
    merged_rooms = [item.name for item in rooms if item.property_id == source.id and item.name_norm in target_rooms]

    duplicates = []
    for model in (Document, Photo):
        target_hashes = set(session.exec(
            select(model.sha256).where(model.property_id == target.id, model.trashed_at.is_(None))
        ).all())
        for record in session.exec(
            select(model).where(model.property_id == source.id, model.trashed_at.is_(None))
        ).all():
            if record.sha256 in target_hashes:
                duplicates.append(getattr(record, "display_name", None) or record.original_name)

    members = session.exec(
        select(PropertyMember, User).join(User, User.id == PropertyMember.user_id)
        .where(PropertyMember.property_id.in_([target.id, source.id]))
    ).all()
    target_users = {member.user_id for member, _ in members if member.property_id == target.id}
    source_users = {member.user_id for member, _ in members if member.property_id == source.id}
    names = {user.id: user.name for _, user in members}
    new_access = sorted(
        [names[user_id] for user_id in source_users - target_users]
        + [names[user_id] for user_id in target_users - source_users]
    )
    return {
        "counts": counts,
        "conflicts": field_conflicts(target, source),
        "merged_folders": merged_folders,
        "merged_top_folders": [name for name in merged_folders if " / " not in name],
        "merged_rooms": merged_rooms,
        "duplicates": duplicates[:20],
        "duplicate_count": len(duplicates),
        "new_access": new_access,
        "attached_lots": session.exec(
            select(Property).where(Property.parent_id == source.id, Property.id != target.id)
        ).all(),
    }


def _apply_choices(target: Property, source: Property, choices: dict[str, str]) -> None:
    for conflict in field_conflicts(target, source):
        field = conflict["field"]
        choice = choices.get(field) or conflict["default"]
        if choice == "source":
            setattr(target, field, getattr(source, field))
        elif choice == "both" and conflict["can_combine"]:
            target.notes = f"{target.notes}\n\n— Notes de « {source.name} » —\n{source.notes}"


def _merge_folders(session: Session, target: Property, source: Property) -> tuple[dict[int, Folder], list[Folder]]:
    """Map every source folder to the folder that now holds its documents."""
    folders = session.exec(select(Folder).where(Folder.property_id.in_([target.id, source.id]))).all()
    target_children: dict[int | None, dict[str, Folder]] = {}
    for item in folders:
        if item.property_id == target.id:
            target_children.setdefault(item.parent_id, {})[item.name_norm] = item
    source_children: dict[int | None, list[Folder]] = {}
    for item in folders:
        if item.property_id == source.id:
            source_children.setdefault(item.parent_id, []).append(item)

    mapping: dict[int, Folder] = {}
    obsolete: list[Folder] = []
    pending = [(None, None)]  # (source parent id, target parent id)
    while pending:
        source_parent, target_parent = pending.pop()
        for item in source_children.get(source_parent, []):
            siblings = target_children.setdefault(target_parent, {})
            match = siblings.get(item.name_norm)
            if match is not None:
                mapping[item.id] = match
                obsolete.append(item)
                pending.append((item.id, match.id))
            else:
                item.property_id = target.id
                item.parent_id = target_parent
                session.add(item)
                siblings[item.name_norm] = item
                mapping[item.id] = item
                pending.append((item.id, item.id))
    session.flush()
    return mapping, obsolete


def _move_file(source: Path, target: Path, moves: list[tuple[Path, Path]]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(source, target)
    moves.append((source, target))


def _remove_empty_dirs(directory: Path) -> None:
    if not directory.is_dir():
        return
    for path in sorted(directory.rglob("*"), key=lambda item: len(item.parts), reverse=True):
        if path.is_dir() and not path.is_symlink():
            try:
                path.rmdir()
            except OSError:
                pass
    try:
        directory.rmdir()
    except OSError:
        pass


def merge_properties(
    session: Session,
    target: Property,
    source: Property,
    user_id: int | None,
    choices: dict[str, str] | None = None,
    library_root: Path | None = None,
) -> dict:
    """Merge ``source`` into ``target``; returns a short summary."""
    if target.id == source.id:
        raise ValueError("Choisissez deux biens différents.")
    choices = choices or {}
    root = library._root(library_root)
    source_name = source.name
    source_dir = None
    try:
        source_dir = library.property_directory(source, library_root)
    except ValueError:
        pass
    target_dir = library.property_directory(target, library_root)

    moves: list[tuple[Path, Path]] = []
    summary = {"renamed": 0, "files": 0}
    try:
        # --- property card and links between properties
        _apply_choices(target, source, choices)
        if target.parent_id == source.id:
            target.parent_id = source.parent_id if source.parent_id != target.id else None
        session.add(target)
        for lot in session.exec(select(Property).where(Property.parent_id == source.id, Property.id != target.id)).all():
            lot.parent_id = target.id
            session.add(lot)

        # --- folders
        folder_map, obsolete_folders = _merge_folders(session, target, source)

        # --- files tracked by the application
        reserved: set[str] = set()
        for model in (Document, Photo):
            reserved.update(item for item in session.exec(
                select(model.rel_path).where(model.property_id == target.id, model.rel_path.is_not(None))
            ).all())
        documents = session.exec(select(Document).where(Document.property_id == source.id)).all()
        photos = session.exec(select(Photo).where(Photo.property_id == source.id)).all()
        target_has_cover = session.exec(
            select(Photo.id).where(Photo.property_id == target.id, Photo.is_cover.is_(True))
        ).first() is not None
        for record in [*documents, *photos]:
            if isinstance(record, Document):
                folder = folder_map.get(record.folder_id) if record.folder_id else None
                record.folder_id = folder.id if folder is not None else None
            elif record.is_cover and target_has_cover:
                record.is_cover = False
            if not record.rel_path:
                continue
            name = PurePosixPath(record.rel_path).name
            if isinstance(record, Document):
                new_rel = library.document_rel_path(session, target, folder, name, library_root, reserved)
            else:
                new_rel = library.photo_rel_path(target, record.room, name, library_root, reserved)
            if PurePosixPath(new_rel).name != name:
                summary["renamed"] += 1
            reserved.add(new_rel)
            old_path = library.resolve(record.rel_path, library_root)
            if record.trashed_at is None and old_path.is_file():
                _move_file(old_path, library.resolve(new_rel, library_root), moves)
                stat = library.resolve(new_rel, library_root).stat()
                record.size_bytes, record.mtime_ns = stat.st_size, stat.st_mtime_ns
                summary["files"] += 1
            record.rel_path = new_rel
            session.add(record)
        session.flush()

        # --- files on disk that the application does not track
        if source_dir is not None and source_dir.is_dir() and source_dir != target_dir:
            for path in sorted(source_dir.rglob("*")):
                if not path.is_file() or path.is_symlink():
                    continue
                relative = path.relative_to(source_dir)
                destination = library.unique_path(target_dir / relative.parent, path.name, reserved, root)
                reserved.add(destination.relative_to(root).as_posix())
                _move_file(path, destination, moves)
                summary["files"] += 1

        # --- source folders merged into a target folder
        # (their own sub-folders were re-attached or merged as well)
        for folder in sorted(obsolete_folders, key=lambda item: -_depth(item, obsolete_folders)):
            session.delete(folder)
        session.flush()

        # --- inventory rooms with the same name
        rooms = session.exec(select(InventoryRoom).where(InventoryRoom.property_id.in_([target.id, source.id]))).all()
        target_rooms = {item.name_norm: item for item in rooms if item.property_id == target.id}
        for room in [item for item in rooms if item.property_id == source.id]:
            match = target_rooms.get(room.name_norm)
            if match is None:
                room.property_id = target.id
                session.add(room)
                continue
            for item in session.exec(select(InventoryItem).where(InventoryItem.room_id == room.id)).all():
                item.room_id = match.id
                session.add(item)
            session.flush()
            session.delete(room)
        session.flush()

        # --- members: union, highest role wins
        members = session.exec(
            select(PropertyMember).where(PropertyMember.property_id.in_([target.id, source.id]))
        ).all()
        target_members = {item.user_id: item for item in members if item.property_id == target.id}
        for member in [item for item in members if item.property_id == source.id]:
            kept = target_members.get(member.user_id)
            if kept is None:
                session.add(PropertyMember(user_id=member.user_id, property_id=target.id, role=member.role))
            elif _role_rank(member.role) > _role_rank(kept.role):
                kept.role = member.role
                session.add(kept)

        # --- contacts linked to both with the same role
        links = session.exec(
            select(ContactProperty).where(ContactProperty.property_id.in_([target.id, source.id]))
        ).all()
        existing = {(item.contact_id, item.role) for item in links if item.property_id == target.id}
        for link in [item for item in links if item.property_id == source.id]:
            if (link.contact_id, link.role) in existing:
                session.delete(link)
            else:
                link.property_id = target.id
                existing.add((link.contact_id, link.role))
                session.add(link)

        # --- key infos: skip exact duplicates
        infos = session.exec(select(KeyInfo).where(KeyInfo.property_id.in_([target.id, source.id]))).all()
        seen = {(normalize(item.label), item.value.strip()) for item in infos if item.property_id == target.id}
        offset = max([item.sort_order for item in infos if item.property_id == target.id] or [0]) + 1
        for info in sorted([item for item in infos if item.property_id == source.id], key=lambda item: item.sort_order):
            key = (normalize(info.label), info.value.strip())
            if key in seen:
                session.delete(info)
                continue
            seen.add(key)
            info.property_id = target.id
            info.sort_order += offset
            session.add(info)
        session.flush()

        # --- every other record
        for table, column in _property_tables():
            session.execute(update(table).where(column == source.id).values({column.name: target.id}))

        session.flush()
        session.delete(source)
        session.commit()
    except Exception:
        session.rollback()
        for original, moved in reversed(moves):
            try:
                original.parent.mkdir(parents=True, exist_ok=True)
                os.replace(moved, original)
            except OSError:
                pass
        raise
    if source_dir is not None and source_dir != target_dir:
        _remove_empty_dirs(source_dir)
    session.expire_all()
    session.refresh(target)
    summary["source_name"] = source_name
    return summary


def _depth(folder: Folder, folders: list[Folder]) -> int:
    by_id = {item.id: item for item in folders}
    depth, current = 0, folder
    while current.parent_id in by_id:
        depth += 1
        current = by_id[current.parent_id]
    return depth
