import hashlib
import mimetypes
import os
import tempfile
import zipfile
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from PIL import Image
from sqlalchemy import func
from sqlmodel import Session, select

from app.models import Document, DocumentCategory, DocumentTag, Folder, Photo, Tag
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


def document_path(data_dir: Path, sha256: str) -> Path:
    if len(sha256) != 64 or any(char not in "0123456789abcdef" for char in sha256):
        raise ValueError("Empreinte de fichier invalide.")
    return data_dir / "files" / sha256[:2] / sha256


def store_stream(
    source: BinaryIO,
    data_dir: Path,
    max_size_bytes: int,
    expected_mime: str | None = None,
) -> tuple[str, int, Path, bool]:
    files_dir = data_dir / "files"
    files_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    prefix = bytearray()
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=".upload-", dir=files_dir, delete=False
        ) as temporary:
            temp_path = Path(temporary.name)
            while True:
                chunk = source.read(CHUNK_SIZE)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_size_bytes:
                    raise ValueError("Le fichier dépasse la taille maximale autorisée.")
                if len(prefix) < 1024:
                    prefix.extend(chunk[: 1024 - len(prefix)])
                digest.update(chunk)
                temporary.write(chunk)
            temporary.flush()
            os.fsync(temporary.fileno())

        if expected_mime is not None:
            validate_content_signature(expected_mime, bytes(prefix))
        sha256 = digest.hexdigest()
        destination = document_path(data_dir, sha256)
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(temp_path, destination)
            created = True
        except FileExistsError:
            created = False
        return sha256, size, destination, created
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def validate_content_signature(mime: str, prefix: bytes) -> None:
    signatures = {
        "application/pdf": (lambda data: b"%PDF-" in data[:1024], "PDF"),
        "image/jpeg": (lambda data: data.startswith(b"\xff\xd8\xff"), "JPEG"),
        "image/png": (lambda data: data.startswith(b"\x89PNG\r\n\x1a\n"), "PNG"),
        "image/gif": (lambda data: data.startswith((b"GIF87a", b"GIF89a")), "GIF"),
        "image/webp": (
            lambda data: len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP",
            "WebP",
        ),
        "image/bmp": (lambda data: data.startswith(b"BM"), "BMP"),
    }
    if mime in signatures and not signatures[mime][0](prefix):
        raise ValueError(f"Le contenu ne correspond pas au type {signatures[mime][1]}.")


def create_thumbnail(source_path: Path, data_dir: Path, sha256: str) -> None:
    target = data_dir / "thumbs" / f"{sha256}.jpg"
    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source_path) as image:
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
) -> tuple[Document | None, str]:
    display_name = safe_display_name(filename)
    mime = content_type_for(display_name)
    folder = session.get(Folder, folder_id) if folder_id is not None else None
    if folder_id is not None and (folder is None or folder.property_id != property_id):
        raise ValueError("Dossier de classement introuvable.")
    sha256, size, stored_path, created = store_stream(
        source, data_dir, max_size_bytes, expected_mime=mime
    )
    same_property = session.exec(
        select(Document).where(
            Document.property_id == property_id,
            Document.sha256 == sha256,
        )
    ).first()
    if same_property is not None:
        return None, f"already present: {display_name}"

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
        original_name=display_name,
        sha256=sha256,
        mime=mime,
        size_bytes=size,
        category=category,
        uploaded_by=uploaded_by,
        is_sensitive=sensitive,
    )
    session.add(document)
    session.commit()
    session.refresh(document)
    if mime in IMAGE_MIMES:
        try:
            create_thumbnail(stored_path, data_dir, sha256)
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            session.delete(document)
            session.commit()
            still_referenced = session.exec(
                select(Document.id).where(Document.sha256 == sha256).limit(1)
            ).first()
            if created and still_referenced is None:
                stored_path.unlink(missing_ok=True)
            raise ValueError(f"Impossible de créer la miniature : {exc}") from exc
    if elsewhere is not None:
        return document, f"{display_name} (fichier déjà utilisé dans un autre bien)"
    return document, f"{display_name} ajouté"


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
) -> tuple[list[Document], int]:
    query = select(Document).where(Document.property_id == property_id)
    if invoices_only:
        query = query.where(Document.category == DocumentCategory.INVOICES_WORKS)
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
    if search:
        query = query.where(Document.display_name.ilike(f"%{search[:100]}%"))
    if folder_ids is not None:
        query = query.where(Document.folder_id.in_(folder_ids)) if folder_ids else query.where(False)
    if sensitive_only:
        query = query.where(Document.is_sensitive.is_(True))

    sort_columns = {
        "date_desc": (Document.doc_date.desc(), Document.id.desc()),
        "date_asc": (Document.doc_date.asc(), Document.id.asc()),
        "name": (Document.display_name.collate("NOCASE"), Document.id),
        "amount_desc": (Document.amount_cents.desc(), Document.id.desc()),
        "category": (Document.category, Document.display_name.collate("NOCASE")),
    }
    if sort not in sort_columns:
        raise ValueError("Tri invalide.")
    total = session.exec(
        select(func.count()).select_from(query.order_by(None).subquery())
    ).one()
    page = max(1, page)
    documents = list(
        session.exec(
            query.order_by(*sort_columns[sort])
            .offset((page - 1) * PAGE_SIZE)
            .limit(PAGE_SIZE)
        ).all()
    )
    return documents, total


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

    document.display_name = display_name
    document.category = document_category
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
    return document


def delete_document(session: Session, document: Document, data_dir: Path) -> None:
    sha256 = document.sha256
    clear_document_index(session, document.id)
    session.delete(document)
    session.commit()
    still_referenced = session.exec(
        select(Document.id).where(Document.sha256 == sha256).limit(1)
    ).first()
    if still_referenced is None:
        (data_dir / "thumbs" / f"{sha256}.jpg").unlink(missing_ok=True)
        photo_referenced = session.exec(
            select(Photo.id).where(Photo.sha256 == sha256).limit(1)
        ).first()
        if photo_referenced is None:
            document_path(data_dir, sha256).unlink(missing_ok=True)


def create_zip(
    session: Session,
    property_id: int,
    document_ids: list[int],
    data_dir: Path,
) -> Path:
    if not document_ids or len(document_ids) > 500:
        raise ValueError("Sélectionnez entre 1 et 500 documents.")
    documents = list(
        session.exec(
            select(Document).where(
                Document.property_id == property_id,
                Document.id.in_(set(document_ids)),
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
                    with document_path(data_dir, document.sha256).open("rb") as source:
                        while chunk := source.read(CHUNK_SIZE):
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
            Document.category == DocumentCategory.INVOICES_WORKS,
            Document.doc_date.is_not(None),
        )
    ).all()
    totals: dict[int, int] = {}
    for doc_date, amount_cents in rows:
        totals[doc_date.year] = totals.get(doc_date.year, 0) + (amount_cents or 0)
    return dict(sorted(totals.items(), reverse=True))
