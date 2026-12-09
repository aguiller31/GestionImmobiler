import mimetypes
import os
import tempfile
import zipfile
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from PIL import Image
from sqlalchemy import func
from sqlmodel import Session, select

from app.models import INVOICE_CATEGORIES, Document, DocumentCategory, DocumentTag, Folder, Photo, Property, Tag
from app.services import library
from app.services.text_index import clear_document_index


CHUNK_SIZE = 1024 * 1024
PAGE_SIZE = 20
IMAGE_MIMES = {"image/jpeg", "image/png", "image/gif", "image/webp", "image/bmp"}
ALLOWED_MIMES = IMAGE_MIMES | {
    "application/pdf",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-powerpoint",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.oasis.opendocument.text",
    "application/vnd.oasis.opendocument.spreadsheet",
    "text/plain",
    "text/csv",
}


def safe_display_name(filename: str) -> str:
    name = str(filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not name or name in {".", ".."} or "\x00" in name:
        raise ValueError("Le nom du fichier est invalide.")
    if len(name) > 200:
        raise ValueError("Le nom du fichier ne peut pas dépasser 200 caractères.")
    return name


def content_type_for(filename: str) -> str:
    mime, _encoding = mimetypes.guess_type(filename, strict=False)
    mime = mime or "application/octet-stream"
    if mime not in ALLOWED_MIMES:
        raise ValueError("Ce type de fichier n’est pas pris en charge.")
    return mime


def create_thumbnail(source_path: Path, data_dir: Path, sha256: str) -> None:
    target = data_dir / "thumbs" / f"{sha256}.jpg"
    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source_path) as image:
        if image.width <= 0 or image.height <= 0:
            raise ValueError("Image illisible : dimensions nulles.")
        if image.width * image.height > 20_000_000:
            raise ValueError("L’image est trop grande pour générer une miniature.")
        image.thumbnail((320, 320))
        if image.mode in ("RGBA", "LA"):
            background = Image.new("RGB", image.size, "white")
            background.paste(image, mask=image.getchannel("A"))
            image = background
        else:
            image = image.convert("RGB")
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix=".thumb-", suffix=".jpg",
                dir=target.parent, delete=False
            ) as temporary:
                temp_path = Path(temporary.name)
            image.save(temp_path, format="JPEG")
            os.replace(temp_path, target)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)


def upload_document(
    session: Session,
    property_id: int,
    uploaded_by: int,
    filename: str,
    source: BinaryIO,
    data_dir: Path,
    max_size_bytes: int,
    folder_id: int | None = None,
    *,
    library_root: Path | None = None,
    add_duplicate: bool = False,
) -> tuple[Document | None, str]:
    display_name = safe_display_name(filename)
    mime = content_type_for(display_name)
    property_ = session.get(Property, property_id)
    if property_ is None:
        raise ValueError("Bien introuvable.")
    folder = session.get(Folder, folder_id) if folder_id is not None else None
    if folder_id is not None and (folder is None or folder.property_id != property_id):
        raise ValueError("Dossier de classement introuvable.")
    root = Path(library_root or data_dir / "library").resolve()
    sha256, size, stored_path, mtime_ns = library.save_upload(
        source,
        session,
        property_,
        folder,
        display_name,
        max_size_bytes,
        expected_mime=mime,
        library_root=root,
    )
    same_property = session.exec(
        select(Document).where(
            Document.property_id == property_id,
            Document.sha256 == sha256,
            Document.trashed_at.is_(None),
        )
    ).first()
    if same_property is not None and not add_duplicate:
        stored_path.unlink(missing_ok=True)
        return None, f"déjà présent : {same_property.display_name}"

    elsewhere = session.exec(
        select(Document.id).where(Document.sha256 == sha256)
    ).first()
    category = DocumentCategory.OTHER
    sensitive = False
    if folder is not None:
        from app.services.folders import effective_defaults

        default_category, sensitive = effective_defaults(session, folder)
        category = default_category or category
    document = Document(
        property_id=property_id,
        folder_id=folder_id,
        display_name=display_name,
        original_name=stored_path.name,
        sha256=sha256,
        rel_path=stored_path.relative_to(root).as_posix(),
        file_status="ok",
        mime=mime,
        size_bytes=size,
        mtime_ns=mtime_ns,
        category=category,
        uploaded_by=uploaded_by,
        is_sensitive=sensitive,
    )
    session.add(document)
    try:
        session.commit()
    except Exception:
        session.rollback()
        stored_path.unlink(missing_ok=True)
        raise
    session.refresh(document)
    if mime in IMAGE_MIMES:
        try:
            create_thumbnail(stored_path, data_dir, sha256)
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            session.delete(document)
            session.commit()
            stored_path.unlink(missing_ok=True)
            raise ValueError(f"Impossible de créer la miniature : {exc}") from exc
    from app.services import contact_rules  # noqa: PLC0415

    contact_rules.apply_safely(session, [document])
    if same_property is not None:
        return document, f"{display_name} ajouté comme doublon"
    if elsewhere is not None:
        return document, f"{display_name} (contenu déjà présent dans un autre bien)"
    return document, f"{display_name} ajouté"


