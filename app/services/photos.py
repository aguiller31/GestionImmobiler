import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

from PIL import Image, ImageOps
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, select

from app.models import Photo, Property
from app.services.documents import (
    content_type_for,
    safe_display_name,
)
from app.services import library


MAX_IMAGE_PIXELS = 40_000_000
DISPLAY_SIZE = (1600, 1600)
THUMBNAIL_SIZE = (320, 320)
IMAGE_MIMES = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
    "BMP": "image/bmp",
    "GIF": "image/gif",
}
ROOMS = {
    "kitchen": "Cuisine",
    "living_room": "Salon",
    "bedroom": "Chambre",
    "bathroom": "Salle de bains",
    "outdoor": "Extérieur",
    "move_in": "État des lieux d’entrée",
    "move_out": "État des lieux de sortie",
    "inspection": "Visite / inspection",
    "other": "Autre",
}
ROOM_ORDER = tuple(ROOMS)


def photo_derivative_path(data_dir: Path, sha256: str, kind: str) -> Path:
    if kind not in {"thumb", "display"}:
        raise ValueError("Type de photo dérivée invalide.")
    if len(sha256) != 64 or any(char not in "0123456789abcdef" for char in sha256):
        raise ValueError("Empreinte de fichier invalide.")
    return data_dir / "thumbs" / f"{sha256}-{kind}.jpg"


