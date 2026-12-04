#!/usr/bin/env python
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import settings, validate_library_path
from scripts.snapshot_common import reject_symlinks, verify_database


SNAPSHOT_PATTERN = re.compile(r"20\d{6}T\d{12}Z\Z")


def _snapshots(target: Path) -> list[Path]:
    return sorted(
        (
            path
            for path in target.iterdir()
            if not path.is_symlink()
            and path.is_dir()
            and SNAPSHOT_PATTERN.fullmatch(path.name)
        ),
        key=lambda path: path.name,
    )


def _copy_tree_incrementally(source: Path, destination: Path, previous: Path | None) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    if not source.exists():
        return
    for source_path in source.rglob("*"):
        if source_path.is_symlink():
            raise ValueError(f"Les liens symboliques ne sont pas pris en charge : {source_path}")
        relative = source_path.relative_to(source)
        target_path = destination / relative
        if source_path.is_dir():
            target_path.mkdir(parents=True, exist_ok=True)
            continue
        target_path.parent.mkdir(parents=True, exist_ok=True)
        previous_path = previous / relative if previous is not None else None
        source_stat = source_path.stat()
        if (
            previous_path is not None
            and previous_path.is_file()
            and previous_path.stat().st_size == source_stat.st_size
            and previous_path.stat().st_mtime_ns == source_stat.st_mtime_ns
        ):
            try:
                os.link(previous_path, target_path)
                continue
            except OSError:
                pass
        shutil.copy2(source_path, target_path)


def create_backup(
    data_dir: Path,
    target: Path,
    retain: int,
    library_dir: Path | None = None,
) -> Path:
    database_path = data_dir / "app.db"
    if not database_path.is_file():
        raise ValueError(f"Base SQLite absente : {database_path}")
    if retain < 1:
        raise ValueError("Le nombre de sauvegardes à conserver doit être supérieur à zéro.")
    data_dir = data_dir.resolve()
    library_dir = Path(library_dir or data_dir / "library").expanduser().resolve()
    validate_library_path(data_dir, library_dir)
    target = target.expanduser().resolve()
    if any(
        target == source or target in source.parents or source in target.parents
        for source in (data_dir, library_dir)
    ):
        raise ValueError("Le dossier de sauvegarde et les données ne doivent pas se chevaucher.")
    target.mkdir(parents=True, exist_ok=True)
    reject_symlinks(data_dir)
    if library_dir.exists() and not (library_dir == data_dir or data_dir in library_dir.parents):
        reject_symlinks(library_dir)
    existing_snapshots = _snapshots(target)
    previous_snapshot = existing_snapshots[-1] if existing_snapshots else None
    if previous_snapshot is not None:
        reject_symlinks(previous_snapshot)
    snapshot_name = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    snapshot = target / snapshot_name
    snapshot.mkdir()
    try:
        source = sqlite3.connect(str(database_path), timeout=30)
        try:
            destination = sqlite3.connect(str(snapshot / "app.db"), timeout=30)
            try:
                source.backup(destination, pages=128, sleep=0.1)
                destination.execute("PRAGMA journal_mode=DELETE")
                destination.commit()
            finally:
                destination.close()
        finally:
            source.close()

        for directory in ("files", "thumbs", "trash"):
            _copy_tree_incrementally(
                data_dir / directory,
                snapshot / directory,
                previous_snapshot / directory if previous_snapshot else None,
            )
        _copy_tree_incrementally(
            library_dir,
            snapshot / "library",
            previous_snapshot / "library" if previous_snapshot else None,
        )
        verify_database(snapshot / "app.db", snapshot)
        for old_snapshot in _snapshots(target)[:-retain]:
            shutil.rmtree(old_snapshot)
    except Exception:
        shutil.rmtree(snapshot, ignore_errors=True)
        raise
    return snapshot


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Créer une sauvegarde cohérente de la base et des fichiers."
    )
    parser.add_argument("--data-dir", type=Path, default=settings.data_dir)
    parser.add_argument(
        "--target",
        type=Path,
        default=Path(os.getenv("APP_BACKUP_DIR", "./backups")).expanduser(),
    )
    parser.add_argument("--retain", type=int, default=7)
    parser.add_argument("--library-dir", type=Path, default=settings.library_path)
    args = parser.parse_args()
    snapshot = create_backup(
        args.data_dir, args.target, args.retain, args.library_dir
    )
    print(f"Sauvegarde créée : {snapshot}")


if __name__ == "__main__":
    main()
