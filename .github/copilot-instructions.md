# Project: Rental property manager (gestion-locative)

Small web tool to manage rental properties (apartments, parking spots, cellars):
their documents (PDF), photos, invoices, tenants and key info.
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
   - User-provided file names are NEVER used as disk paths.
   - Terminal commands you suggest or run must work in PowerShell (venv activation:
     `.venv\Scripts\Activate.ps1`). Do not use bash-only syntax in dev instructions;
     provide a Linux variant separately for the Pi.
3. Storage space is unlimited, RAM/CPU is not. Stream files (never load a large PDF fully into
   memory), process batches sequentially.
4. No frontend build step (no npm, no bundler). Jinja2 + HTMX + Pico.css, vendored in
   `app/static/` (no CDN: the Pi may be offline). Vanilla JS only when needed.
5. No access control required, but still validate all inputs (path traversal, max size,
   MIME types) because the data is personal.

## Stack
Python 3.11+, FastAPI + uvicorn (single worker, synchronous endpoints unless there is a
clear reason), SQLModel/SQLAlchemy + SQLite (WAL, foreign_keys=ON), Jinja2, python-multipart,
Pillow, pypdf. Tests: pytest. Do NOT add any other dependency without asking me first.

## Document storage principle
A file is stored ONCE: `data/files/<first 2 chars of hash>/<sha256>`.
The `Document` table holds display name, category and metadata. The same physical file can be
linked to several contexts through tags, never copied. Uploading a file whose hash already
exists is detected and reported, without creating a second physical copy.
Deleting a document removes the physical file only if no other record references the hash.

## Conventions
- Code, identifiers, comments and commit messages in English. User interface text in French.
- Configuration via environment variables with defaults (`APP_DATA_DIR`, `APP_HOST`,
  `APP_PORT`); provide `.env.example`.
- ISO dates in the database, DD/MM/YYYY in the UI. Money stored as integer cents.
- Business logic lives in `app/services/`, not in route handlers.
- No over-engineering: no needless abstraction layers, no classes without a reason.
- Pin dependency versions in `requirements.txt`.
- After each step: run tests, update the "Run" section of README.md, and propose a clear
  git commit message.

## Target layout
```
gestionImmobilier/
  app/ main.py, config.py, db.py, models.py, services/, routes/, templates/, static/
  scripts/ import_folder.py, backup.py
  tests/
  data/        (git-ignored: app.db, files/, thumbs/)
  deploy/      (gestionImmobilier.service, README-pi.md)
  requirements.txt, .env.example, README.md
```

## How to work with me
- Before writing code for a new step, summarize your plan in a few lines and flag ambiguous
  choices. Ask at most 3 questions, only if blocking; otherwise state your assumption and go on.
- Do only the requested step. Do not anticipate later steps.
- At the end, report: what was done, how to test it manually, known limitations.