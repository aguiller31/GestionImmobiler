from __future__ import annotations

import hashlib
import logging
import os
import re
import tempfile
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta

from app.timeutil import utcnow
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import BinaryIO

from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, select

from app.config import settings
from app.models import Document, DocumentCategory, Folder, Photo, Property
from app.services.text import normalize

logger = logging.getLogger(__name__)


CHUNK_SIZE = 1024 * 1024
MAX_SEGMENT_LENGTH = 120
MAX_PATH_LENGTH = 240
SCAN_GRACE_SECONDS = 10
_RESERVED_NAME = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?$", re.I)
_IGNORED_FILES = {"thumbs.db", "desktop.ini"}
_scan_mutex = threading.Lock()
_file_write_lock = threading.Lock()
_scan_status_lock = threading.Lock()
_scan_status: dict[str, object] = {
    "running": False,
    "processed": 0,
    "total": 0,
    "summary": None,
    "error": None,
}
_periodic_stop: threading.Event | None = None
_periodic_thread: threading.Thread | None = None


def _root(library_root: Path | None = None) -> Path:
    return Path(library_root or settings.library_path).expanduser().resolve()


def sanitize_name(name: str) -> str:
    if not isinstance(name, str):
        name = str(name or "")
    name = unicodedata.normalize("NFC", name)
    name = "".join(
        "_"
        if char in '<>:"/\\|?*' or unicodedata.category(char) == "Cc"
        else char
        for char in name
    ).rstrip(" .")
    if not name or name in {".", ".."}:
        name = "sans-nom"

    suffix = Path(name).suffix
    stem = name[: -len(suffix)] if suffix else name
    if _RESERVED_NAME.fullmatch(name):
        stem = f"_{stem}"
    if len(suffix) >= MAX_SEGMENT_LENGTH:
        raise ValueError("L’extension du nom est trop longue.")
    stem = stem[: MAX_SEGMENT_LENGTH - len(suffix)].rstrip(" .") or "fichier"
    result = f"{stem}{suffix}"
    if _RESERVED_NAME.fullmatch(result):
        result = f"_{result}"
    if len(result) > MAX_SEGMENT_LENGTH:
        result = result[:MAX_SEGMENT_LENGTH].rstrip(" .") or "fichier"
    return result


def _shorten_for_path(directory: Path, name: str) -> str:
    name = sanitize_name(name)
    available = MAX_PATH_LENGTH - len(str(directory)) - 1
    if available < 1:
        raise ValueError("Le chemin de la bibliothèque dépasse la longueur maximale.")
    if len(name) <= available:
        return name
    suffix = Path(name).suffix
    if len(suffix) >= available:
        raise ValueError("Le chemin est trop long pour conserver l’extension.")
    stem = name[: -len(suffix)] if suffix else name
    stem = stem[: available - len(suffix)].rstrip(" .") or "fichier"
    return sanitize_name(f"{stem}{suffix}")


def unique_path(
    directory: Path,
    name: str,
    reserved_paths: set[str] | None = None,
    library_root: Path | None = None,
) -> Path:
    directory = Path(directory)
    root = _root(library_root)
    candidate_name = _shorten_for_path(directory, name)
    suffix = Path(candidate_name).suffix
    stem = candidate_name[: -len(suffix)] if suffix else candidate_name
    occupied = {
        normalize(path.name)
        for path in directory.iterdir()
        if path.name and path.exists()
    } if directory.is_dir() else set()
    reserved_names = {
        normalize(PurePosixPath(item).name)
        for item in (reserved_paths or set())
        if PurePosixPath(item).parent.as_posix()
        == directory.resolve().relative_to(root).as_posix()
    }
    number = 1
    while True:
        numbered = candidate_name if number == 1 else sanitize_name(
            f"{stem} ({number}){suffix}"
        )
        numbered = _shorten_for_path(directory, numbered)
        if (
            normalize(numbered) not in occupied
            and normalize(numbered) not in reserved_names
            and not (directory / numbered).exists()
        ):
            return directory / numbered
        number += 1


def _has_ignored_parent(path: Path, base: Path) -> bool:
    try:
        relative = path.relative_to(base)
    except ValueError:
        return True
    return any(_should_ignore(Path(part)) for part in relative.parts[:-1])


def resolve(rel_path: str, library_root: Path | None = None) -> Path:
    if not isinstance(rel_path, str) or not rel_path or "\\" in rel_path:
        raise ValueError("Chemin de bibliothèque invalide.")
    posix_path = PurePosixPath(rel_path)
    windows_path = PureWindowsPath(rel_path)
    if (
        posix_path.is_absolute()
        or windows_path.is_absolute()
        or windows_path.drive
        or any(part in {"", ".", ".."} for part in posix_path.parts)
    ):
        raise ValueError("Chemin de bibliothèque invalide.")
    root = _root(library_root)
    target = root.joinpath(*posix_path.parts).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError("Le chemin sort de la bibliothèque.") from exc
    return target