SELECT_ALL_LIMIT = 2000  # "select every matching document" stays a reasonable request

_SORT_COLUMNS = {
    "date_desc": (Document.doc_date.desc(), Document.id.desc()),
    "date_asc": (Document.doc_date.asc(), Document.id.asc()),
    "name": (Document.display_name.collate("NOCASE"), Document.id),
    "name_desc": (Document.display_name.collate("NOCASE").desc(), Document.id.desc()),
    "amount_desc": (Document.amount_cents.desc(), Document.id.desc()),
    "amount_asc": (Document.amount_cents.asc(), Document.id.asc()),
    "category": (Document.category, Document.display_name.collate("NOCASE")),
}


MAX_SEARCH_WORDS = 8


def search_words(search: str) -> list[str]:
    """The words of a document search, folded (case, accents) and at most eight."""
    from app.services.text import normalize  # noqa: PLC0415

    return [word for word in normalize(search[:100]).split() if word][:MAX_SEARCH_WORDS]


def search_condition(search: str, *, property_name=None):
    """Every word of ``search`` SHALL be found, in any order, in the document's name, file name,
    supplier, notes, category or one of its tags (and the property's name, when given), whatever
    the case and accents. None when there is nothing to search."""
    from sqlalchemy import and_, or_  # noqa: PLC0415

    words = search_words(search)
    if not words:
        return None
    from app.services.text import normalize  # noqa: PLC0415

    def has(column, word):
        return func.instr(func.fold(column), word) > 0

    conditions = []
    for word in words:
        categories = [item for item in DocumentCategory if word in normalize(item.value)]
        tagged = (select(DocumentTag.document_id).join(Tag, Tag.id == DocumentTag.tag_id)
                  .where(func.instr(func.fold(Tag.name), word) > 0))
        options = [has(Document.display_name, word), has(Document.original_name, word),
                   has(Document.supplier, word), has(Document.notes, word), Document.id.in_(tagged)]
        if categories:
            options.append(Document.category.in_(categories))
        if property_name is not None:
            options.append(has(property_name, word))
        conditions.append(or_(*options))
    return and_(*conditions)


FILE_TYPES = {"pdf": "PDF", "image": "Images", "other": "Autres"}


