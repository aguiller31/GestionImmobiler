"""One-click export of everything: a ZIP with the database and the file library, readable
without the app (the documents keep their folders and names)."""

from __future__ import annotations

import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from app.services.backups import copy_database

README = """Export de Gestion immobilière ({date})

- app.db : la base SQLite complète (biens, locataires, loyers, contacts, échanges...).
  Elle s'ouvre avec n'importe quel outil SQLite (par exemple « DB Browser for SQLite »).
- bibliotheque/ : tous les documents et photos, rangés par bien et par dossier, avec leurs noms
  d'origine.

Pour réinstaller l'application avec ces données : copier app.db dans le dossier de données
(APP_DATA_DIR) et le contenu de bibliotheque/ dans la bibliothèque (APP_LIBRARY_DIR).
"""

# Already compressed formats are stored as is: zipping them again costs CPU for nothing.
STORED = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".pdf", ".zip", ".mp4", ".docx", ".xlsx"}


def build_export(data_dir: Path, library_dir: Path, tmp_dir: Path) -> Path:
    """Write the export ZIP into ``tmp_dir`` and return its path (the caller deletes it)."""
    tmp_dir.mkdir(parents=True, exist_ok=True)
    handle, raw_path = tempfile.mkstemp(prefix="export-", suffix=".zip", dir=tmp_dir)
    archive_path = Path(raw_path)
    with tempfile.TemporaryDirectory(dir=tmp_dir) as work:
        database = Path(work) / "app.db"
        copy_database(data_dir / "app.db", database)
        with open(handle, "wb") as raw, zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("LISEZ-MOI.txt", README.format(date=datetime.now().strftime("%d/%m/%Y")))
            archive.write(database, "app.db")
            if library_dir.is_dir():
                for path in sorted(library_dir.rglob("*")):
                    if path.is_file() and not path.is_symlink() and not path.name.endswith(".part"):
                        archive.write(
                            path,
                            "bibliotheque/" + path.relative_to(library_dir).as_posix(),
                            compress_type=zipfile.ZIP_STORED if path.suffix.lower() in STORED else zipfile.ZIP_DEFLATED,
                        )
    return archive_path
