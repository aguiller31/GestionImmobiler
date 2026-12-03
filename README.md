# Gestion immobilière

Application web personnelle de gestion immobilière : utilisateurs sans mot de passe, biens, informations pratiques et base SQLite locale.

La fiche de chaque bien regroupe les informations pratiques, les locataires et leur historique,
le statut loué/vacant, les événements, les contacts, les derniers documents et factures. Les
informations principales, locataires, événements et informations pratiques se modifient depuis
la fiche avec HTMX. La fiche d’urgence est accessible depuis le bien et dispose d’une mise en
page imprimable. Les contacts peuvent être associés à plusieurs biens, demandes de prêt et
documents; leur fiche regroupe les documents accessibles et leurs éventuelles suggestions.

L’import JSON versionné (`gestion-locative/1`) propose un modèle, un prompt à transmettre
manuellement à une IA externe, une prévisualisation et une application transactionnelle. Le
serveur n’appelle jamais une IA. Les exports et manifestes excluent les documents sensibles.
Les imports sont limités à 5 MiB par défaut (`APP_JSON_IMPORT_MAX_SIZE_MB`, configurable de
1 à 50 MiB); chaque import appliqué est historisé et peut être annulé depuis **Import JSON**.

Les documents sont classés dans une arborescence virtuelle propre à chaque bien, sans copie des
fichiers : chaque contenu reste stocké une seule fois sous son empreinte SHA-256. Les documents
sensibles sont signalés explicitement et exclus par défaut de l’indexation textuelle des PDF.

## Run in dev (Windows / PowerShell)

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:APP_DATA_DIR = ".\data"
$env:APP_HOST = "127.0.0.1"
$env:APP_PORT = "8000"
$env:APP_MAX_UPLOAD_SIZE_MB = "100"
$env:APP_SQL_ECHO = "0"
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

Open **Inventaire** on a property to add rooms from furnished-apartment templates, edit items,
quantities and condition, attach photos, and link same-property purchase invoices or tickets.
The inventory summary is indicative; photos are processed sequentially through the existing
photo storage and thumbnail pipeline. Use the print option to include or omit thumbnails and
export a UTF-8 semicolon-delimited CSV.

Open **États des lieux** from a property to snapshot its active inventory for an entry
inspection, then create the exit inspection from that entry record. The phone-friendly fill
page autosaves edits, supports room/item photos and meter readings, and tracks checked items
before finalization. Compare exits with entries, manage issues and indicative deposit amounts,
print the report with an optional photo appendix, and attach the signed PDF in **Locataires et
baux**. Existing archive PDFs can also be linked as legacy inspections without detail. Issue
totals use integer cents and do not apply wear rules or legal calculations.

Pour importer des données saisies manuellement, ouvrez **Import JSON** depuis la navigation ou
depuis un bien. Téléchargez le modèle et le prompt, transmettez-les avec vos documents à votre
outil d’IA externe si vous le souhaitez, puis collez ou téléversez son JSON. Vérifiez chaque
ligne, désélectionnez les éléments à ignorer et appliquez. Les modifications ne sont enregistrées
qu’après confirmation; **Historique et annulation** permet de restaurer un lot.
Les documents sensibles sont exclus du manifeste et du prompt par défaut.

Pour préparer une annonce, ouvrez **Annonces** depuis un bien. Les champs sont préremplis depuis
le bien, le locataire courant, les informations DPE/GES et les photos ; modifiez-les puis ouvrez
le **Mode publication** pour copier les champs, cocher votre progression et télécharger les
photos ordonnées en ZIP. « Dupliquer » crée un nouveau brouillon sans historique de publication.
L’application ne publie pas l’annonce et ne contacte aucun service externe. Les limites
Leboncoin initiales et la liste de critères sont dans `app/data/listing_platforms.toml` et restent
à vérifier sur la plateforme.

Open **Contacts** to create people and organizations, add aliases and assign property roles.
From a document preview, use **Personnes** to link an existing contact or create one; use a
contact’s **Apparaît dans** section to open or unlink its documents. Full-text contact suggestions
are only searched when **Chercher dans les documents** is clicked and the optional text index is
available. To seed a reviewed TOML list, copy and edit `scripts/seed_contacts.example.toml`, then
run:

```powershell
python scripts/seed_contacts.py --input scripts/seed_contacts.toml
```

The seed script links bank contacts to matching loan applications and uses matching lease dates
to choose current/former tenant roles. It never infers contacts from document filenames; replace
all example property keys and family/notary placeholders before running it.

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

For local query inspection, set `$env:APP_SQL_ECHO = "1"` before starting the app. Bound parameter
values are hidden from SQLAlchemy logs; leave this disabled in Pi deployments.

## Run on Raspberry Pi

See [deploy/README-pi.md](deploy/README-pi.md) for installation, service management, backup and
restore. The application listens on port 8080 there and provides `/health` plus a French `/status`
page. Text search is optional (`FTS_ENABLED=0` disables it); sensitive documents are not indexed
unless explicitly enabled with `FTS_INDEX_SENSITIVE=1`.

## Tests

The pytest suite exercises user and property creation, per-user visibility, property access
control, practical information, tenant date/status calculations, contact matching, visibility,
merge and linked-document workflows, property and emergency-sheet rendering, document and photo
upload/deduplication/deletion, photo EXIF/orientation and cover
selection, document ZIP export, virtual folders, and loan applications (templates, checklist,
attachments, integer comparison and application ZIP export), plus folder import mapping,
streamed hashing, cleanup, deduplication and apply idempotency. Inventory coverage includes
room-template idempotency and normalized uniqueness, nonnegative quantities, move/duplicate,
photo and document link safety, integer-cent totals, CSV output, and a 200-item query-count
assertion (3 inventory queries; 7 total for the rendered inventory request). Inspection
coverage includes inventory snapshots, linked exits and comparison statuses, finalization and
reopening, inventory-apply preview/idempotency, legacy PDFs, issue/deposit cent arithmetic,
photo link cascades, signed-scan document tagging, member visibility, and 100-item fill and
comparison query-count assertions (16 and 22 statements respectively).
Listing tests cover property and tenant prefill, DPE/GES matching, editable-template placeholder
substitution, TOML limits, inventory text, draft duplication, readiness, ordered ZIP names,
integer-cent publication snapshots, constant listing-card query counts, and editor/publication
page rendering.