def legacy_hash_path(data_dir: Path, sha256: str) -> Path:
    if len(sha256) != 64 or any(char not in "0123456789abcdef" for char in sha256):
        raise ValueError("Empreinte de fichier invalide.")
    return Path(data_dir).resolve() / "files" / sha256[:2] / sha256


def property_directory(property_: Property, library_root: Path | None = None) -> Path:
    if (
        not property_.library_dir
        or "/" in property_.library_dir
        or "\\" in property_.library_dir
        or property_.library_dir in {".", ".."}
    ):
        raise ValueError("Le bien n’a pas de dossier de bibliothèque.")
    return resolve(property_.library_dir, library_root)


def allocate_property_directory(
    name: str,
    library_root: Path | None = None,
    reserved_names: set[str] | None = None,
) -> str:
    root = _root(library_root)
    reserved = {normalize(item) for item in (reserved_names or set())}
    candidate_name = sanitize_name(name)
    suffix = Path(candidate_name).suffix
    stem = candidate_name[: -len(suffix)] if suffix else candidate_name
    number = 1
    while True:
        candidate = candidate_name if number == 1 else sanitize_name(
            f"{stem} ({number}){suffix}"
        )
        directory = unique_path(root, candidate)
        if normalize(directory.name) not in reserved:
            break
        number += 1
    return directory.name


def _folder_names(session: Session, folder: Folder | None) -> list[str]:
    names: list[str] = []
    current = folder
    seen: set[int] = set()
    while current is not None:
        if current.id in seen:
            raise ValueError("L’arborescence des dossiers contient un cycle.")
        if current.id is not None:
            seen.add(current.id)
        names.append(sanitize_name(current.name))
        current = session.get(Folder, current.parent_id) if current.parent_id else None
    return list(reversed(names))


def document_rel_path(
    session: Session,
    property_: Property,
    folder: Folder | None,
    name: str,
    library_root: Path | None = None,
    reserved_paths: set[str] | None = None,
) -> str:
    directory = property_directory(property_, library_root)
    parts = _folder_names(session, folder) if folder is not None else ["_Non classés"]
    for part in parts:
        directory = directory / part
    root = _root(library_root)
    target = unique_path(directory, name, reserved_paths, root)
    return target.relative_to(root).as_posix()


def photo_rel_path(
    property_: Property,
    room: str,
    name: str,
    library_root: Path | None = None,
    reserved_paths: set[str] | None = None,
) -> str:
    root = _root(library_root)
    directory = property_directory(property_, library_root) / "Photos" / sanitize_name(room)
    target = unique_path(directory, name, reserved_paths, root)
    return target.relative_to(root).as_posix()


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


def save_upload(
    source: BinaryIO,
    session: Session,
    property_: Property,
    folder: Folder | None,
    original_name: str,
    max_size_bytes: int,
    *,
    photo_room: str | None = None,
    expected_mime: str | None = None,
    library_root: Path | None = None,
) -> tuple[str, int, Path, int]:
    with _file_write_lock:
        clean_name = sanitize_name(
            str(original_name or "").replace("\\", "/").rsplit("/", 1)[-1]
        )
        rel_path = (
            photo_rel_path(property_, photo_room, clean_name, library_root)
            if photo_room is not None
            else document_rel_path(session, property_, folder, clean_name, library_root)
        )
        target = resolve(rel_path, library_root)
        target.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        size = 0
        prefix = bytearray()
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                prefix=f"{target.name}.",
                suffix=".part",
                dir=target.parent,
                delete=False,
            ) as temporary:
                temporary_path = Path(temporary.name)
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
            os.replace(temporary_path, target)
            temporary_path = None
            stat = target.stat()
            return digest.hexdigest(), size, target, stat.st_mtime_ns
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)


def open_for_read(record: Document | Photo, library_root: Path | None = None):
    rel_path = getattr(record, "rel_path", None)
    if not rel_path or getattr(record, "file_status", "ok") != "ok":
        raise FileNotFoundError("Fichier introuvable")
    path = resolve(rel_path, library_root)
    try:
        return path.open("rb")
    except FileNotFoundError as exc:
        raise FileNotFoundError("Fichier introuvable") from exc


def stream_file(
    record: Document | Photo,
    library_root: Path | None = None,
    *,
    start: int = 0,
    end: int | None = None,
    chunk_size: int = CHUNK_SIZE,
) -> Iterator[bytes]:
    with open_for_read(record, library_root) as source:
        source.seek(start)
        remaining = end - start + 1 if end is not None else None
        while remaining is None or remaining > 0:
            chunk = source.read(
                chunk_size if remaining is None else min(chunk_size, remaining)
            )
            if not chunk:
                break
            if remaining is not None:
                remaining -= len(chunk)
            yield chunk


def _relative_parent(rel_path: str) -> tuple[str, str]:
    path = PurePosixPath(rel_path)
    return path.parent.as_posix(), path.name


