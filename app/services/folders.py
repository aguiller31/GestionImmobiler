from pathlib import Path
import tomllib

from sqlmodel import Session, select
from sqlalchemy import func

from app.models import Document, DocumentCategory, Folder, Property
from app.services.text_index import clear_document_index
from app.services.text import normalize


MAX_DEPTH = 4
TEMPLATE_PATH = Path(__file__).parent.parent / "data" / "folder_templates.toml"


def _validated_name(name: str) -> tuple[str, str]:
    name = name.strip()
    normalized = normalize(name)
    if not name or len(name) > 100 or not normalized:
        raise ValueError("Le nom du dossier doit contenir entre 1 et 100 caractères.")
    return name, normalized


def _folder_depth(session: Session, folder: Folder) -> int:
    depth = 1
    parent_id = folder.parent_id
    visited = {folder.id}
    while parent_id is not None:
        if parent_id in visited:
            raise ValueError("L’arborescence contient un cycle.")
        visited.add(parent_id)
        parent = session.get(Folder, parent_id)
        if parent is None:
            raise ValueError("Dossier parent introuvable.")
        depth += 1
        parent_id = parent.parent_id
    return depth


def _sibling_folders(
    session: Session, property_id: int, parent_id: int | None
) -> list[Folder]:
    query = select(Folder).where(Folder.property_id == property_id)
    query = query.where(Folder.parent_id == parent_id) if parent_id is not None else query.where(Folder.parent_id.is_(None))
    return list(session.exec(query.order_by(Folder.sort_order, Folder.id)).all())


def _check_sibling_name(
    session: Session,
    property_id: int,
    parent_id: int | None,
    name_norm: str,
    excluding_id: int | None = None,
) -> None:
    for sibling in _sibling_folders(session, property_id, parent_id):
        if sibling.id != excluding_id and sibling.name_norm == name_norm:
            raise ValueError("Un dossier de même nom existe déjà à cet emplacement.")


def create(
    session: Session,
    property_id: int,
    name: str,
    parent_id: int | None = None,
    default_category: str | DocumentCategory | None = None,
    sensitive_default: bool = False,
) -> Folder:
    name, name_norm = _validated_name(name)
    parent = session.get(Folder, parent_id) if parent_id is not None else None
    if parent_id is not None and (parent is None or parent.property_id != property_id):
        raise ValueError("Dossier parent introuvable.")
    if parent is not None and _folder_depth(session, parent) >= MAX_DEPTH:
        raise ValueError("La profondeur maximale de l’arborescence est de 4.")
    if parent is not None:
        inherited_category, inherited_sensitive = effective_defaults(session, parent)
        if default_category is None:
            default_category = inherited_category
        sensitive_default = sensitive_default or inherited_sensitive
    _check_sibling_name(session, property_id, parent_id, name_norm)
    if default_category:
        try:
            default_category = DocumentCategory(default_category)
        except ValueError as exc:
            raise ValueError("Catégorie par défaut invalide.") from exc
    folder = Folder(
        property_id=property_id,
        parent_id=parent_id,
        name=name,
        name_norm=name_norm,
        sort_order=len(_sibling_folders(session, property_id, parent_id)),
        default_category=default_category,
        sensitive_default=sensitive_default,
    )
    session.add(folder)
    session.commit()
    session.refresh(folder)
    return folder


def rename(session: Session, folder: Folder, name: str) -> Folder:
    name, name_norm = _validated_name(name)
    _check_sibling_name(
        session, folder.property_id, folder.parent_id, name_norm, folder.id
    )
    from app.services.library import rename_folder

    return rename_folder(session, folder, name)


def _subtree(session: Session, folder: Folder) -> list[Folder]:
    folders = list(session.exec(select(Folder).where(Folder.property_id == folder.property_id)).all())
    descendants = [folder]
    parent_ids = {folder.id}
    while True:
        children = [item for item in folders if item.parent_id in parent_ids and item.id not in {f.id for f in descendants}]
        if not children:
            return descendants
        descendants.extend(children)
        parent_ids = {item.id for item in children}


