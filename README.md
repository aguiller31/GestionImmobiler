# Gestion immobilière

Application web personnelle de gestion immobilière : utilisateurs sans mot de passe, biens, informations pratiques et base SQLite locale.

La fiche de chaque bien regroupe les informations pratiques, les locataires et leur historique,
le statut loué/vacant, les événements, les derniers documents et factures. Les informations
principales, locataires, événements et informations pratiques se modifient depuis la fiche avec
HTMX. La fiche d’urgence est accessible depuis le bien et dispose d’une mise en page imprimable.

Les documents sont classés dans une arborescence virtuelle propre à chaque bien, sans copie des
fichiers : chaque contenu reste stocké une seule fois sous son empreinte SHA-256. Les documents
sensibles sont signalés explicitement ; les futures fonctions d’indexation textuelle (étape 8) et
de manifeste IA (étape 10) devront respecter ce drapeau et exclure ces documents par défaut.

## Run in dev (Windows / PowerShell)

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:APP_DATA_DIR = ".\data"
$env:APP_HOST = "127.0.0.1"
$env:APP_PORT = "8000"
$env:APP_MAX_UPLOAD_SIZE_MB = "100"
uvicorn app.main:app --host $env:APP_HOST --port $env:APP_PORT --reload
```

Open <http://127.0.0.1:8000>. The first time, create a user from **Utilisateurs**.
On a property page, use **Documents** to browse the virtual folder tree, apply its suggested
folder template, upload into the selected folder, and manage sensitive-document flags.
The SQLite database and managed files are stored in `APP_DATA_DIR`; the application creates
the directory along with its `files` and `thumbs` subdirectories at startup. From a property,
open **Photos** to drop or select multiple images, group them by room/context, edit captions,
choose a cover photo, and view or download originals. Gallery cards load only 320 px thumbnails;
the fullscreen viewer loads a JPEG display derivative capped at 1600 px. Originals are stored
unchanged by SHA-256, with one thumbnail and one display derivative per unique image. Uploads
are processed one at a time.
Uploads are limited to 100 MiB per file by default; change `APP_MAX_UPLOAD_SIZE_MB` to
configure the limit. Document data is stored by SHA-256, independently of display names.
From the dashboard, open a property to add key information, tenants and events; verify the
rented/vacant status and monthly rent total, then open **Fiche d’urgence** and use **Imprimer**
to check the print layout.

Import the existing document archive in dry-run mode first. The default mapping is
`scripts/import_mapping.toml`; a CSV report is optional and is never written inside the source:

```powershell
python scripts/import_folder.py "C:\Users\antoi\Nextcloud\Documents\Immobilier\17 av Jean Rieux" --report reports/import.csv
```

Review the report, then add `--apply` to create the properties, folders, documents and loan
application links in the configured `APP_DATA_DIR`. The importer copies files into managed storage
and never changes the source. It refuses to apply an import from inside `data/`.

Run the tests with:

```powershell
python -m pytest
```

## Run on Linux

```bash
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
export APP_DATA_DIR=./data
export APP_HOST=127.0.0.1
export APP_PORT=8000
export APP_MAX_UPLOAD_SIZE_MB=100
uvicorn app.main:app --host "$APP_HOST" --port "$APP_PORT"
```

Open <http://127.0.0.1:8000>. For a server reachable from other machines, set `APP_HOST=0.0.0.0`
and place the application behind an HTTPS reverse proxy. Back up the SQLite database and both the `files` and `thumbs` directories together.

## Tests

The pytest suite exercises user and property creation, per-user visibility, property access
control, practical information, tenant date/status calculations, property and emergency-sheet
rendering, document and photo upload/deduplication/deletion, photo EXIF/orientation and cover
selection, document ZIP export, virtual folders, and loan applications (templates, checklist,
attachments, integer comparison and application ZIP export), plus folder import mapping,
streamed hashing, cleanup, deduplication and apply idempotency.
