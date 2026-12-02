from __future__ import annotations

import re
import sqlite3
from pathlib import Path


HASH_PATTERN = re.compile(r"[0-9a-f]{64}\Z")


def verify_database(database_path: Path, snapshot_dir: Path) -> int:
    if not database_path.is_file():
        raise ValueError(f"Base SQLite absente : {database_path}")
    connection = sqlite3.connect(str(database_path))
    try:
        result = connection.execute("PRAGMA integrity_check").fetchone()
        if result is None or result[0] != "ok":
            raise ValueError(f"PRAGMA integrity_check a échoué : {result}")
        hashes: set[str] = set()
        for table in ("documents", "photos"):
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table,),
            ).fetchone()
            if exists is None:
                continue
            for (file_hash,) in connection.execute(
                f"SELECT DISTINCT sha256 FROM {table}"
            ):
                if not isinstance(file_hash, str) or not HASH_PATTERN.fullmatch(file_hash):
                    raise ValueError(f"Empreinte invalide dans {table}")
                hashes.add(file_hash)
    finally:
        connection.close()

    files_dir = snapshot_dir / "files"
    missing = [
        file_hash
        for file_hash in hashes
        if not (files_dir / file_hash[:2] / file_hash).is_file()
    ]
    if missing:
        raise ValueError(
            f"{len(missing)} fichier(s) référencé(s) manquant(s), premier hash : {missing[0]}"
        )
    return len(hashes)


def reject_symlinks(root: Path) -> None:
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"Les liens symboliques ne sont pas pris en charge : {path}")