def _move_with_rollback(
    session: Session,
    record: Document | Photo,
    target_rel_path: str,
    library_root: Path | None,
) -> None:
    old_rel_path = record.rel_path
    if not old_rel_path:
        raise FileNotFoundError("Fichier introuvable")
    source = resolve(old_rel_path, library_root)
    target = resolve(target_rel_path, library_root)
    if not source.is_file():
        raise FileNotFoundError("Fichier introuvable")
    target.parent.mkdir(parents=True, exist_ok=True)
    if source == target:
        return
    os.replace(source, target)
    stat = target.stat()
    record.rel_path = target_rel_path
    record.size_bytes = stat.st_size
    record.mtime_ns = stat.st_mtime_ns
    session.add(record)
    try:
        session.commit()
    except Exception:
        session.rollback()
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(target, source)
        raise


def move_document(
    session: Session,
    document: Document,
    folder: Folder | None,
    library_root: Path | None = None,
) -> Document:
    property_ = session.get(Property, document.property_id)
    if property_ is None or (folder is not None and folder.property_id != property_.id):
        raise ValueError("Bien ou dossier introuvable.")
    old_path = resolve(document.rel_path, library_root) if document.rel_path else None
    new_rel_path = document_rel_path(
        session, property_, folder, document.original_name, library_root
    )
    if old_path is not None:
        current_parent, _ = _relative_parent(document.rel_path)
        target_parent, _ = _relative_parent(new_rel_path)
        if current_parent == target_parent:
            new_rel_path = document.rel_path
    old_path = resolve(document.rel_path, library_root) if document.rel_path else None
    target = resolve(new_rel_path, library_root)
    if old_path is None or not old_path.is_file():
        raise FileNotFoundError("Fichier introuvable")
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(old_path, target)
    old_folder_id = document.folder_id
    document.rel_path = new_rel_path
    document.folder_id = folder.id if folder is not None else None
    stat = target.stat()
    document.size_bytes = stat.st_size
    document.mtime_ns = stat.st_mtime_ns
    session.add(document)
    try:
        session.commit()
    except Exception:
        session.rollback()
        document.folder_id = old_folder_id
        old_path.parent.mkdir(parents=True, exist_ok=True)
        os.replace(target, old_path)
        raise
    return document


def rename_document(
    session: Session,
    document: Document,
    new_name: str,
    *,
    rename_file: bool = True,
    library_root: Path | None = None,
) -> Document:
    clean_name = sanitize_name(new_name)
    old_name = document.original_name
    if rename_file and document.rel_path:
        if clean_name == PurePosixPath(document.rel_path).name:
            document.original_name = clean_name
            session.add(document)
            session.commit()
            return document
        parent = resolve(_relative_parent(document.rel_path)[0], library_root)
        target = unique_path(parent, clean_name)
        if target.name == Path(document.rel_path).name:
            document.original_name = clean_name
            session.add(document)
            session.commit()
            return document
        source = resolve(document.rel_path, library_root)
        if not source.is_file():
            raise FileNotFoundError("Fichier introuvable")
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, target)
        root = _root(library_root)
        document.rel_path = target.relative_to(root).as_posix()
        document.original_name = clean_name
        stat = target.stat()
        document.size_bytes = stat.st_size
        document.mtime_ns = stat.st_mtime_ns
        session.add(document)
        try:
            session.commit()
        except Exception:
            session.rollback()
            document.original_name = old_name
            source.parent.mkdir(parents=True, exist_ok=True)
            os.replace(target, source)
            raise
    else:
        return document
    return document


def _folder_path(session: Session, folder: Folder) -> str:
    return "/".join(_folder_names(session, folder))


def rename_folder(
    session: Session,
    folder: Folder,
    new_name: str,
    library_root: Path | None = None,
) -> Folder:
    clean_name = sanitize_name(new_name)
    property_ = session.get(Property, folder.property_id)
    if property_ is None:
        raise ValueError("Bien introuvable.")
    old_rel = f"{property_.library_dir}/{_folder_path(session, folder)}"
    parent = folder.parent_id and session.get(Folder, folder.parent_id)
    new_folder_path = "/".join(
        [*(_folder_names(session, parent) if parent else []), clean_name]
    )
    new_rel = f"{property_.library_dir}/{new_folder_path}"
    old_path = resolve(old_rel, library_root)
    if old_path.name == clean_name:
        return folder
    new_path = unique_path(old_path.parent, clean_name)
    if old_path.exists():
        os.replace(old_path, new_path)
    old_prefix = old_rel + "/"
    new_prefix = new_path.relative_to(
        _root(library_root)
    ).as_posix() + "/"
    descendants = session.exec(
        select(Folder).where(Folder.property_id == folder.property_id)
    ).all()
    descendant_ids = {folder.id}
    pending = {folder.id}
    while pending:
        children = [item for item in descendants if item.parent_id in pending]
        pending = {item.id for item in children} - descendant_ids
        descendant_ids.update(pending)
    records = session.exec(
        select(Document).where(
            Document.property_id == folder.property_id,
            Document.folder_id.in_(descendant_ids),
        )
    ).all()
    original_name, original_norm = folder.name, folder.name_norm
    folder.name = new_path.name
    from app.services.text import normalize as normalize_text

    folder.name_norm = normalize_text(folder.name)
    for record in records:
        if record.rel_path and record.rel_path.startswith(old_prefix):
            record.rel_path = new_prefix + record.rel_path[len(old_prefix):]
    session.add_all([folder, *records])
    try:
        session.commit()
    except SQLAlchemyError:
        session.rollback()
        folder.name, folder.name_norm = original_name, original_norm
        if new_path.exists():
            os.replace(new_path, old_path)
        raise
    return folder


