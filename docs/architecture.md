# Architecture

Gestion immobilière is a self-hosted web application for a family managing a few dozen rental
properties. It runs on a Raspberry Pi 4 shared with other services, so every design choice favours
low memory, low CPU and no moving parts.

## Constraints that shape the design

| Constraint | Consequence |
| --- | --- |
| Raspberry Pi 4, 4 GB RAM shared with other services | Target < 100 MB RSS at idle; one Uvicorn worker; background work in a few daemon threads; files streamed, never loaded whole. |
| Development on Windows, production on Linux (arm64) | `pathlib` everywhere, `encoding="utf-8"` on every `open`, no symlinks, no shell calls, only dependencies with wheels for both. |
| May run offline | No CDN: HTMX, Pico.css and the font are vendored in `app/static/`. |
| No build step | Server-rendered Jinja2 templates, HTMX for partial updates, a few small vanilla JS files. |
| Personal data | Input validation everywhere (paths, sizes, MIME types), sensitive flag on documents, optional sign-in, encrypted backups. |

## Stack

| Layer | Technology |
| --- | --- |
| HTTP server | Uvicorn, one worker (`--workers 1`) |
| Web framework | FastAPI (synchronous endpoints) |
| Persistence | SQLite in WAL mode via SQLModel / SQLAlchemy; FTS5 for PDF text |
| Templates | Jinja2, HTMX 1.x, Pico.css plus `app/static/css/design.css` (cascade layers) |
| Files | Pillow (images), pypdf (PDF text), a minimal PDF writer in `services/simple_pdf.py` |
| Crypto | `cryptography` (backup encryption, Web Push, passkeys); scrypt and HMAC from the standard library |
| Tests | pytest, httpx (TestClient), Playwright (browser tests only) |

No other runtime dependency is allowed without the owner's approval (see
[development.md](development.md)).

## Code layout

```
app/
  main.py            FastAPI app, lifespan (start/stop of background workers), middleware order
  config.py          Settings read from environment variables, validated at start-up
  db.py              Engine, SQLite pragmas, MIGRATIONS (ordered, tracked with PRAGMA user_version)
  models.py          SQLModel tables and enums
  middleware.py      Security headers, CSRF origin check, rate limit, sign-in, read-only role
  demo_proxy.py      Forwards a demo visitor's requests to the demo process (see below)
  demo_seed.py       Builds the fictitious demo data through the application's own routes
  errors.py          Error pages for browser navigations (HTMX and the API keep JSON)
  timeutil.py        utcnow() (naive UTC, replaces the deprecated datetime.utcnow)
  routes/            HTTP handlers: parse input, call services, render templates
  services/          Business logic, one module per domain (no HTTP objects)
  templates/         Jinja2 pages and partials (partials/ for HTMX fragments)
  static/            CSS, JS, icons, vendored libraries, PWA assets
scripts/             Command-line tools calling the same services (backup, restore, imports...)
tests/               pytest suite; tests/e2e/ for browser tests (E2E=1)
docs/                This documentation and the specifications (docs/specs/)
deploy/              Raspberry Pi service file, HTTPS helper, Windows VPN client package
promo/               Presentation video sources (Remotion) and screenshots tooling
```

### Rules

- **Routes are thin.** A handler checks access, parses the form with a service `parse_*`
  function, calls a service and renders a template. Business rules never live in `routes/`.
- **Services are reusable.** Scripts and background workers call the same functions as the web
  pages; there is no raw SQL duplicating a business rule.
- **One disk-path builder.** Every file name that reaches the disk goes through
  `services/library.py` (sanitizer, unique names, `resolve` refusing paths outside the library).
- **Constant query counts.** List pages load related rows in bulk; tests assert the number of
  queries for the pages that can grow (documents, inventory, contacts, timeline, agenda...).

## Request flow

```
Browser ──HTTP──▶ Uvicorn ──▶ SecurityMiddleware      headers, cross-site check, rate limit
                              SignInMiddleware        session cookie when sign-in is on
                              ReadOnlyMiddleware      403 for viewers on /properties/<id>/ changes
                              CalendarChangesMiddleware  wakes the CalDAV worker after a change
                              EmptyQueryMiddleware    drops empty query parameters (?page=)
                              ▼
                         routes/*  ──▶ services/*  ──▶ SQLModel Session ──▶ SQLite (WAL)
                              │                     └─▶ services/library.py ──▶ files on disk
                              ▼
                         Jinja2 template (full page, or partial when HX-Request is set)
```

HTMX requests (`HX-Request: true`) receive the fragment to swap; the same URL without HTMX
returns a full page or a redirect, so every action also works without JavaScript.

## Storage

