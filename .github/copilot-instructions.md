# Project: Rental property manager (gestion-locative)

Small web tool to manage rental properties (apartments, parking spots, cellars):
their documents (PDF), photos, invoices, tenants, loan applications, contacts and key info.
Multi-user (simple user switcher, NO authentication / passwords) and multi-property.
Personal/family use: a few users, a few dozen properties at most.

## Hard constraints
1. Production = Raspberry Pi 4 (4 GB RAM, already busy with other services, Raspberry Pi OS
   64-bit, Python 3.11). Code must be very light on CPU and RAM: target < 100 MB RSS at idle,
   no heavy computation inside the request/response cycle.
2. Development = Windows 10/11 with PowerShell and VS Code. The same code must run on both
   without modification.
   - Always use `pathlib`; never hardcode paths or separators.
   - No symlinks, no shell commands from Python, no dependency that lacks a wheel for BOTH
     Windows and Linux aarch64 (check before adding; otherwise pick an alternative).
   - Always pass `encoding="utf-8"` to open().
   - User-provided names MAY be used as disk names only after step 14, and ONLY through the single
     sanitizer in `services/library.py`. Before step 14, they are never used as disk paths.
     Never build a disk path by hand: always go through `services/library.py`.
   - Terminal commands you suggest or run must work in PowerShell (venv activation:
     `.venv\Scripts\Activate.ps1`). Do not use bash-only syntax in dev instructions;
     provide a Linux variant separately for the Pi (only in `deploy/README-pi.md`).
3. Storage space is unlimited, RAM/CPU is not. Stream files (never load a large PDF fully into
   memory), process batches sequentially.
4. No frontend build step (no npm, no bundler). Jinja2 + HTMX + Pico.css, vendored in
   `app/static/` (no CDN: the Pi may be offline). Vanilla JS only when needed, kept small.
5. No access control required, but still validate all inputs (path traversal, max size,
   MIME types) because the data is personal.

## Stack
Python 3.11+, FastAPI + uvicorn (single worker, synchronous endpoints unless there is a
clear reason), SQLModel/SQLAlchemy + SQLite (WAL, foreign_keys=ON), Jinja2, python-multipart,
Pillow, pypdf. Tests: pytest. Do NOT add any other dependency without asking me first
(stdlib `tomllib` and Pydantic v2, already installed with FastAPI, are allowed).

## Document storage principle
Until step 14: a file is stored ONCE by hash in `data/files/<hash[:2]>/<sha256>`.
From step 14 on (the "library"): files live in a real, human-readable tree that Nextcloud can sync:
`<APP_LIBRARY_DIR>/<Property dir>/<folder path>/<original file name>`. The DB (`Document.rel_path`,
`Photo.rel_path`) is the index; the disk is the source of truth for content. Tags, loan applications,
contacts and inspections are DB links, never copies. SHA-256 stays in the DB for duplicate detection
and for reconciling renames/moves made outside the app. The SQLite DB, thumbnails, temp files and the
trash are NEVER inside the library (they are in `APP_DATA_DIR`).

## Conventions
- Code, identifiers, comments and commit messages in English. User interface text in French.
- Configuration via environment variables with defaults (`APP_DATA_DIR`, `APP_HOST`,
  `APP_PORT`, ...); keep `.env.example` up to date.
- ISO dates in the database, DD/MM/YYYY in the UI. Money stored as integer cents,
  interest rates as integer basis points (3.45% = 345). Never use floats for money or rates.
- Business logic lives in `app/services/`, not in route handlers. Scripts call the same service
  functions as the web app; no raw SQL duplicating business rules.
- No over-engineering: no needless abstraction layers, no classes without a reason.
- Pin dependency versions in `requirements.txt`.
- Avoid N+1 queries: list pages must issue a small, constant number of queries (assert it in tests
  when a step asks for it).
- After each step: run tests, update the "Run" section of README.md, and propose a clear
  git commit message.

## Roadmap and current status
The roadmap was revised after steps 1-4 were finished. Prompt files in `.github/prompts/`
are numbered with the NEW numbering below. Any older numbering you may remember from earlier
conversations or files is obsolete.

Done (already implemented; the existing code is the source of truth, read it before extending it):
- 01 foundation: users (cookie switcher), properties (apartment/parking/cellar/other, parent link),
  property members, key info, base page layout.
- 02 documents: upload by streaming, hash storage, duplicate detection, preview/download/rename,
  categories, tags, ZIP export, invoices view, image thumbnails.
- 03 property page: tenants, events, rented/vacant status, emergency sheet, dashboard totals.
- 04 photos: photo gallery by room, EXIF, thumbnails/display versions, cover photo.