@dataclass(frozen=True)
class ColumnFilters:
    """The filters typed in the columns of a document table: name, file type, date range,
    supplier and amount range. Values are kept as typed so the form shows them back."""

    name: str = ""
    file_type: str = ""
    date_from: str = ""
    date_to: str = ""
    supplier: str = ""
    amount_min: str = ""
    amount_max: str = ""

    @classmethod
    def from_query(cls, params) -> "ColumnFilters":
        return cls(**{field: str(params.get(field, "") or "").strip()[:100] for field in cls.__dataclass_fields__})

    def items(self) -> dict[str, str]:
        """The non-empty filters, for links that keep them."""
        return {key: value for key, value in asdict(self).items() if value}

    def __bool__(self) -> bool:
        return bool(self.items())

    def conditions(self) -> list:
        """SQL conditions on Document; ValueError on a malformed date, amount or type."""
        from sqlalchemy import and_, or_  # noqa: PLC0415

        from app.services.tenancy import _parse_money  # noqa: PLC0415

        found = []
        for word in search_words(self.name):
            found.append(or_(func.instr(func.fold(Document.display_name), word) > 0,
                             func.instr(func.fold(Document.original_name), word) > 0))
        for word in search_words(self.supplier):
            found.append(func.instr(func.fold(Document.supplier), word) > 0)
        if self.file_type == "pdf":
            found.append(Document.mime == "application/pdf")
        elif self.file_type == "image":
            found.append(Document.mime.like("image/%"))
        elif self.file_type == "other":
            found.append(and_(Document.mime != "application/pdf", Document.mime.not_like("image/%")))
        elif self.file_type:
            raise ValueError("Type de fichier invalide.")
        for raw, label, compare in ((self.date_from, "Date de début", Document.doc_date.__ge__),
                                    (self.date_to, "Date de fin", Document.doc_date.__le__)):
            if raw:
                try:
                    found.append(compare(date.fromisoformat(raw)))
                except ValueError as exc:
                    raise ValueError(f"{label} invalide.") from exc
        for raw, label, compare in ((self.amount_min, "montant minimum", Document.amount_cents.__ge__),
                                    (self.amount_max, "montant maximum", Document.amount_cents.__le__)):
            if raw:
                cents = _parse_money("".join(raw.split()).replace("€", ""), label)
                found.append(compare(cents))
        return found


def _documents_query(
    property_id: int,
    category: str = "",
    tag: str = "",
    year: str = "",
    search: str = "",
    invoices_only: bool = False,
    tags: list[str] | None = None,
    folder_ids: list[int] | None = None,
    sensitive_only: bool = False,
    unclassified: bool = False,
    column_filters: ColumnFilters | None = None,
    columns=(Document,),
    document_ids: list[int] | None = None,
):
    query = select(*columns).where(
        Document.property_id == property_id,
        Document.trashed_at.is_(None),
    )
    if invoices_only:
        query = query.where(Document.category.in_(INVOICE_CATEGORIES))
    elif category:
        try:
            query = query.where(Document.category == DocumentCategory(category))
        except ValueError as exc:
            raise ValueError("Catégorie invalide.") from exc
    if tags:
        matching_ids = (
            select(DocumentTag.document_id)
            .join(Tag, Tag.id == DocumentTag.tag_id)
            .where(Tag.name.in_(tags))
            .group_by(DocumentTag.document_id)
            .having(func.count(func.distinct(Tag.name)) == len(set(tags)))
        )
        query = query.where(Document.id.in_(matching_ids))
    elif tag:
        query = (
            query.join(DocumentTag, DocumentTag.document_id == Document.id)
            .join(Tag, Tag.id == DocumentTag.tag_id)
            .where(Tag.name == tag)
            .distinct()
        )
    if year:
        if len(year) != 4 or not year.isdigit():
            raise ValueError("Année invalide.")
        query = query.where(func.strftime("%Y", Document.doc_date) == year)
    condition = search_condition(search) if search else None
    if condition is not None:
        query = query.where(condition)
    if unclassified:
        query = query.where(Document.folder_id.is_(None))
    elif folder_ids is not None:
        query = query.where(Document.folder_id.in_(folder_ids)) if folder_ids else query.where(False)
    if sensitive_only:
        query = query.where(Document.is_sensitive.is_(True))
    if document_ids is not None:
        query = query.where(Document.id.in_(document_ids))
    for condition in (column_filters.conditions() if column_filters else []):
        query = query.where(condition)
    return query