def move_folder(
    session: Session,
    folder: Folder,
    parent: Folder | None,
    library_root: Path | None = None,
) -> Folder:
    if parent is not None and parent.property_id != folder.property_id:
        raise ValueError("Dossier parent introuvable.")
    old_relative = _folder_path(session, folder)
    parent_parts = _folder_names(session, parent) if parent else []
    new_relative = "/".join([*parent_parts, sanitize_name(folder.name)])
    if old_relative == new_relative:
        return folder
    property_ = session.get(Property, folder.property_id)
    if property_ is None:
        raise ValueError("Bien introuvable.")
    old_rel = f"{property_.library_dir}/{old_relative}"
    old_path = resolve(old_rel, library_root)
    target_parent = property_directory(property_, library_root)
    for part in parent_parts:
        target_parent = target_parent / part
    target_path = target_parent / sanitize_name(folder.name)
    if target_path.exists():
        raise ValueError("Un dossier de même nom existe déjà à cet emplacement.")
    if old_path.exists():
        target_path.parent.mkdir(parents=True, exist_ok=True)
        os.replace(old_path, target_path)
    old_prefix = old_rel + "/"
    root = _root(library_root)
    new_prefix = target_path.relative_to(root).as_posix() + "/"
    descendants = session.exec(
        select(Folder).where(Folder.property_id == folder.property_id)
    ).all()
    descendant_ids = {folder.id}
    pending = {folder.id}
    while pending:
        children = [item for item in descendants if item.parent_id in pending]
        pending = {item.id for item in children} - descendant_ids
        descendant_ids.update(pending)
    records = session.exec(
        select(Document).where(
            Document.property_id == folder.property_id,
            Document.folder_id.in_(descendant_ids),
        )
    ).all()
    old_parent_id = folder.parent_id
    folder.parent_id = parent.id if parent else None
    for record in records:
        if record.rel_path and record.rel_path.startswith(old_prefix):
            record.rel_path = new_prefix + record.rel_path[len(old_prefix):]
    session.add_all([folder, *records])
    try:
        session.commit()
    except Exception:
        session.rollback()
        folder.parent_id = old_parent_id
        if target_path.exists():
            old_path.parent.mkdir(parents=True, exist_ok=True)
            os.replace(target_path, old_path)
        raise
    return folder


def rename_property_dir(
    session: Session,
    property_: Property,
    new_name: str,
    library_root: Path | None = None,
) -> Property:
    clean_name = sanitize_name(new_name)
    old_name = property_.library_dir
    if not old_name:
        raise ValueError("Le bien n’a pas de dossier de bibliothèque.")
    old_path = property_directory(property_, library_root)
    if old_name == clean_name:
        return property_
    new_path = unique_path(old_path.parent, clean_name)
    if old_path.exists():
        os.replace(old_path, new_path)
    old_prefix = f"{old_name}/"
    root = _root(library_root)
    new_prefix = new_path.relative_to(root).as_posix() + "/"
    documents = session.exec(
        select(Document).where(Document.property_id == property_.id)
    ).all()
    photos = session.exec(select(Photo).where(Photo.property_id == property_.id)).all()
    previous_name = property_.library_dir
    property_.library_dir = new_path.name
    for record in [*documents, *photos]:
        if record.rel_path and record.rel_path.startswith(old_prefix):
            record.rel_path = new_prefix + record.rel_path[len(old_prefix):]
    session.add_all([property_, *documents, *photos])
    try:
        session.commit()
    except SQLAlchemyError:
        session.rollback()
        property_.library_dir = previous_name
        if new_path.exists():
            os.replace(new_path, old_path)
        raise
    return property_


def move_photo_to_room(
    session: Session,
    photo: Photo,
    room: str,
    library_root: Path | None = None,
) -> Photo:
    property_ = session.get(Property, photo.property_id)
    if property_ is None:
        raise ValueError("Bien introuvable.")
    name = PurePosixPath(photo.rel_path or photo.sha256).name
    target_directory = property_directory(property_, library_root) / "Photos" / sanitize_name(room)
    if photo.rel_path and resolve(photo.rel_path, library_root).parent == target_directory:
        photo.room = room
        session.add(photo)
        session.commit()
        return photo
    new_rel_path = photo_rel_path(property_, room, name, library_root)
    previous_room = photo.room
    photo.room = room
    try:
        _move_with_rollback(session, photo, new_rel_path, library_root)
    except Exception:
        photo.room = previous_room
        raise
    return photo


def delete_document(
    session: Session,
    document: Document,
    data_dir: Path,
    library_root: Path | None = None,
) -> Path:
    return move_to_trash(session, document, data_dir, library_root)