def _exif_taken_at(image: Image.Image) -> datetime | None:
    exif = image.getexif()
    value = exif.get(36867) or exif.get(306)
    if not value:
        return None
    try:
        return datetime.strptime(str(value), "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None


def _save_jpeg(image: Image.Image, target: Path, prefix: str, quality: int) -> None:
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=prefix, suffix=".jpg", dir=target.parent, delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
        image.save(temporary_path, format="JPEG", quality=quality)
        os.replace(temporary_path, target)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def create_photo_derivatives(
    source_path: Path, data_dir: Path, sha256: str
) -> tuple[datetime | None, int, int, str]:
    display_path = photo_derivative_path(data_dir, sha256, "display")
    thumbnail_path = photo_derivative_path(data_dir, sha256, "thumb")
    display_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        with Image.open(source_path) as source:
            format_name = source.format
            mime = IMAGE_MIMES.get(format_name or "")
            if mime is None:
                raise ValueError("Le format de cette image n’est pas pris en charge.")
            width, height = source.size
            if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
                raise ValueError("L’image dépasse la taille maximale autorisée.")
            taken_at = _exif_taken_at(source)
            orientation = source.getexif().get(274, 1)
            if orientation in (5, 6, 7, 8):
                width, height = height, width

            if display_path.is_file() and thumbnail_path.is_file():
                return taken_at, width, height, mime

            if format_name == "JPEG":
                source.draft("RGB", DISPLAY_SIZE)
            image = ImageOps.exif_transpose(source)
            image.thumbnail(DISPLAY_SIZE, Image.Resampling.LANCZOS)
            if image.mode in ("RGBA", "LA") or "transparency" in image.info:
                rgba = image.convert("RGBA")
                image = Image.new("RGB", rgba.size, "white")
                image.paste(rgba, mask=rgba.getchannel("A"))
            else:
                image = image.convert("RGB")

            if not display_path.is_file():
                _save_jpeg(image, display_path, ".photo-display-", 80)
            if not thumbnail_path.is_file():
                image.thumbnail(THUMBNAIL_SIZE, Image.Resampling.LANCZOS)
                _save_jpeg(image, thumbnail_path, ".photo-thumb-", 80)
            return taken_at, width, height, mime
    except (OSError, Image.DecompressionBombError, ZeroDivisionError, SyntaxError) as exc:
        raise ValueError(f"Impossible de traiter l’image : {exc or exc.__class__.__name__}") from exc


def upload_photo(
    session: Session,
    property_id: int,
    uploaded_by: int,
    filename: str,
    source: BinaryIO,
    data_dir: Path,
    max_size_bytes: int,
    room: str = "other",
    caption: str = "",
    *,
    library_root: Path | None = None,
) -> tuple[Photo | None, str]:
    filename = safe_display_name(filename)
    expected_mime = content_type_for(filename)
    if expected_mime not in IMAGE_MIMES.values():
        raise ValueError("Seules les images sont acceptées.")
    if not isinstance(room, str) or not room.strip() or len(room) > 50:
        raise ValueError("La pièce sélectionnée est invalide.")
    room = room.strip()
    caption = caption.strip()
    if len(caption) > 500:
        raise ValueError("La légende ne peut pas dépasser 500 caractères.")

    property_ = session.get(Property, property_id)
    if property_ is None:
        raise ValueError("Bien introuvable.")
    root = Path(library_root or data_dir / "library").resolve()
    sha256, size, stored_path, mtime_ns = library.save_upload(
        source,
        session,
        property_,
        None,
        filename,
        max_size_bytes,
        photo_room=room,
        expected_mime=expected_mime,
        library_root=root,
    )
    existing = session.exec(
        select(Photo).where(
            Photo.property_id == property_id,
            Photo.sha256 == sha256,
            Photo.trashed_at.is_(None),
        )
    ).first()
    if existing is not None:
        stored_path.unlink(missing_ok=True)
        return existing, f"already present: {filename}"

    try:
        taken_at, width, height, mime = create_photo_derivatives(
            stored_path, data_dir, sha256
        )
        if mime != expected_mime:
            raise ValueError("Le contenu ne correspond pas au type de fichier annoncé.")
        has_cover = session.exec(
            select(Photo.id)
            .where(
                Photo.property_id == property_id,
                Photo.is_cover.is_(True),
                Photo.trashed_at.is_(None),
            )
            .limit(1)
        ).first()
        photo = Photo(
            property_id=property_id,
            room=room,
            caption=caption,
            taken_at=taken_at,
            sha256=sha256,
            original_name=stored_path.name,
            rel_path=stored_path.relative_to(root).as_posix(),
            file_status="ok",
            size_bytes=size,
            mtime_ns=mtime_ns,
            mime=mime,
            width=width,
            height=height,
            uploaded_by=uploaded_by,
            is_cover=has_cover is None,
        )
        session.add(photo)
        session.commit()
        session.refresh(photo)
    except (SQLAlchemyError, ValueError):
        session.rollback()
        still_referenced = session.exec(
            select(Photo.id).where(Photo.sha256 == sha256).limit(1)
        ).first()
        if still_referenced is None:
            photo_derivative_path(data_dir, sha256, "thumb").unlink(missing_ok=True)
            photo_derivative_path(data_dir, sha256, "display").unlink(missing_ok=True)
        if still_referenced is None:
            stored_path.unlink(missing_ok=True)
        raise
    return photo, f"{filename} ajouté"


def list_photo_groups(
    session: Session, property_id: int
) -> list[tuple[str, list[Photo]]]:
    photos = session.exec(
        select(Photo)
        .where(
            Photo.property_id == property_id,
            Photo.trashed_at.is_(None),
        )
        .order_by(Photo.taken_at.desc().nullslast(), Photo.id.desc())
    ).all()
    grouped: dict[str, list[Photo]] = {}
    for photo in photos:
        grouped.setdefault(photo.room, []).append(photo)
    return [
        (room, grouped[room])
        for room in ROOM_ORDER
        if room in grouped
    ] + [
        (room, items)
        for room, items in grouped.items()
        if room not in ROOMS
    ]


def update_photo(
    session: Session,
    photo: Photo,
    room: str,
    caption: str,
    library_root: Path | None = None,
) -> Photo:
    if not isinstance(room, str) or not room.strip() or len(room) > 50:
        raise ValueError("La pièce sélectionnée est invalide.")
    room = room.strip()
    caption = caption.strip()
    if len(caption) > 500:
        raise ValueError("La légende ne peut pas dépasser 500 caractères.")
    if room != photo.room and photo.rel_path:
        try:
            library.move_photo_to_room(session, photo, room, library_root)
        except FileNotFoundError:
            # The original is missing on disk (moved outside the app): keep the
            # database consistent; the library scan will reconcile the file.
            session.rollback()
            photo.file_status = "missing"
    photo.room = room
    photo.caption = caption
    session.add(photo)
    session.commit()
    session.refresh(photo)
    return photo


def move_photo_to_property(
    session: Session,
    photo: Photo,
    target: Property,
    room: str | None = None,
    library_root: Path | None = None,
) -> Photo:
    """Reassign a photo to another property: the original moves to the target's
    ``Photos/<room>`` directory and the cover flags of both properties stay valid.
    Links that only make sense for the old property (listing selection, inventory
    item) are removed; photos used as inspection evidence cannot be moved."""
    from app.models import InspectionPhoto, InventoryItemPhoto, ListingPhoto

    if target.id == photo.property_id:
        return update_photo(session, photo, room or photo.room, photo.caption, library_root)
    if target.archived:
        raise ValueError("Le bien de destination est archivé.")
    room = (room or photo.room).strip()
    if not room or len(room) > 50:
        raise ValueError("La pièce sélectionnée est invalide.")
    used_in_inspection = session.exec(
        select(InspectionPhoto.id).where(InspectionPhoto.photo_id == photo.id).limit(1)
    ).first()
    if used_in_inspection is not None:
        raise ValueError("Cette photo sert de preuve dans un état des lieux : elle ne peut pas changer de bien.")
    duplicate = session.exec(
        select(Photo.id).where(
            Photo.property_id == target.id,
            Photo.sha256 == photo.sha256,
            Photo.trashed_at.is_(None),
        )
    ).first()
    if duplicate is not None:
        raise ValueError("Cette photo existe déjà dans le bien de destination.")

    source_property_id = photo.property_id
    old_rel_path = photo.rel_path
    if photo.rel_path:
        name = Path(photo.rel_path).name
        new_rel_path = library.photo_rel_path(target, room, name, library_root)
        source_path = library.resolve(photo.rel_path, library_root)
        if source_path.is_file():
            target_path = library.resolve(new_rel_path, library_root)
            target_path.parent.mkdir(parents=True, exist_ok=True)
            os.replace(source_path, target_path)
            stat = target_path.stat()
            photo.rel_path = new_rel_path
            photo.size_bytes = stat.st_size
            photo.mtime_ns = stat.st_mtime_ns
        else:
            photo.file_status = "missing"
    for model in (ListingPhoto, InventoryItemPhoto):
        for link in session.exec(select(model).where(model.photo_id == photo.id)).all():
            session.delete(link)
    was_cover = photo.is_cover
    target_has_cover = session.exec(
        select(Photo.id).where(
            Photo.property_id == target.id, Photo.is_cover.is_(True), Photo.trashed_at.is_(None)
        )
    ).first()
    photo.property_id = target.id
    photo.room = room
    photo.is_cover = target_has_cover is None
    session.add(photo)
    if was_cover:
        replacement = session.exec(
            select(Photo)
            .where(
                Photo.property_id == source_property_id,
                Photo.id != photo.id,
                Photo.trashed_at.is_(None),
            )
            .order_by(Photo.taken_at.desc().nullslast(), Photo.id.desc())
        ).first()
        if replacement is not None:
            replacement.is_cover = True
            session.add(replacement)
    try:
        session.commit()
    except Exception:
        session.rollback()
        if old_rel_path and photo.rel_path != old_rel_path:
            moved = library.resolve(new_rel_path, library_root)
            if moved.is_file():
                original = library.resolve(old_rel_path, library_root)
                original.parent.mkdir(parents=True, exist_ok=True)
                os.replace(moved, original)
        raise
    session.refresh(photo)
    return photo


def set_cover_photo(session: Session, property_id: int, photo_id: int) -> Photo:
    photos = session.exec(
        select(Photo).where(
            Photo.property_id == property_id, Photo.trashed_at.is_(None)
        )
    ).all()
    selected = next((photo for photo in photos if photo.id == photo_id), None)
    if selected is None:
        raise LookupError("Photo introuvable")
    for photo in photos:
        photo.is_cover = photo.id == photo_id
        session.add(photo)
    session.commit()
    session.refresh(selected)
    return selected


def delete_photo(
    session: Session,
    photo: Photo,
    data_dir: Path,
    library_root: Path | None = None,
) -> None:
    property_id = photo.property_id
    was_cover = photo.is_cover
    if was_cover:
        replacement = session.exec(
            select(Photo)
            .where(
                Photo.property_id == property_id,
                Photo.id != photo.id,
                Photo.trashed_at.is_(None),
            )
            .order_by(Photo.taken_at.desc().nullslast(), Photo.id.desc())
        ).first()
        if replacement is not None:
            replacement.is_cover = True
            session.add(replacement)
    photo.is_cover = False
    root = Path(library_root or data_dir / "library").resolve()
    library.move_to_trash(session, photo, data_dir, root)
