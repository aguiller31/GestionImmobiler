#!/usr/bin/env python
from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys
import tempfile

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.snapshot_common import reject_symlinks, verify_database


def restore_snapshot(snapshot: Path, data_dir: Path) -> int:
    snapshot = snapshot.resolve()
    if not snapshot.is_dir() or not (snapshot / "app.db").is_file():
        raise ValueError("Le dossier de sauvegarde est invalide.")
    for directory in ("files", "thumbs"):
        if not (snapshot / directory).is_dir():
            raise ValueError(f"Dossier absent de la sauvegarde : {directory}")
    reject_symlinks(snapshot)
    hash_count = verify_database(snapshot / "app.db", snapshot)

    data_dir = data_dir.expanduser().absolute()
    if data_dir.is_symlink():
        raise ValueError("Le dossier de destination ne peut pas être un lien symbolique.")
    if data_dir.exists():
        if not data_dir.is_dir() or any(data_dir.iterdir()):
            raise ValueError("La restauration exige un dossier de données vide.")
    else:
        data_dir.parent.mkdir(parents=True, exist_ok=True)

    stage = Path(tempfile.mkdtemp(prefix=".restore-", dir=data_dir.parent))
    try:
        shutil.copy2(snapshot / "app.db", stage / "app.db")
        for directory in ("files", "thumbs"):
            shutil.copytree(snapshot / directory, stage / directory)
        verify_database(stage / "app.db", stage)
        if data_dir.exists():
            data_dir.rmdir()
        try:
            stage.rename(data_dir)
        except OSError:
            data_dir.mkdir(parents=True, exist_ok=True)
            raise
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return hash_count


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Restaurer une sauvegarde dans un dossier de données vide."
    )
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--data-dir", type=Path, default=Path("./data"))
    args = parser.parse_args()
    count = restore_snapshot(args.snapshot, args.data_dir)
    print(f"Restauration vérifiée : {args.data_dir} ({count} empreintes référencées)")


if __name__ == "__main__":
    main()