def move_to_trash(
    session: Session,
    record: Document | Photo,
    data_dir: Path,
    library_root: Path | None = None,
) -> Path | None:
    source = resolve(record.rel_path, library_root) if record.rel_path else None
    if source is not None and not source.is_file():
        source = None
    trash_root = Path(data_dir).resolve() / "trash"
    property_ = session.get(Property, record.property_id)
    if property_ is None or not property_.library_dir:
        raise ValueError("Bien introuvable.")
    destination = None
    previous_trash_path = record.trash_rel_path
    if source is not None:
        date_dir = datetime.now().strftime("%Y-%m-%d")
        path_parts = PurePosixPath(record.rel_path).parts
        relative_inside_property = PurePosixPath(*path_parts[1:])
        trash_path = trash_root / date_dir / property_.library_dir / Path(
            *relative_inside_property.parts
        )
        trash_path.parent.mkdir(parents=True, exist_ok=True)
        destination = unique_path(trash_path.parent, trash_path.name)
        os.replace(source, destination)
        record.trash_rel_path = destination.relative_to(
            Path(data_dir).resolve()
        ).as_posix()
    record.file_status = "missing"
    record.trashed_at = utcnow()
    session.add(record)
    try:
        session.commit()
    except Exception:
        session.rollback()
        if source is not None and destination is not None and destination.exists():
            source.parent.mkdir(parents=True, exist_ok=True)
            os.replace(destination, source)
        record.trash_rel_path = previous_trash_path
        raise
    return destination