```
APP_DATA_DIR/                  never synchronised, never inside the library
  app.db (+ -wal, -shm)        SQLite database
  thumbs/                      derived images, keyed by SHA-256 (regenerable)
  trash/                       deleted documents until TRASH_RETENTION_DAYS
  tmp/                         upload spool (APP_TMP_DIR overrides)
  vapid.pem                    Web Push server key
  backup-status.json, monitoring.json
APP_LIBRARY_DIR/               human-readable, may be synchronised by Nextcloud
  <Property>/<folder path>/<original file name>
APP_BACKUP_DIR/                nightly backups (database + hard-linked files)
```

The database is the index (`Document.rel_path`, `Photo.rel_path`, SHA-256, metadata); the disk is
the source of truth for content. The library scan reconciles files renamed or moved outside the
app by their hash. Configuration refuses overlapping directories (library inside thumbs, database
inside the library, temporary folder inside the library).

## Background workers

Started in `lifespan` (`app/main.py`) and stopped in reverse order. Each is a daemon thread with
its own database session and a stop event; failures are logged and never crash the web server.

| Worker | Module | Trigger |
| --- | --- | --- |
| PDF text indexer | `services/text_index.py` | Queue of new documents; caps pages and characters |
| Library scan | `services/library.py` | At start-up (`LIBRARY_SCAN_ON_STARTUP`) and every `LIBRARY_SCAN_INTERVAL_MIN` |
| Phone call watcher | `services/call_import.py` | Polls each user's calls folder every `CALL_IMPORT_POLL_SEC` |
| Gmail sync | `services/mail_imap.py` | Every `MAIL_SYNC_INTERVAL_MIN` for accounts with automatic sync |
| CalDAV sync | `services/calendar_sync.py` | After a change (middleware) and every `CALDAV_SYNC_INTERVAL_MIN` |
| Backups | `services/backups.py` | Nightly at `BACKUP_HOUR` |
| Rent e-mails | `services/rent_mail.py` | Daily: automatic notices and receipts |
| Push digest | `services/push.py` | Daily after `NOTIFY_HOUR` |
| Weekly e-mail summary | `services/digest.py` (same thread) | Mondays after `NOTIFY_HOUR` |
| Monitoring | `services/monitoring.py` | Hourly checks, alerts on change |
| Demo host | `services/demo_host.py` | Builds the demo data a minute after start-up (and each month), stops the demo process after `DEMO_IDLE_MIN` idle minutes |

« Découvrir la démo » runs a second Uvicorn process (`DEMO_MODE=1`) on 127.0.0.1 with its own data
directory (`DEMO_DIR`) and a whitelisted environment. A browser that entered the demo carries the
`demo_visit` cookie; `DemoProxyMiddleware`, placed before the sign-in check, streams its requests
to that process and sends back only cookies renamed with a `demo__` prefix, so the real session
never reaches the demo and the demo's cookies never reach the real application.

## Data conventions

- Money: integer cents (`*_cents`). Rates: integer basis points (`rate_bp`, 3.45 % = 345) or
  thousandths of a percent where more precision is needed (`insurance_rate_mpct`). Decimal
  arithmetic with `ROUND_HALF_UP`; never floats for money.
- Dates: ISO in the database, `DD/MM/YYYY` in the interface; times stored in naive UTC.
- Text: code, identifiers, comments and commits in English; the interface in French.

See [data-model.md](data-model.md) for the tables and migrations.

## Front end

- `templates/base.html`: application shell (collapsible sidebar on desktop, tab bar on phones),
  toasts for HTMX errors, loading bar, SVG icon sprite.
- `static/css/design.css`: design tokens and components in `@layer app`, on top of Pico.css;
  light and dark themes follow the system.
- `static/js/ui.js`: small enhancements (dialogs, bulk selection, scroll restoration after
  actions, suggestion buttons). Other JS files are page-specific.
- PWA:
  - manifest (`/manifest.webmanifest`): icons (any, maskable, monochrome), screenshots, shortcuts
    (Agenda, Finances, Documents, Importer), `display_override` with `window-controls-overlay`,
    `launch_handler`, `handle_links`;
  - service worker (`/sw.js`, from `static/js/sw.js` with the asset version): precached shell,
    network-first pages with navigation preload, the last 60 pages per user kept for offline
    reading with a banner (forms are never replayed), « Mettre à jour » when a new version is
    ready;
  - share target and file handlers landing on `/share`; Badging API for overdue items;
    persistent storage request, cross-document View Transitions, Speculation Rules prefetch,
    safe-area insets. Installation and offline mode need HTTPS (or `localhost`).

## Security model

Summarised here, detailed in [security.md](security.md): optional sign-in (password, TOTP,
passkeys), property roles (owner, manager, viewer), private contacts, CSRF protection by
`Sec-Fetch-Site`/`Origin`, rate limiting, security headers, hashed API tokens and portal links,
encrypted backups, sensitive documents excluded from the text index, exports and AI prompts.