def list_documents(
    session: Session,
    property_id: int,
    category: str = "",
    tag: str = "",
    year: str = "",
    search: str = "",
    sort: str = "date_desc",
    page: int = 1,
    invoices_only: bool = False,
    tags: list[str] | None = None,
    folder_ids: list[int] | None = None,
    sensitive_only: bool = False,
    unclassified: bool = False,
    column_filters: ColumnFilters | None = None,
    document_ids: list[int] | None = None,
) -> tuple[list[Document], int]:
    if sort not in _SORT_COLUMNS:
        raise ValueError("Tri invalide.")
    query = _documents_query(
        property_id, category, tag, year, search, invoices_only, tags, folder_ids,
        sensitive_only, unclassified, column_filters, document_ids=document_ids,
    )
    total = session.exec(
        select(func.count()).select_from(query.order_by(None).subquery())
    ).one()
    page = max(1, page)
    documents = list(
        session.exec(
            query.order_by(*_SORT_COLUMNS[sort])
            .offset((page - 1) * PAGE_SIZE)
            .limit(PAGE_SIZE)
        ).all()
    )
    return documents, total


def matching_document_ids(session: Session, property_id: int, **filters) -> list[int]:
    """Ids of every document matching the list filters (all pages), for
    "select all"; at most SELECT_ALL_LIMIT."""
    filters.pop("sort", None)
    filters.pop("page", None)
    query = _documents_query(property_id, columns=(Document.id,), **filters)
    return list(session.exec(query.order_by(Document.id).limit(SELECT_ALL_LIMIT)).all())


def list_user_documents(
    session: Session,
    property_ids: list[int],
    *,
    property_id: int | None = None,
    category: str = "",
    search: str = "",
    origin: str = "",
    sort: str = "date_desc",
    page: int = 1,
    tag: str = "",
    page_size: int | None = None,
    column_filters: ColumnFilters | None = None,
    folder_ids: list[int] | None = None,
) -> tuple[list[tuple[Document, str]], int]:
    """Documents of every property the user belongs to, with the property name.

    ``origin="email"`` keeps only e-mail attachments (documents linked to an
    interaction). Two queries (count + page), whatever the number of properties.
    """
    query = _user_documents_query(property_ids, property_id=property_id, category=category, search=search,
                                  origin=origin, tag=tag, column_filters=column_filters, folder_ids=folder_ids)
    if query is None:
        return [], 0
    sort_columns = {
        "date_desc": (Document.doc_date.desc(), Document.id.desc()),
        "date_asc": (Document.doc_date.asc(), Document.id.asc()),
        "name": (Document.display_name.collate("NOCASE"), Document.id),
        "name_desc": (Document.display_name.collate("NOCASE").desc(), Document.id.desc()),
        "property": (Property.name.collate("NOCASE"), Document.doc_date.desc()),
        "category": (Document.category, Document.display_name.collate("NOCASE")),
        "recent": (Document.id.desc(),),
    }
    if sort not in sort_columns:
        raise ValueError("Tri invalide.")
    total = session.exec(
        select(func.count()).select_from(query.order_by(None).subquery())
    ).one()
    page = max(1, page)
    size = page_size or PAGE_SIZE
    rows = session.exec(
        query.order_by(*sort_columns[sort])
        .offset((page - 1) * size)
        .limit(size)
    ).all()
    return [(document, name) for document, name in rows], total


def _user_documents_query(property_ids: list[int], *, property_id: int | None = None, category: str = "",
                          search: str = "", origin: str = "", tag: str = "",
                          column_filters: ColumnFilters | None = None, folder_ids: list[int] | None = None):
    """The search of the page of all documents, as a query on (Document, property name); None when
    the user has no property. ``folder_ids`` keeps the documents of those folders."""
    from app.models import InteractionDocument

    if property_id is not None:
        if property_id not in property_ids:
            raise ValueError("Bien introuvable.")
        property_ids = [property_id]
    if not property_ids:
        return None
    query = (
        select(Document, Property.name)
        .join(Property, Property.id == Document.property_id)
        .where(Document.property_id.in_(property_ids), Document.trashed_at.is_(None))
    )
    if category:
        try:
            query = query.where(Document.category == DocumentCategory(category))
        except ValueError as exc:
            raise ValueError("Catégorie invalide.") from exc
    condition = search_condition(search, property_name=Property.name) if search else None
    if condition is not None:
        query = query.where(condition)
    if tag:
        query = query.where(Document.id.in_(
            select(DocumentTag.document_id).join(Tag, Tag.id == DocumentTag.tag_id).where(Tag.name == tag[:100])))
    if origin == "email":
        query = query.where(
            Document.id.in_(select(InteractionDocument.document_id))
        )
    elif origin:
        raise ValueError("Origine invalide.")
    for condition in (column_filters.conditions() if column_filters else []):
        query = query.where(condition)
    if folder_ids is not None:
        query = query.where(Document.folder_id.in_(folder_ids))
    return query


