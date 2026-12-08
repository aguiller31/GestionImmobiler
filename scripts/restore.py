#!/usr/bin/env python
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import sys
import tempfile

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import validate_library_path
from app.services.backups import decrypt_file
from app.services.snapshots import reject_symlinks, verify_database


def restore_snapshot(
    snapshot: Path,
    data_dir: Path,
    library_dir: Path | None = None,
    passphrase: str | None = None,
) -> int:
    snapshot = snapshot.resolve()
    encrypted = snapshot / "app.db.enc"
    if not snapshot.is_dir() or not ((snapshot / "app.db").is_file() or encrypted.is_file()):
        raise ValueError("Le dossier de sauvegarde est invalide.")
    if not any((snapshot / name).is_dir() for name in ("library", "files")):
        raise ValueError("La sauvegarde ne contient ni bibliothèque ni fichiers historiques.")
    reject_symlinks(snapshot)
    clear_db = tempfile.TemporaryDirectory(prefix=".restore-db-")
    database = snapshot / "app.db"
    if not database.is_file():
        passphrase = passphrase or os.getenv("APP_BACKUP_PASSPHRASE", "")
        if not passphrase:
            raise ValueError("Sauvegarde chiffrée : indiquez la phrase secrète (APP_BACKUP_PASSPHRASE).")
        database = Path(clear_db.name) / "app.db"
        decrypt_file(encrypted, database, passphrase)
    try:
        return _restore(snapshot, database, data_dir, library_dir)
    finally:
        clear_db.cleanup()


def _restore(snapshot: Path, database: Path, data_dir: Path, library_dir: Path | None) -> int:
    hash_count = verify_database(database, snapshot)

    data_dir = data_dir.expanduser().resolve()
    library_dir = Path(library_dir or data_dir / "library").expanduser().resolve()
    validate_library_path(data_dir, library_dir)
    if library_dir == data_dir:
        raise ValueError("Le dossier de bibliothèque ne peut pas contenir la base.")
    if data_dir.is_symlink():
        raise ValueError("Le dossier de destination ne peut pas être un lien symbolique.")
    if data_dir.exists():
        if not data_dir.is_dir() or any(data_dir.iterdir()):
            raise ValueError("La restauration exige un dossier de données vide.")
    else:
        data_dir.parent.mkdir(parents=True, exist_ok=True)

    stage = Path(tempfile.mkdtemp(prefix=".restore-", dir=data_dir.parent))
    library_inside_data = library_dir == data_dir or data_dir in library_dir.parents
    has_library = (snapshot / "library").is_dir()
    library_stage: Path | None = None
    if not library_inside_data and has_library:
        if library_dir.is_symlink():
            raise ValueError("Le dossier de bibliothèque ne peut pas être un lien symbolique.")
        if library_dir.exists() and (not library_dir.is_dir() or any(library_dir.iterdir())):
            raise ValueError("La restauration exige un dossier de bibliothèque vide.")
        library_dir.parent.mkdir(parents=True, exist_ok=True)
        library_stage = Path(tempfile.mkdtemp(prefix=".restore-library-", dir=library_dir.parent))
    try:
        shutil.copy2(database, stage / "app.db")
        for directory in ("files", "thumbs", "trash"):
            if (snapshot / directory).is_dir():
                shutil.copytree(snapshot / directory, stage / directory)
        if library_inside_data:
            library_relative = library_dir.relative_to(data_dir)
            staged_library = stage / library_relative
            staged_library.parent.mkdir(parents=True, exist_ok=True)
            if (snapshot / "library").is_dir():
                shutil.copytree(snapshot / "library", staged_library)
        elif library_stage is not None:
            shutil.copytree(snapshot / "library", library_stage / "library")
            staged_library = library_stage / "library"
        else:
            staged_library = stage / "library"
        verify_database(
            stage / "app.db",
            stage,
            staged_library if library_inside_data or library_stage is not None else None,
        )
        if data_dir.exists():
            data_dir.rmdir()
        try:
            stage.rename(data_dir)
            if library_stage is not None:
                staged_library = library_stage / "library"
                if library_dir.exists():
                    library_dir.rmdir()
                staged_library.rename(library_dir)
        except OSError:
            if data_dir.exists() and not stage.exists():
                data_dir.rename(stage)
            data_dir.mkdir(parents=True, exist_ok=True)
            raise
    finally:
        if stage.exists():
            shutil.rmtree(stage)
        if library_stage is not None and library_stage.exists():
            shutil.rmtree(library_stage)
    return hash_count


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Restaurer une sauvegarde dans un dossier de données vide."
    )
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--data-dir", type=Path, default=Path("./data"))
    parser.add_argument("--library-dir", type=Path)
    args = parser.parse_args()
    count = restore_snapshot(args.snapshot, args.data_dir, args.library_dir)
    print(f"Restauration vérifiée : {args.data_dir} ({count} empreintes référencées)")


if __name__ == "__main__":
    main()