def restore_document(
    session: Session,
    document: Document | Photo,
    data_dir: Path,
    library_root: Path | None = None,
) -> Document:
    if not document.trash_rel_path:
        raise FileNotFoundError("Fichier absent de la corbeille.")
    trash_path = (Path(data_dir).resolve() / document.trash_rel_path).resolve()
    try:
        trash_path.relative_to((Path(data_dir).resolve() / "trash").resolve())
    except ValueError as exc:
        raise ValueError("Chemin de corbeille invalide.") from exc
    if not trash_path.is_file():
        raise FileNotFoundError("Fichier absent de la corbeille.")
    digest, size = _hash_file(trash_path)
    if digest != document.sha256:
        raise ValueError("L’empreinte du fichier de la corbeille ne correspond pas.")
    target_rel = document.rel_path or ""
    target = resolve(target_rel, library_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target = unique_path(target.parent, document.original_name)
        root = _root(library_root)
        target_rel = target.relative_to(root).as_posix()
    os.replace(trash_path, target)
    stat = target.stat()
    document.rel_path = target_rel
    document.file_status = "ok"
    document.size_bytes = size
    document.mtime_ns = stat.st_mtime_ns
    document.trashed_at = None
    document.trash_rel_path = None
    session.add(document)
    try:
        session.commit()
    except Exception:
        session.rollback()
        os.replace(target, trash_path)
        raise
    return document


def list_trash(session: Session) -> list[Document | Photo]:
    records = [
        *session.exec(select(Document).where(Document.trashed_at.is_not(None))).all(),
        *session.exec(select(Photo).where(Photo.trashed_at.is_not(None))).all(),
    ]
    return sorted(
        records,
        key=lambda item: (item.trashed_at or datetime.min, item.id or 0),
        reverse=True,
    )


def purge_trash(
    session: Session,
    data_dir: Path,
    older_than_days: int = 30,
) -> int:
    if older_than_days < 1:
        raise ValueError("La durée de conservation doit être supérieure à zéro.")
    trash_root = Path(data_dir).resolve() / "trash"
    cutoff = time.time() - timedelta(days=older_than_days).total_seconds()
    purged = 0
    if not trash_root.exists():
        return 0
    cutoff_date = utcnow() - timedelta(days=older_than_days)
    records = [
        *session.exec(
            select(Document).where(Document.trashed_at < cutoff_date)
        ).all(),
        *session.exec(select(Photo).where(Photo.trashed_at < cutoff_date)).all(),
    ]
    for record in records:
        if record.trash_rel_path:
            target = Path(data_dir).resolve() / record.trash_rel_path
            try:
                target.resolve().relative_to(trash_root)
            except ValueError as exc:
                raise ValueError("Chemin de corbeille invalide.") from exc
            target.unlink(missing_ok=True)
        if isinstance(record, Document):
            from app.services.text_index import clear_document_index

            clear_document_index(session, record.id)
        session.delete(record)
        purged += 1
    session.commit()
    for day_dir in trash_root.iterdir():
        if not day_dir.is_dir() or day_dir.is_symlink():
            continue
        try:
            day = datetime.strptime(day_dir.name, "%Y-%m-%d")
        except ValueError:
            continue
        if day.timestamp() < cutoff:
            for path in day_dir.rglob("*"):
                if path.is_file() and not path.is_symlink():
                    path.unlink()
            for path in sorted(day_dir.rglob("*"), reverse=True):
                if path.is_dir() and not path.is_symlink():
                    path.rmdir()
            day_dir.rmdir()
    return purged


def _should_ignore(path: Path) -> bool:
    name = path.name
    lowered = name.casefold()
    return (
        name.startswith(".")
        or lowered.startswith(".nextcloud")
        or lowered in _IGNORED_FILES
        or name.startswith("~$")
        or name.startswith(".~lock.")
        or lowered.endswith(".part")
    )


def _hash_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as source:
        while chunk := source.read(CHUNK_SIZE):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def scan(
    session: Session,
    property_id: int | None = None,
    dry_run: bool = False,
    progress: Callable[[dict[str, int]], None] | None = None,
    *,
    library_root: Path | None = None,
    data_dir: Path | None = None,
    nice: bool = False,
) -> dict[str, object]:
    if not _scan_mutex.acquire(blocking=False):
        raise RuntimeError("Un scan de la bibliothèque est déjà en cours.")
    try:
        return _scan_impl(
            session,
            property_id,
            dry_run,
            progress,
            library_root=library_root,
            data_dir=data_dir,
            nice=nice,
        )
    finally:
        _scan_mutex.release()


def _scan_impl(
    session: Session,
    property_id: int | None = None,
    dry_run: bool = False,
    progress: Callable[[dict[str, int]], None] | None = None,
    *,
    library_root: Path | None = None,
    data_dir: Path | None = None,
    nice: bool = False,
) -> dict[str, object]:
    if nice and os.name == "posix":
        try:
            os.nice(10)
        except OSError:
            pass
    started = time.monotonic()
    created: list = []  # documents added by the scan, checked against the saved contact searches
    root = _root(library_root)
    data_root = Path(data_dir or settings.data_dir).resolve()
    documents = list(session.exec(select(Document)).all())
    photos = list(session.exec(select(Photo)).all())
    properties = list(session.exec(select(Property)).all())
    if property_id is not None:
        properties = [item for item in properties if item.id == property_id]
        documents = [item for item in documents if item.property_id == property_id]
        photos = [item for item in photos if item.property_id == property_id]
    active_records = [
        item
        for item in [*documents, *photos]
        if item.trashed_at is None
    ]
    by_path = {
        item.rel_path: item
        for item in active_records
        if item.rel_path
    }
    ambiguous_cases: list[dict[str, object]] = []
    summary: dict[str, object] = {
        "new": 0, "moved": 0, "modified": 0, "missing": 0,
        "ambiguous": 0, "ambiguous_cases": ambiguous_cases,
        "skipped": 0, "duration": 0.0, "errors": [],
    }
    now_ns = time.time_ns()
    seen: set[str] = set()
    missing_candidates = [
        item
        for item in active_records
        if item.rel_path
        and not resolve(item.rel_path, root).is_file()
    ]
    total = 0
    for property_ in properties:
        base = property_directory(property_, root)
        if base.exists():
            total += sum(1 for path in base.rglob("*") if path.is_file())
    processed = 0
    for property_ in properties:
        base = property_directory(property_, root)
        if not base.exists():
            continue
        if not dry_run:
            _ensure_scan_directories(session, property_, base, root)
        for path in base.rglob("*"):
            if (
                not path.is_file()
                or path.is_symlink()
                or _should_ignore(path)
                or _has_ignored_parent(path, base)
            ):
                continue
            rel_path = path.relative_to(root).as_posix()
            seen.add(rel_path)
            processed += 1
            stat = path.stat()
            if now_ns - stat.st_mtime_ns < SCAN_GRACE_SECONDS * 1_000_000_000:
                summary["skipped"] += 1
                if progress is not None:
                    progress({"processed": processed, "total": total})
                continue
            record = by_path.get(rel_path)
            if record is not None:
                if stat.st_size == record.size_bytes and stat.st_mtime_ns == record.mtime_ns:
                    summary["skipped"] += 1
                    if progress is not None:
                        progress({"processed": processed, "total": total})
                elif not dry_run:
                    try:
                        digest, size = _hash_file(path)
                    except OSError as exc:
                        summary["errors"].append({"rel_path": rel_path, "error": _scan_error(exc)})
                        continue
                    old_hash = record.sha256
                    record.sha256 = digest
                    record.size_bytes = size
                    record.mtime_ns = stat.st_mtime_ns
                    record.file_status = "ok"
                    if isinstance(record, Document):
                        import mimetypes
                        record.mime = mimetypes.guess_type(path.name, strict=False)[0] or record.mime
                        from app.services.text_index import clear_document_index

                        clear_document_index(session, record.id)
                        (data_root / "thumbs" / f"{old_hash}.jpg").unlink(missing_ok=True)
                    else:
                        import mimetypes

                        record.mime = mimetypes.guess_type(path.name, strict=False)[0] or record.mime
                        from app.services.photos import photo_derivative_path

                        photo_derivative_path(data_root, old_hash, "thumb").unlink(missing_ok=True)
                        photo_derivative_path(data_root, old_hash, "display").unlink(missing_ok=True)
                    session.add(record)
                    summary["modified"] += 1
                else:
                    summary["modified"] += 1
            else:
                try:
                    digest, size = _hash_file(path)
                except OSError as exc:  # unreadable (permissions, file being written…)
                    summary["errors"].append({"rel_path": rel_path, "error": _scan_error(exc)})
                    continue
                matching = [
                    item for item in missing_candidates
                    if item.property_id == property_.id
                    and item.sha256 == digest
                ]
                if len(matching) == 1:
                    match = matching[0]
                    if not dry_run:
                        match.rel_path = rel_path
                        match.file_status = "ok"
                        match.size_bytes = size
                        match.mtime_ns = stat.st_mtime_ns
                        if isinstance(match, Document):
                            match.original_name = path.name
                            match.folder_id = _folder_for_scan_path(
                                session, property_, rel_path, root
                            )
                            from app.services.text_index import clear_document_index

                            clear_document_index(session, match.id)
                        else:
                            match.original_name = path.name
                            relative = PurePosixPath(rel_path).parts[
                                len(PurePosixPath(property_.library_dir or "").parts):
                            ]
                            if len(relative) > 1 and relative[0] == "Photos":
                                match.room = relative[1][:50]
                        session.add(match)
                        missing_candidates.remove(match)
                    summary["moved"] += 1
                elif len(matching) > 1:
                    summary["ambiguous"] += 1
                    ambiguous_cases.append(
                        {
                            "rel_path": rel_path,
                            "sha256": digest,
                            "candidate_ids": [item.id for item in matching],
                            "candidate_names": [
                                getattr(item, "original_name", "") for item in matching
                            ],
                        }
                    )
                elif not dry_run:
                    try:
                        _scan_new_file(
                            session, property_, path, rel_path, digest, size, stat.st_mtime_ns,
                            data_root, created,
                        )
                    except Exception as exc:  # noqa: BLE001 — one bad file must not stop the scan
                        logger.exception("library scan: %s could not be imported", rel_path)
                        summary["errors"].append({"rel_path": rel_path, "error": _scan_error(exc)})
                    else:
                        summary["new"] += 1
                else:
                    summary["new"] += 1
            if progress is not None:
                progress({"processed": processed, "total": total})
            if nice:
                time.sleep(0.01)
        for record in [*documents, *photos]:
            if (
                record.property_id == property_.id
                and record.rel_path
                and record.trashed_at is None
                and record.rel_path not in seen
                and not resolve(record.rel_path, root).is_file()
                and record.file_status != "missing"
            ):
                if not dry_run:
                    record.file_status = "missing"
                    session.add(record)
                summary["missing"] += 1
        if not dry_run:
            session.commit()
            if created:
                from app.services import contact_rules

                contact_rules.apply_safely(session, created)
                created.clear()
    summary["duration"] = round(time.monotonic() - started, 3)
    return summary


def _scan_error(exc: Exception) -> str:
    """A short French reason for a file the scan could not take in."""
    if isinstance(exc, ZeroDivisionError):
        return "image illisible (dimensions nulles)"
    if isinstance(exc, PermissionError):
        return "accès refusé au fichier"
    text = str(exc).strip()
    return text[:200] if text else exc.__class__.__name__


def scan_status() -> dict[str, object]:
    with _scan_status_lock:
        return dict(_scan_status)


def start_background_scan(
    engine,
    *,
    library_root: Path | None = None,
    data_dir: Path | None = None,
    nice: bool = False,
) -> bool:
    with _scan_status_lock:
        if _scan_status["running"]:
            return False
        _scan_status.update(
            running=True,
            processed=0,
            total=0,
            summary=None,
            error=None,
        )

    def run() -> None:
        try:
            with Session(engine) as session:
                result = scan(
                    session,
                    progress=lambda value: _update_scan_progress(value),
                    library_root=library_root,
                    data_dir=data_dir,
                    nice=nice,
                )
            with _scan_status_lock:
                _scan_status["summary"] = result
        except Exception as exc:
            with _scan_status_lock:
                _scan_status["error"] = str(exc)
        finally:
            with _scan_status_lock:
                _scan_status["running"] = False

    threading.Thread(target=run, name="library-scan", daemon=True).start()
    return True


def _update_scan_progress(value: dict[str, int]) -> None:
    with _scan_status_lock:
        _scan_status["processed"] = value["processed"]
        _scan_status["total"] = value["total"]


def start_library_scanner(engine, config) -> None:
    global _periodic_stop, _periodic_thread
    if config.library_scan_on_startup:
        start_background_scan(
            engine,
            library_root=config.library_path,
            data_dir=config.data_dir,
            nice=config.library_scan_nice,
        )
    interval = config.library_scan_interval_min
    if interval <= 0:
        return
    if _periodic_thread is not None and _periodic_thread.is_alive():
        return
    _periodic_stop = threading.Event()

    def run_periodic() -> None:
        assert _periodic_stop is not None
        while not _periodic_stop.wait(interval * 60):
            start_background_scan(
                engine,
                library_root=config.library_path,
                data_dir=config.data_dir,
                nice=config.library_scan_nice,
            )

    _periodic_thread = threading.Thread(
        target=run_periodic, name="library-periodic-scan", daemon=True
    )
    _periodic_thread.start()


def stop_library_scanner() -> None:
    global _periodic_stop, _periodic_thread
    if _periodic_stop is not None:
        _periodic_stop.set()
    if _periodic_thread is not None:
        _periodic_thread.join(timeout=2)
    _periodic_stop = None
    _periodic_thread = None


def _ensure_scan_directories(
    session: Session,
    property_: Property,
    base: Path,
    root: Path,
) -> None:
    from app.services.folders import ensure_path

    cache: dict[str, Folder] = {}
    directories = sorted(
        (path for path in base.rglob("*") if path.is_dir() and not path.is_symlink()),
        key=lambda item: (len(item.relative_to(base).parts), item.as_posix().casefold()),
    )
    for path in directories:
        if _should_ignore(path) or path.name.casefold() == "photos":
            continue
        parts = path.relative_to(base).parts
        if not parts or parts[0] in {"_Non classés", "Photos"}:
            continue
        depth_exceeded = len(parts) > 4
        visible_parts = [sanitize_name(part)[:100] for part in parts[:4]]
        rel = "/".join(visible_parts)
        if rel not in cache:
            cache[rel] = ensure_path(session, property_.id, rel)
        if depth_exceeded and not cache[rel].depth_exceeded:
            cache[rel].depth_exceeded = True
            session.add(cache[rel])


def _folder_for_scan_path(
    session: Session,
    property_: Property,
    rel_path: str,
    library_root: Path,
) -> int | None:
    from app.services.folders import ensure_path

    relative = PurePosixPath(rel_path).parts[
        len(PurePosixPath(property_.library_dir or "").parts):
    ]
    if not relative or relative[0] == "_Non classés":
        return None
    directory_parts = relative[:-1]
    if not directory_parts:
        return None
    if len(directory_parts) > 4:
        directory_parts = directory_parts[:4]
    directory_parts = [sanitize_name(part)[:100] for part in directory_parts]
    return ensure_path(session, property_.id, "/".join(directory_parts)).id


def _scan_new_file(
    session: Session,
    property_: Property,
    path: Path,
    rel_path: str,
    sha256: str,
    size: int,
    mtime_ns: int,
    data_dir: Path,
    created: list | None = None,
) -> None:
    import mimetypes

    created = created if created is not None else []

    parts = PurePosixPath(rel_path).parts
    property_parts = PurePosixPath(property_.library_dir or "").parts
    relative = parts[len(property_parts):]
    if relative and relative[0] == "Photos":
        from app.services.photos import create_photo_derivatives
        from app.models import User

        mime = mimetypes.guess_type(path.name, strict=False)[0] or ""
        if not mime.startswith("image/"):
            return
        owner = session.exec(select(User).order_by(User.id)).first()
        if owner is None:
            raise ValueError("Un utilisateur doit exister avant l’import de photos scannées.")
        room = relative[1] if len(relative) > 2 else "Autre"
        taken_at, width, height, detected_mime = create_photo_derivatives(
            path, data_dir, sha256
        )
        session.add(
            Photo(
                property_id=property_.id,
                room=room[:50],
                caption="",
                taken_at=taken_at,
                sha256=sha256,
                original_name=path.name[:255],
                rel_path=rel_path,
                file_status="ok",
                size_bytes=size,
                mtime_ns=mtime_ns,
                mime=detected_mime,
                width=width,
                height=height,
                uploaded_by=owner.id,
                is_cover=False,
            )
        )
        return
    folder = None
    if relative and relative[0] != "_Non classés":
        folder_parts = [sanitize_name(part)[:100] for part in relative[:-1][:4]]
        folder_name = "/".join(folder_parts)
        if folder_name:
            from app.services.folders import ensure_path

            folder = ensure_path(session, property_.id, folder_name)
            if len(relative[:-1]) > 4:
                folder.depth_exceeded = True
                session.add(folder)
    mime = mimetypes.guess_type(path.name, strict=False)[0] or "application/octet-stream"
    category = DocumentCategory.OTHER
    sensitive = False
    if folder is not None:
        from app.services.folders import effective_defaults

        category, sensitive = effective_defaults(session, folder)
        category = category or DocumentCategory.OTHER
    from app.models import User

    owner = session.exec(select(User).order_by(User.id)).first()
    if owner is None:
        raise ValueError("Un utilisateur doit exister avant l’import de fichiers scannés.")
    document = Document(
        property_id=property_.id,
        folder_id=folder.id if folder else None,
        display_name=path.name[:200],
        original_name=path.name[:255],
        sha256=sha256,
        rel_path=rel_path,
        file_status="ok",
        mime=mime,
        size_bytes=size,
        mtime_ns=mtime_ns,
        category=category,
        uploaded_by=owner.id,
        is_sensitive=sensitive,
    )
    session.add(document)
    created.append(document)
    if mime.startswith("image/"):
        from app.services.documents import IMAGE_MIMES, create_thumbnail

        if mime in IMAGE_MIMES:
            try:
                create_thumbnail(path, data_dir, sha256)
            except Exception:  # noqa: BLE001 — the document is kept, without its thumbnail
                logger.warning("library scan: no thumbnail for %s", rel_path, exc_info=True)