def matching_user_document_ids(session: Session, property_ids: list[int], **filters) -> list[int]:
    """Ids of every document the search of all documents finds (all pages, SELECT_ALL_LIMIT at most)."""
    query = _user_documents_query(property_ids, **filters)
    if query is None:
        return []
    return list(session.execute(
        query.with_only_columns(Document.id).order_by(Document.id).limit(SELECT_ALL_LIMIT)).scalars().all())


def folder_with_subfolders(session: Session, folder_id: int, property_ids: list[int]) -> tuple[int, list[int]]:
    """(property id, ids of the folder and of every folder under it); LookupError when the folder
    is not one of these properties'. One query."""
    folder = session.get(Folder, folder_id)
    if folder is None or folder.property_id not in property_ids:
        raise LookupError("Dossier introuvable.")
    children: dict[int | None, list[int]] = {}
    for item_id, parent_id in session.exec(
            select(Folder.id, Folder.parent_id).where(Folder.property_id == folder.property_id)).all():
        children.setdefault(parent_id, []).append(item_id)
    found, pending = [], [folder.id]
    while pending:
        current = pending.pop()
        found.append(current)
        pending.extend(children.get(current, []))
    return folder.property_id, found


def list_user_tags(session: Session, property_ids: list[int]) -> list[str]:
    """Tag names used on the documents of these properties (one query)."""
    if not property_ids:
        return []
    return list(session.exec(
        select(Tag.name).join(DocumentTag, DocumentTag.tag_id == Tag.id)
        .join(Document, Document.id == DocumentTag.document_id)
        .where(Document.property_id.in_(property_ids), Document.trashed_at.is_(None))
        .group_by(Tag.name).order_by(Tag.name.collate("NOCASE"))
    ).all())


def list_property_tags(session: Session, property_id: int) -> list[str]:
    return list(
        session.exec(
            select(Tag.name)
            .join(DocumentTag, DocumentTag.tag_id == Tag.id)
            .join(Document, Document.id == DocumentTag.document_id)
            .where(Document.property_id == property_id)
            .group_by(Tag.name)
            .order_by(func.count(DocumentTag.document_id).desc(), Tag.name.collate("NOCASE"))
        ).all()
    )


def list_document_tags(session: Session, document_id: int) -> list[str]:
    return list(
        session.exec(
            select(Tag.name)
            .join(DocumentTag, DocumentTag.tag_id == Tag.id)
            .where(DocumentTag.document_id == document_id)
            .order_by(Tag.name.collate("NOCASE"))
        ).all()
    )


