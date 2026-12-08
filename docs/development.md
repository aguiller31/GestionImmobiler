# Development

How to work on the code: set-up, conventions, tests, the definition of done, and how a change
reaches the Raspberry Pi. Read [architecture.md](architecture.md) first for the layout and the
rules of each layer.

- [Set-up](#set-up)
- [Project rules](#project-rules)
- [Making a change](#making-a-change)
- [Tests](#tests)
- [Specifications and traceability](#specifications-and-traceability)
- [Database changes](#database-changes)
- [Front end](#front-end)
- [Generated documents (PDF)](#generated-documents-pdf)
- [Continuous integration](#continuous-integration)
- [Releases](#releases)
- [Demo data and presentation video](#demo-data-and-presentation-video)

## Set-up

Python 3.11 (the version of Raspberry Pi OS) or newer.

```bash
python3 -m venv .venv
```

```bash
. .venv/bin/activate
```

```bash
python -m pip install -r requirements-dev.txt
```

```bash
APP_DATA_DIR=./data MAIL_SYNC_INTERVAL_MIN=0 uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

On Windows, see [installation.md](installation.md#windows-powershell). `MAIL_SYNC_INTERVAL_MIN=0`
keeps the background Gmail synchronisation off while you develop; `APP_SQL_ECHO=1` logs SQL
statements (parameter values hidden). Every setting is listed in
[configuration.md](configuration.md).

`data/`, `.env`, backups, certificates, keys and WireGuard configurations are ignored by git and
must never be committed.

## Project rules

| Rule | Why |
| --- | --- |
| **Light enough for a Raspberry Pi.** One Uvicorn worker, SQLite, no background process outside the app, memory measured (about 80 MB). | Production is a Pi on a home network. |
| **No new dependency** without the owner's approval. The PDF writer, CBOR decoder, Web Push and iCalendar code use the standard library. | Fewer updates and attack surface; installs on ARM without compilers. |
| **No build step.** Jinja2, HTMX, plain CSS and small JS files served as they are. | Nothing to compile on the Pi or in CI. |
| **Business logic in `app/services/`.** Routes parse, check access, call a service, render. | Scripts, workers and pages share the same rules; services are tested without HTTP. |
| **Money in integer cents**, rates in basis points or thousandths of a percent; `Decimal` for parsing, never `float`. | No rounding drift; amounts match bank statements to the cent. |
| **Dates ISO in the database**, `DD/MM/YYYY` on screen (`strftime("%d/%m/%Y")`), French month names in documents. | Sortable storage, French display. |
| **Files with `pathlib`** and `encoding="utf-8"`; every disk path built by `services/library.py`. | Windows and Linux behave the same; no path traversal. |
| **No N+1 queries.** Lists load related rows in bulk; pages that grow have a test asserting their query count. | The Pi's SD card is slow. |
| **English** for code, comments, commits and documentation; **French** for the interface and generated documents. | The users are French; the code is shared. |
| **Personal data stays home.** Tests use fictitious people; real documents (leases, payslips, scans) are never committed. The server calls no AI and no third-party service except the user's own mail and Nextcloud accounts. | Privacy (RGPD). |
| **Keep README, CHANGELOG, `.env.example` and the docs up to date** in the same change. | The documentation is part of the product. |

## Making a change

1. **Specify.** Add or update the requirement in [docs/specs](specs/README.md) (one behaviour per
   sentence, SHALL/SHOULD/MAY).
2. **Test.** Write the test that shows the behaviour, list it under « Verified by ».
3. **Implement** in a service, then the route and the template.
4. **Check in the browser** on a computer and at phone width (390 px). For a printed page, use
   the browser's print preview (or `page.pdf()` in Playwright with the print media).
5. **Document**: user guide (and README when the feature list changes), `CHANGELOG.md` under
   « Unreleased », `.env.example` and [configuration.md](configuration.md) for a new setting,
   [data-model.md](data-model.md) for a migration.
6. **Run** `python scripts/check_traceability.py` and the whole suite on Python 3.11 and the
   latest version.
7. **Commit** with a short English subject in the imperative (« Add the bail mobilité »), and a
   body saying why when it is not obvious.

### Definition of done

- The requirement, its tests and the traceability matrix agree (`check_traceability.py` reports
  0 problems).
- `python -m pytest` passes; `E2E=1 python -m pytest tests/e2e` passes when a page changed.
- Pages render without console error, fit a phone screen, keep labels on every field.
- Legal wording (leases, letters, deadlines) is checked against an official source
  (service-public.gouv.fr, Légifrance) and cites only articles that were verified.
- The CHANGELOG and the documentation say what changed for the user.

## Tests

```bash
python -m pytest
```

The suite (about 500 tests, a minute or two) needs no network and no browser. Useful fixtures in
`tests/conftest.py`:

| Fixture | Gives |
| --- | --- |
| `database_engine` | A fresh SQLite database in a temporary folder, migrations applied. |
| `session` | A SQLModel session on it. |
| `client_for` | A FastAPI `TestClient` signed in as a given user. |

Patterns used throughout:

- **Query counts**: attach a `before_cursor_execute` listener to the engine and assert the number
  of statements for a page with many rows (see `tests/test_inventory.py`).
- **HTMX answers**: send `HX-Request: true` and check the fragment and the `HX-Trigger` toast.
- **Generated PDFs**: extract the text with `pypdf` and assert on sentences, highlights and pages
  (see `tests/test_lease_clauses.py`).
- **Dates**: services that depend on the day take a `today` argument; pass it instead of
  freezing the clock.

### Browser tests

`tests/e2e` seeds the demo data, starts the app with Uvicorn and drives Chromium with Playwright.
Every main page and every tab of a property must load without HTTP or JavaScript error, fit a
390 px screen without horizontal scrolling and pass basic accessibility checks (UI-010, UI-011).

```bash
python -m playwright install chromium
```

```bash
E2E=1 python -m pytest tests/e2e
```

They are skipped without `E2E=1`. Set `E2E_CHROMIUM` to use an existing Chromium binary.

## Specifications and traceability

Requirements live in [docs/specs](specs/README.md), one file per area. Each names the tests that
verify it; each test verifies at least one requirement. `scripts/check_traceability.py`:

- fails when a requirement names a test that does not exist, when a test is not listed anywhere,
  or when an ID is used twice;
- rewrites [traceability.md](specs/traceability.md) (with `--check` it fails instead when the
  matrix is out of date, as in CI).

`tests/test_traceability.py` runs the same check inside the suite (PLAT-060).

## Database changes

Migrations are ordered functions in `app/db.py`, tracked with `PRAGMA user_version`, applied at
start-up. They only add tables and columns. See
[data-model.md](data-model.md#writing-a-migration) for the steps; mention every migration in the
CHANGELOG, since users must back up before upgrading.

## Front end

- **Templates**: `app/templates/`, pages extend `base.html`; HTMX fragments in `partials/`.
  Actions answer the updated fragment and a toast (`HX-Trigger: {"app-toast": "…"}`); without
  JavaScript the same form posts and redirects.
- **Layout**: a sidebar on wide screens; below 1024 px a top bar and a bottom tab bar whose
  « Plus » opens a native `popover`. Property pages share `partials/property_tabs.html`.
- **CSS cascade layers**: `app/static/css/app.css` declares `@layer pico, legacy, app;`, imports
  Pico into `pico` and keeps historical rules in `legacy`; `app/static/css/design.css` holds the
  current design in `app`, which wins whatever the selector specificity. New styles go into
  `design.css`. Print rules sit in a top-level `@media print` block of `app.css`.
- **Tokens** (`:root` in `design.css`): page `#f3f4f7`, ink `#161b29`, woad blue `#2b4c8c` for
  actions and links, brick `#a64f39` for the logo, green only for « payé » or « OK »; radii 6, 8
  and 12 px; controls 36 px high (44 px on touch screens).
- **Font**: Instrument Sans, variable, self-hosted in `app/static/fonts/` (SIL Open Font
  License), preloaded and precached.
- **Modern CSS with fallbacks**: `:has()`, `color-mix()`, `@starting-style`, `field-sizing`,
  `text-wrap: balance`, animated `<details>`, cross-document View Transitions;
  `prefers-reduced-motion` turns animations off.
- **Formatting**: amounts with the Jinja filter `|euros` (`1 234,50 €`), decimals with
  `|decimal_fr` (`app/services/formatting.py`).
- **Icons**: an SVG sprite, `app/static/icons.svg`, used with the `icon()` macro of
  `partials/icons.html`.
- **Service worker**: `app/static/js/sw.js`, served at `/sw.js` with the version of the shell
  files; changing a shell file changes the version and the clients show « Mettre à jour ».

## Generated documents (PDF)

`app/services/simple_pdf.py` writes PDFs with the standard Helvetica fonts, without any
dependency: a document is a list of `Line(text, size, bold, align, space_before, image,
new_page, highlight)`. Text widths use the real Helvetica metrics, so wrapping and highlights
(`highlight="yellow"` for a line, `mark()` for an inline orange span) follow the text. Leases are
built in `services/lease_doc.py`, guarantor forms in `services/surety_docs.py`, letters and
receipts in their own services. Assert on the extracted text in tests.

## Continuous integration

`.github/workflows/ci.yml` runs on every pull request and on `main`:

| Job | What it checks |
| --- | --- |
| Static checks and spec traceability | `pip check`, every module compiles, `check_traceability.py --check`. |
| Tests (Python 3.11 and 3.13) | The whole suite, with a JUnit report kept 14 days. |
| Browser | The Playwright tests against the demo data. |
| Docker image | The image builds, starts and answers `/health`. |

A pull request is merged only when every job is green.

## Releases

1. Move the « Unreleased » entries of `CHANGELOG.md` under the new version and date.
2. Set `__version__` in `app/__init__.py` to the same number (shown in the sidebar and on
   `/status`; PLAT-004).
3. Tag the commit `vX.Y.Z`.
4. Upgrade the Pi as described in [installation.md](installation.md#upgrading): back up, pull,
   restart; migrations run at start-up.

## Demo data and presentation video

`app/demo_seed.py` creates fictitious properties, tenants, documents, loans, inventory,
check-in reports, letters, short stays and exchanges through the application's own routes, called
in-process by a small ASGI client (no httpx, so it runs on the Pi); `scripts/demo.py` runs it and
starts the demo mode, `app/services/demo.py` holds the seeding, the restore, the guided tour and
the outbound guards. In the real application, `app/services/demo_host.py` builds the data, starts
and stops the demo process, and `app/demo_proxy.py` forwards a visiting browser's requests to it
(only `demo__` cookies, renamed both ways) (see [installation.md](installation.md#demo-data)). When a feature is added, add it to the
seed and, if it is worth showing, a step to `demo.tour()`: `tests/test_demo.py` opens every step.
The browser tests use the same seed (through `promo/scripts/seed_demo.py`, kept as a wrapper). `promo/` also holds
the presentation video (Remotion) and the scripts that capture its screenshots; see
[promo/README.md](../promo/README.md).
