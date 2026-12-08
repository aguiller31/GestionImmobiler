"""Checks shared by backups and restores: database integrity and referenced files."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path

from app.services.library import legacy_hash_path, resolve
from app.services.formatting import s


HASH_PATTERN = re.compile(r"[0-9a-f]{64}\Z")


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def verify_database(
    database_path: Path,
    snapshot_dir: Path,
    library_dir: Path | None = None,
) -> int:
    if not database_path.is_file():
        raise ValueError(f"Base SQLite absente : {database_path}")
    connection = sqlite3.connect(str(database_path))
    file_rows: list[tuple[str, str | None, str, str | None]] = []
    hashes: set[str] = set()
    try:
        result = connection.execute("PRAGMA integrity_check").fetchone()
        if result is None or result[0] != "ok":
            raise ValueError(f"PRAGMA integrity_check a échoué : {result}")
        for table in ("documents", "photos"):
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table,),
            ).fetchone()
            if exists is None:
                continue
            columns = {
                row[1] for row in connection.execute(f"PRAGMA table_info({table})")
            }
            if "rel_path" in columns:
                status_column = "file_status" if "file_status" in columns else "'ok'"
                trash_column = "trash_rel_path" if "trash_rel_path" in columns else "NULL"
                rows = connection.execute(
                    f"SELECT sha256, rel_path, {status_column}, {trash_column} FROM {table}"
                )
                for file_hash, rel_path, status, trash_path in rows:
                    if not isinstance(file_hash, str) or not HASH_PATTERN.fullmatch(file_hash):
                        raise ValueError(f"Empreinte invalide dans {table}")
                    hashes.add(file_hash)
                    file_rows.append((file_hash, rel_path, str(status), trash_path))
            else:
                for (file_hash,) in connection.execute(
                    f"SELECT DISTINCT sha256 FROM {table}"
                ):
                    if not isinstance(file_hash, str) or not HASH_PATTERN.fullmatch(file_hash):
                        raise ValueError(f"Empreinte invalide dans {table}")
                    hashes.add(file_hash)
    finally:
        connection.close()

    library_root = Path(library_dir or snapshot_dir / "library").resolve()
    missing: list[str] = []
    for file_hash, rel_path, status, trash_path in file_rows:
        if rel_path:
            if status == "missing":
                if trash_path:
                    target = (snapshot_dir / Path(trash_path)).resolve()
                    try:
                        target.relative_to((snapshot_dir / "trash").resolve())
                    except ValueError as exc:
                        raise ValueError("Chemin de corbeille invalide dans la base.") from exc
                    if target.is_file() and _file_hash(target) != file_hash:
                        raise ValueError(
                            f"Empreinte invalide pour un fichier de corbeille : {rel_path}"
                        )
                continue
            try:
                target = resolve(rel_path, library_root)
            except ValueError as exc:
                raise ValueError(f"Chemin de bibliothèque invalide : {rel_path}") from exc
            if not target.is_file():
                missing.append(rel_path)
            elif _file_hash(target) != file_hash:
                raise ValueError(f"Empreinte invalide pour le fichier : {rel_path}")
        elif not legacy_hash_path(snapshot_dir, file_hash).is_file():
            missing.append(file_hash)
    if not file_rows:
        missing = [
            file_hash
            for file_hash in hashes
            if not legacy_hash_path(snapshot_dir, file_hash).is_file()
        ]
    if missing:
        raise ValueError(
            f"{len(missing)} fichier{s(len(missing))} référencé{s(len(missing))} manquant{s(len(missing))}, premier : {missing[0]}"
        )
    return len(hashes)


def reject_symlinks(root: Path) -> None:
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"Les liens symboliques ne sont pas pris en charge : {path}")