def update_document(
    session: Session,
    document: Document,
    display_name: str,
    category: str,
    date_text: str,
    amount_text: str,
    supplier: str,
    notes: str,
    tags_text: str,
    *,
    rename_file: bool = True,
    library_root: Path | None = None,
) -> Document:
    display_name = safe_display_name(display_name)
    if len(display_name) > 200:
        raise ValueError("Le nom affiché ne peut pas dépasser 200 caractères.")
    try:
        document_category = DocumentCategory(category)
    except ValueError as exc:
        raise ValueError("Catégorie invalide.") from exc
    try:
        doc_date = date.fromisoformat(date_text) if date_text else None
    except ValueError as exc:
        raise ValueError("La date est invalide.") from exc
    try:
        amount = Decimal(amount_text.replace(",", ".")) if amount_text else None
        if amount is not None and (not amount.is_finite() or amount < 0):
            raise ValueError
        amount_cents = (
            int((amount * 100).quantize(Decimal("1"))) if amount is not None else None
        )
        if amount_cents is not None and amount_cents > 9_223_372_036_854_775_807:
            raise ValueError
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Le montant doit être un nombre positif valide.") from exc
    supplier = supplier.strip() or None
    notes = notes.strip() or None
    if len(supplier or "") > 200 or len(notes or "") > 10_000:
        raise ValueError("Le fournisseur ou les notes sont trop longs.")
    if len(tags_text) > 1_000:
        raise ValueError("La liste des tags est trop longue.")
    tag_names = list(dict.fromkeys(item.strip() for item in tags_text.split(",")))
    tag_names = [name for name in tag_names if name]
    if any(len(name) > 100 for name in tag_names):
        raise ValueError("Un tag ne peut pas dépasser 100 caractères.")

    if rename_file and document.rel_path:
        library.rename_document(
            session, document, display_name, rename_file=True, library_root=library_root
        )
    document.display_name = display_name
    document.category = document_category
    if doc_date is None:
        # No date given: the import date, as for a new document (models.Document).
        document.doc_date = document.uploaded_at.date() if document.uploaded_at else date.today()
        document.date_is_default = True
    else:
        document.date_is_default = document.date_is_default and doc_date == document.doc_date
        document.doc_date = doc_date
    document.amount_cents = amount_cents
    document.supplier = supplier
    document.notes = notes
    for relation in session.exec(
        select(DocumentTag).where(DocumentTag.document_id == document.id)
    ).all():
        session.delete(relation)
    session.flush()
    for name in tag_names:
        tag = session.exec(select(Tag).where(Tag.name == name)).first()
        if tag is None:
            tag = Tag(name=name)
            session.add(tag)
            session.flush()
        session.add(DocumentTag(document_id=document.id, tag_id=tag.id))
    session.add(document)
    session.commit()
    session.refresh(document)
    from app.services import contact_rules  # noqa: PLC0415

    contact_rules.apply_safely(session, [document])
    return document


def delete_document(
    session: Session,
    document: Document,
    data_dir: Path,
    library_root: Path | None = None,
) -> None:
    clear_document_index(session, document.id)
    root = Path(library_root or data_dir / "library").resolve()
    library.delete_document(session, document, data_dir, root)


def create_zip(
    session: Session,
    property_id: int,
    document_ids: list[int],
    data_dir: Path,
    library_root: Path | None = None,
) -> Path:
    if not document_ids or len(document_ids) > 500:
        raise ValueError("Sélectionnez entre 1 et 500 documents.")
    documents = list(
        session.exec(
            select(Document).where(
                Document.property_id == property_id,
                Document.id.in_(set(document_ids)),
                Document.trashed_at.is_(None),
            )
        ).all()
    )
    if len(documents) != len(set(document_ids)):
        raise ValueError("La sélection contient un document invalide.")
    data_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="wb", suffix=".zip", prefix="documents-", dir=data_dir, delete=False
    ) as temporary:
        zip_path = Path(temporary.name)
    used_names: set[str] = set()
    completed = False
    try:
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as archive:
            for document in documents:
                display_name = safe_display_name(document.display_name)
                path = PurePosixPath(display_name)
                candidate = display_name
                number = 2
                while candidate.casefold() in used_names:
                    candidate = f"{path.stem} ({number}){path.suffix}"
                    number += 1
                used_names.add(candidate.casefold())
                with archive.open(candidate, "w") as member:
                    root = Path(library_root or data_dir / "library").resolve()
                    for chunk in library.stream_file(document, root):
                        member.write(chunk)
        completed = True
        return zip_path
    finally:
        if not completed:
            zip_path.unlink(missing_ok=True)


def invoices_by_year(session: Session, property_id: int) -> dict[int, int]:
    rows = session.exec(
        select(Document.doc_date, Document.amount_cents).where(
            Document.property_id == property_id,
            Document.category.in_(INVOICE_CATEGORIES),
            Document.doc_date.is_not(None),
            Document.trashed_at.is_(None),
        )
    ).all()
    totals: dict[int, int] = {}
    for doc_date, amount_cents in rows:
        totals[doc_date.year] = totals.get(doc_date.year, 0) + (amount_cents or 0)
    return dict(sorted(totals.items(), reverse=True))