def move(session: Session, folder: Folder, parent_id: int | None) -> Folder:
    parent = session.get(Folder, parent_id) if parent_id is not None else None
    if parent_id is not None and (parent is None or parent.property_id != folder.property_id):
        raise ValueError("Dossier parent introuvable.")
    descendants = _subtree(session, folder)
    descendant_ids = {item.id for item in descendants}
    if parent_id in descendant_ids:
        raise ValueError("Un dossier ne peut pas être déplacé dans lui-même ou ses descendants.")
    _check_sibling_name(
        session, folder.property_id, parent_id, folder.name_norm, folder.id
    )
    parent_depth = _folder_depth(session, parent) if parent is not None else 0
    subtree_depth = max(_folder_depth(session, item) for item in descendants) - _folder_depth(session, folder)
    if parent_depth + 1 + subtree_depth > MAX_DEPTH:
        raise ValueError("La profondeur maximale de l’arborescence est de 4.")
    from app.services.library import move_folder

    moved = move_folder(session, folder, parent)
    moved.sort_order = len(_sibling_folders(session, moved.property_id, parent_id))
    session.add(moved)
    session.commit()
    return moved


def reorder(session: Session, folder: Folder, direction: str) -> Folder:
    if direction not in {"up", "down"}:
        raise ValueError("Sens de déplacement invalide.")
    siblings = _sibling_folders(session, folder.property_id, folder.parent_id)
    index = next(i for i, item in enumerate(siblings) if item.id == folder.id)
    target = index - 1 if direction == "up" else index + 1
    if 0 <= target < len(siblings):
        siblings[index].sort_order, siblings[target].sort_order = (
            siblings[target].sort_order,
            siblings[index].sort_order,
        )
        session.add_all((siblings[index], siblings[target]))
        session.commit()
    return folder


def delete(session: Session, folder: Folder, move_contents: bool = False) -> None:
    children = list(session.exec(select(Folder).where(Folder.parent_id == folder.id)).all())
    documents = list(
        session.exec(
            select(Document).where(
                Document.folder_id == folder.id, Document.trashed_at.is_(None)
            )
        ).all()
    )
    if (children or documents) and not move_contents:
        raise ValueError("Le dossier n’est pas vide : choisissez de déplacer son contenu vers le parent.")
    _category, sensitive_default = effective_defaults(session, folder)
    for child in children:
        child.parent_id = folder.parent_id
        session.add(child)
    for document in documents:
        document.folder_id = folder.parent_id
        if sensitive_default:
            document.is_sensitive = True
            clear_document_index(session, document.id, status="skipped")
        if folder.parent_id is not None:
            _apply_folder_defaults(session, document, session.get(Folder, folder.parent_id))
        session.add(document)
    session.delete(folder)
    session.commit()


def effective_defaults(session: Session, folder: Folder) -> tuple[DocumentCategory | None, bool]:
    category = None
    sensitive = False
    current: Folder | None = folder
    visited = set()
    while current is not None:
        if current.id in visited:
            raise ValueError("L’arborescence contient un cycle.")
        visited.add(current.id)
        if category is None and current.default_category is not None:
            category = current.default_category
        sensitive = sensitive or current.sensitive_default
        current = session.get(Folder, current.parent_id) if current.parent_id is not None else None
    return category, sensitive


def _apply_folder_defaults(session: Session, document: Document, folder: Folder) -> None:
    category, sensitive = effective_defaults(session, folder)
    if category is not None:
        document.category = category
    if sensitive:
        document.is_sensitive = True
        clear_document_index(session, document.id, status="skipped")


def move_documents(
    session: Session,
    doc_ids: list[int],
    folder_id: int | None,
    library_root: Path | None = None,
) -> list[Document]:
    if not doc_ids or len(set(doc_ids)) != len(doc_ids):
        raise ValueError("Sélection de documents invalide.")
    documents = list(
        session.exec(
            select(Document).where(
                Document.id.in_(doc_ids), Document.trashed_at.is_(None)
            )
        ).all()
    )
    if len(documents) != len(doc_ids):
        raise ValueError("Un document sélectionné est introuvable.")
    property_ids = {document.property_id for document in documents}
    if len(property_ids) != 1:
        raise ValueError("Les documents sélectionnés doivent appartenir au même bien.")
    folder = session.get(Folder, folder_id) if folder_id is not None else None
    if folder_id is not None and (folder is None or property_ids != {folder.property_id}):
        raise ValueError("Le dossier ne correspond pas aux documents sélectionnés.")
    for document in documents:
        if document.rel_path:
            from app.services.library import move_document

            move_document(session, document, folder, library_root)
        else:
            document.folder_id = folder_id
        if folder is not None:
            _apply_folder_defaults(session, document, folder)
    session.add_all(documents)
    session.commit()
    from app.services import contact_rules  # noqa: PLC0415

    contact_rules.apply_safely(session, list(documents))
    return documents