To do, in this order (each step has its own prompt file; do ONLY the step requested):
- 05 folders: virtual folder tree per property, `is_sensitive` flag, folder templates.
- 06 loan-applications: loan applications with sections, checklist, status, comparison, ZIP export.
- 07 import-folder: `scripts/import_folder.py`, imports the user's existing archive using a TOML mapping.
- 08 pi-deployment: systemd unit, backup/restore scripts, health page, optional PDF text index (FTS5).
- 09 contacts: people/organizations linked to properties, applications and documents.
- 10 json-import: JSON import/export for data entered manually, designed for external AI extraction.
- 11 inventory: per-property inventory (rooms, items, quantities, condition, photos, purchase document).
- 12 inspections: entry/exit inspections (états des lieux) built from the inventory, comparison, issues, printable report.
- 13 listings: saved rental listings (Leboncoin) to re-publish later, with publication history.
- 14 library: real file tree with original names (Nextcloud-friendly), disk scan/reconciliation, trash.
  Replaces hash-based storage; migrates existing data. Steps 11-13 only use Photo/Document ids, so they
  are unaffected, but any new code must go through `services/library.py`.
- 15 interactions: calls, emails (Gmail via IMAP, read-only, headers only) and notes per contact.

Later ideas (do not build unless asked): due-date alerts (lease end, IRL revision, diagnostics validity),
rent tracking and receipts, loan amortization, copropriété charges, profitability and tax export, SMS metadata import, OAuth Gmail API, call detection from a VoIP provider.

Do not anticipate later steps: no tables, routes, UI or dependencies for a step that was not requested.
If a requested step needs something from an earlier step that is missing or different in the code,
say so and propose the smallest adaptation before continuing.

## Vocabulary (use these exact names in code; French labels in the UI)
- Property ("bien"): apartment | parking | cellar | other.
- Folder ("dossier de classement"): per-property virtual tree. A document sits in at most one
  folder (nullable = "Non classés"). Purely organizational, never a disk path.
- Category: fixed enum that drives logic (invoices view, import, emergency sheet):
  Acquisition, Diagnostics, Copropriété, Bail & locataires, Factures & travaux, Assurance,
  Financement, Impôts, Parking, Autre. A folder may carry a default category.
- Tag: free cross-cutting label (e.g. "Avant achat", "Orpi").
- LoanApplication ("demande de prêt"): one bank's application for a property, with sections,
  a checklist, a status and loan terms. A document can belong to several applications.
- Contact: a person or organization (notary, seller, tenant, syndic, bank, agency...).
- is_sensitive: ID papers, bank statements, payslips, tax notices, etc. Never sent to an external AI
  and never full-text indexed unless explicitly enabled.
- InventoryItem ("objet de l'inventaire"): something present in a property (room, label, quantity,
  condition, optional photos and purchase document). Distinct from Photo and Document.
- Inspection ("état des lieux"): entry or exit snapshot of the inventory for a tenant, with meters,
  keys, issues and photos. An exit inspection is created from its entry inspection.
- Listing ("annonce"): saved text/price/photo selection for a rental ad, re-publishable. The app never
  posts anywhere; the user publishes manually.

## Technical rules for upcoming steps
- Schema changes after step 1 use a tiny migration mechanism based on `PRAGMA user_version`
  (ordered list of migration functions in `db.py`). No Alembic. New tables are created by
  `create_all`; migrations are only for new columns and data fixes. If it does not exist yet,
  the first step that needs it creates it.
- Text matching (names, labels, folder names, bank names) always goes through ONE helper
  `services/text.py::normalize()`: casefold, strip accents, unify apostrophes (’ ‘ ` -> '),
  replace `_` and `-` with spaces, collapse whitespace. Reuse it everywhere, including scripts.
- Config/data files read with stdlib `tomllib` (TOML) live in `app/data/` (templates) or `scripts/`
  (import mapping). No new dependency.
- JSON import schemas use Pydantic v2. No `jsonschema`, no pandas.
- External-AI JSON is untrusted input: validate strictly, never write without a user-confirmed
  preview, never log full personal data.
- Never commit real data: `data/`, `reports/`, `*.csv` reports, `.venv/` and `.env` are git-ignored.
- Scripts that read the user's archive treat the source as READ-ONLY (copy, never move or delete).
- Library: the on-disk tree under `APP_LIBRARY_DIR`. rel_path: path of a file relative to it, always with `/`.
- Interaction ("échange"): a call, email, visit or note with a contact, shown on a timeline.

## Target layout
```
gestion-locative/
  .github/ copilot-instructions.md, prompts/
  app/
    main.py, config.py, db.py, models.py
    services/   storage, folders, applications, contacts, json_import, text, search, inventory, inspections, listings ...
    schemas/    import_v1.py
    routes/     folders, applications, contacts, imports, inventory, inspections, listings ...
    templates/, static/
    data/       folder_templates.toml, loan_templates.toml, inventory_templates.toml ,listing_platforms.toml
  scripts/      import_folder.py, import_mapping.toml, backup.py, restore.py, seed_contacts.py
  tests/
  data/         (git-ignored: app.db, files/, thumbs/)
  reports/      (git-ignored)
  deploy/       gestion-locative.service, README-pi.md
  requirements.txt, .env.example, README.md
```

## How to work with me
- Before writing code for a new step, summarize your plan in a few lines and flag ambiguous
  choices. Ask at most 3 questions, only if blocking; otherwise state your assumption and go on.
- Do only the requested step (see Roadmap).
- At the end, report: what was done, how to test it manually, known limitations, and the
  measurements requested by the step (RAM, query counts).