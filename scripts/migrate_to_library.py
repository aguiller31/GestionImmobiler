#!/usr/bin/env python
from __future__ import annotations

import argparse
import csv
import hashlib
import mimetypes
import os
from pathlib import Path
import shutil
import tempfile
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlmodel import Session, select

from app.config import settings, validate_library_path
from app.db import create_db_engine, initialize_database
from app.models import Document, Folder, Photo, Property
from app.services import library


CHUNK_SIZE = 1024 * 1024
DEFAULT_REPORT = PROJECT_ROOT / "reports" / "migrate-to-library.csv"


def _copy_verified(source_path: Path, target_path: Path, expected_hash: str) -> tuple[int, int]:
    if not source_path.is_file():
        raise FileNotFoundError(f"Fichier historique absent : {source_path.name}")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if target_path.exists():
        digest, size = _hash_file(target_path)
        if digest == expected_hash:
            return size, target_path.stat().st_mtime_ns
        raise FileExistsError(f"Un autre fichier occupe la destination : {target_path.name}")
    temporary_path: Path | None = None
    digest = hashlib.sha256()
    size = 0
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f"{target_path.name}.",
            suffix=".part",
            dir=target_path.parent,
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            with source_path.open("rb") as source:
                while chunk := source.read(CHUNK_SIZE):
                    digest.update(chunk)
                    size += len(chunk)
                    temporary.write(chunk)
            temporary.flush()
            os.fsync(temporary.fileno())
        if digest.hexdigest() != expected_hash:
            raise ValueError(f"Empreinte invalide pour {source_path.name}")
        os.replace(temporary_path, target_path)
        temporary_path = None
        stat = target_path.stat()
        return size, stat.st_mtime_ns
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _hash_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as source:
        while chunk := source.read(CHUNK_SIZE):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def migrate_to_library(
    data_dir: Path,
    library_dir: Path,
    *,
    apply: bool = False,
    purge_old: bool = False,
    report_path: Path = DEFAULT_REPORT,
) -> dict[str, int]:
    data_dir = data_dir.expanduser().resolve()
    library_dir = library_dir.expanduser().resolve()
    validate_library_path(data_dir, library_dir)
    database_path = data_dir / "app.db"
    if not database_path.is_file():
        raise ValueError(f"Base SQLite absente : {database_path}")
    report_path = report_path.expanduser().absolute()
    report_path.parent.mkdir(parents=True, exist_ok=True)

    engine = create_db_engine(str(database_path))
    initialize_database(engine)
    rows: list[dict[str, str]] = []
    summary = {"documents": 0, "photos": 0, "bytes": 0, "collisions": 0, "errors": 0}
    verified = 0
    reserved_paths: set[str] = set()
    try:
        with Session(engine) as session:
            properties = {
                item.id: item for item in session.exec(select(Property)).all()
            }
            records = [
                *session.exec(select(Document).order_by(Document.id)).all(),
                *session.exec(select(Photo).order_by(Photo.id)).all(),
            ]
            for record in records:
                kind = "photo" if isinstance(record, Photo) else "document"
                property_ = properties.get(record.property_id)
                status = "planned"
                target_rel = record.rel_path or ""
                source_path = library.legacy_hash_path(data_dir, record.sha256)
                original_name = (
                    record.original_name
                    if isinstance(record, Document)
                    else record.original_name
                )
                if not original_name:
                    suffix = mimetypes.guess_extension(record.mime) or ".img"
                    original_name = f"photo-{record.id}{suffix}"
                if property_ is None or not property_.library_dir:
                    status = "error: property library directory is missing"
                    summary["errors"] += 1
                elif record.trashed_at is not None:
                    status = "skipped: in trash"
                else:
                    try:
                        if record.rel_path:
                            target = library.resolve(record.rel_path, library_dir)
                            target_rel = record.rel_path
                            if target.is_file() and _hash_file(target)[0] == record.sha256:
                                size = target.stat().st_size
                                mtime_ns = target.stat().st_mtime_ns
                                status = "already verified"
                            else:
                                size = 0
                                mtime_ns = 0
                        else:
                            folder = (
                                session.get(Folder, record.folder_id)
                                if isinstance(record, Document) and record.folder_id
                                else None
                            )
                            if isinstance(record, Document):
                                target_rel = library.document_rel_path(
                                    session,
                                    property_,
                                    folder,
                                    original_name or record.display_name,
                                    library_dir,
                                    reserved_paths,
                                )
                            else:
                                target_rel = library.photo_rel_path(
                                    property_,
                                    record.room,
                                    original_name,
                                    library_dir,
                                    reserved_paths,
                                )
                            target = library.resolve(target_rel, library_dir)
                            size = 0
                            mtime_ns = 0

                        reserved_paths.add(target_rel)
                        if status != "already verified":
                            if not source_path.is_file():
                                raise FileNotFoundError(
                                    f"Fichier historique absent : {source_path.name}"
                                )
                            size = source_path.stat().st_size
                            if apply:
                                size, mtime_ns = _copy_verified(
                                    source_path, target, record.sha256
                                )
                                record.rel_path = target_rel
                                record.file_status = "ok"
                                record.size_bytes = size
                                record.mtime_ns = mtime_ns
                                if isinstance(record, Photo):
                                    record.original_name = target.name
                                session.add(record)
                                session.commit()
                                verified += 1
                            elif record.rel_path:
                                verified += 1
                            status = "copied" if apply else "dry-run"
                        else:
                            verified += 1
                        summary["bytes"] += size
                        if target.name != library.sanitize_name(original_name):
                            summary["collisions"] += 1
                    except (OSError, ValueError) as exc:
                        status = f"error: {exc}"
                        summary["errors"] += 1
                summary["photos" if isinstance(record, Photo) else "documents"] += 1
                rows.append(
                    {
                        "type": kind,
                        "id": str(record.id),
                        "property_id": str(record.property_id),
                        "name": original_name,
                        "sha256": record.sha256,
                        "size_bytes": str(getattr(record, "size_bytes", 0)),
                        "rel_path": target_rel,
                        "status": status,
                    }
                )
        with report_path.open("w", encoding="utf-8", newline="") as output:
            writer = csv.DictWriter(
                output,
                fieldnames=(
                    "type", "id", "property_id", "name", "sha256",
                    "size_bytes", "rel_path", "status",
                ),
            )
            writer.writeheader()
            writer.writerows(rows)

        if purge_old:
            if not apply:
                raise ValueError("--purge-old requires --apply.")
            if summary["errors"] or verified != len(records):
                raise ValueError("Les fichiers n’ont pas tous été vérifiés; purge refusée.")
            old_files = data_dir / "files"
            if old_files.exists():
                shutil.rmtree(old_files)
    finally:
        engine.dispose()
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Copier les fichiers historiques vers la bibliothèque."
    )
    parser.add_argument("--data-dir", type=Path, default=settings.data_dir)
    parser.add_argument("--library-dir", type=Path, default=settings.library_path)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--apply", action="store_true", help="Copier et inscrire les fichiers.")
    parser.add_argument(
        "--purge-old",
        action="store_true",
        help="Supprimer explicitement l’ancien data/files après vérification complète.",
    )
    arguments = parser.parse_args()
    summary = migrate_to_library(
        arguments.data_dir,
        arguments.library_dir,
        apply=arguments.apply,
        purge_old=arguments.purge_old,
        report_path=arguments.report,
    )
    mode = "appliquée" if arguments.apply else "simulation"
    print(
        f"Migration {mode} : {summary['documents']} document(s), "
        f"{summary['photos']} photo(s), {summary['bytes']} octet(s), "
        f"{summary['collisions']} collision(s) renommée(s), "
        f"{summary['errors']} erreur(s). Rapport : {arguments.report}"
    )


if __name__ == "__main__":
    main()