def _build_tree(folders: list[Folder], counts: dict[int | None, int]) -> list[dict]:
    nodes = {
        folder.id: {"folder": folder, "children": [], "count": counts.get(folder.id, 0)}
        for folder in folders
    }
    roots = []
    for folder in folders:
        node = nodes[folder.id]
        if folder.parent_id is None:
            roots.append(node)
        elif folder.parent_id in nodes:
            nodes[folder.parent_id]["children"].append(node)
    def accumulate(node: dict) -> int:
        node["children"].sort(key=lambda child: (child["folder"].sort_order, child["folder"].name_norm))
        node["count"] += sum(accumulate(child) for child in node["children"])
        return node["count"]
    for node in roots:
        accumulate(node)
    roots.sort(key=lambda node: (node["folder"].sort_order, node["folder"].name_norm))
    return roots


def get_tree(session: Session, property_id: int) -> list[dict]:
    folders = list(
        session.exec(
            select(Folder).where(Folder.property_id == property_id).order_by(Folder.sort_order, Folder.id)
        ).all()
    )
    rows = session.exec(
        select(Document.folder_id, func.count(Document.id))
        .where(Document.property_id == property_id, Document.trashed_at.is_(None))
        .group_by(Document.folder_id)
    ).all()
    return _build_tree(folders, {folder_id: count for folder_id, count in rows})


def ensure_path(
    session: Session,
    property_id: int,
    path: str,
    default_category: str | DocumentCategory | None = None,
    sensitive_default: bool = False,
) -> Folder:
    folder = _ensure_path(session, property_id, path, default_category, sensitive_default)
    session.commit()
    session.refresh(folder)
    return folder


def _ensure_path(
    session: Session,
    property_id: int,
    path: str,
    default_category: str | DocumentCategory | None,
    sensitive_default: bool,
) -> Folder:
    if default_category is not None:
        try:
            default_category = DocumentCategory(default_category)
        except ValueError as exc:
            raise ValueError("Catégorie par défaut invalide.") from exc
    parts = [part.strip() for part in path.split("/")]
    if not parts or len(parts) > MAX_DEPTH or any(not part for part in parts):
        raise ValueError("Chemin de dossier invalide (profondeur maximale : 4).")
    parent_id = None
    folder = None
    for index, part in enumerate(parts):
        _validated_name(part)
        siblings = _sibling_folders(session, property_id, parent_id)
        existing = next((item for item in siblings if item.name_norm == normalize(part)), None)
        if existing is None:
            inherited = default_category if default_category is not None else (
                folder.default_category if folder is not None else None
            )
            folder = Folder(
                property_id=property_id,
                parent_id=parent_id,
                name=part,
                name_norm=normalize(part),
                sort_order=len(siblings),
                default_category=inherited,
                sensitive_default=sensitive_default if index == len(parts) - 1 else False,
            )
            session.add(folder)
            session.flush()
        else:
            folder = existing
        parent_id = folder.id
    return folder


def apply_template(
    session: Session, property_: Property, *, commit: bool = True, on_create=None
) -> int:
    """Creates the kind's filing folders. ``commit=False`` and ``on_create`` let an import
    run it inside its own transaction and record each folder for undo."""
    with TEMPLATE_PATH.open("rb") as source:
        templates = tomllib.load(source)
    definition = templates.get(property_.kind.value, {"folders": []})
    existing = list(
        session.exec(select(Folder).where(Folder.property_id == property_.id)).all()
    )
    by_parent_and_name = {(item.parent_id, item.name_norm): item for item in existing}
    added = 0
    for item in definition["folders"]:
        parts = item["path"].split("/")
        parent_id = None
        for index, part in enumerate(parts):
            name, name_norm = _validated_name(part)
            key = (parent_id, name_norm)
            folder = by_parent_and_name.get(key)
            if folder is None:
                siblings = [child for child in existing if child.parent_id == parent_id]
                folder = Folder(
                    property_id=property_.id,
                    parent_id=parent_id,
                    name=name,
                    name_norm=name_norm,
                    sort_order=len(siblings),
                    default_category=DocumentCategory(item["category"]) if item.get("category") else None,
                    sensitive_default=bool(item.get("sensitive", False)) and index == len(parts) - 1,
                )
                session.add(folder)
                session.flush()
                existing.append(folder)
                by_parent_and_name[key] = folder
                added += 1
                if on_create is not None:
                    on_create(folder)
            parent_id = folder.id
    if commit:
        session.commit()
    return added


def set_folder_defaults(
    session: Session,
    folder: Folder,
    default_category: str | None,
    sensitive_default: bool,
) -> Folder:
    if default_category:
        try:
            folder.default_category = DocumentCategory(default_category)
        except ValueError as exc:
            raise ValueError("Catégorie par défaut invalide.") from exc
    else:
        folder.default_category = None
    folder.sensitive_default = sensitive_default
    session.add(folder)
    session.commit()
    return folder
