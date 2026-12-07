#!/usr/bin/env python
"""Create a consistent backup of the database and files (same code as the nightly backup)."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import settings
from app.services.backups import create_backup  # noqa: F401 (also imported by tests)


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
    parser.add_argument("--retain", type=int, default=settings.backup_retain)
    parser.add_argument("--library-dir", type=Path, default=settings.library_path)
    args = parser.parse_args()
    snapshot = create_backup(
        args.data_dir, args.target, args.retain, args.library_dir, settings.backup_passphrase
    )
    print(f"Sauvegarde créée : {snapshot}")


if __name__ == "__main__":
    main()
