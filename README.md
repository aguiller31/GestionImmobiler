# Gestion immobilière

A self-hosted rental management application for a French private landlord: properties,
documents, leases, rent, candidates, inventory and check-in reports, finances and taxes, in one
web app that runs on a Raspberry Pi at home. The interface and the generated documents are in
French; the code and this documentation are in English.

![Dashboard with an overdue rent](promo/video/public/shots/dashboard-late.jpg)

## What it does

| Area | Highlights |
| --- | --- |
| **Properties** | Apartments, houses, parking spaces and cellars, each with the features that apply; key information, emergency sheet, keys and badges, diagnostics with legal validity, insurances and subscriptions, rent control cap, sharing with other users (owner, manager, read only). |
| **Documents** | A real folder tree on disk (Nextcloud-friendly), uploads of any size, suggested filing read from the name and the PDF text, full-text search, bulk actions, trash, photo gallery with full-screen viewer. |
| **Leases** | The standard lease of the loi du 6 juillet 1989 (furnished or not, bail mobilité) or a Code civil contract for a parking space, with every standard clause and many options; a highlighted draft to send and the lease to sign; guarantor information sheets and guarantee deed; co-tenants, guarantors, Visale; deposit return with its legal deadline; tenant portal. |
| **Rent** | Monthly tracking with overdue alerts, partial payments, receipts, notices and reminders as PDF and e-mail, bank statement matching, IRL revision with its letter, charges settlement, your IBANs and bank RIBs added to the e-mails asking for a payment. |
| **Candidates** | Documents to ask adapted to each situation and dated from today, checks without storing any document, guarantors, income ratio, tailored e-mails, one click from candidate to lease. |
| **Letters** | Visit proposal, thanks for the documents, acceptance, refusal, notice to leave and free messages written from ticked options, also from a contact's exchanges, adapted to the property and the lease, with drafts, duplicates, templates and lease templates; the notice as a PDF letter with its legal checks. |
| **Inventory and check-in reports** | Rooms from templates, items with photos (suggested from their names), import and export; phone-friendly entry and exit reports, comparison, costs, readable A4 prints. |
| **Finances** | Expenses from invoices, yearly summary and CSV, net yield and cash flow, loan schedules to the cent, tax return figures (2044, LMNP), FEC export, SCI and indivisions. |
| **Everyday** | Agenda of every deadline (.ics and Nextcloud sync), tasks, per-user lists of what to do and bring for signings, inspections and visits (reminders the day before and on the day), maintenance contracts, insurance claims, contacts with their e-mail and call history, push notifications, installable app that works offline. |
| **Operations** | Nightly verified (optionally encrypted) backups, full export, health checks with alerts, optional sign-in with passwords, authenticator codes and passkeys, read-only API and signed webhooks, RGPD tools. |

It prepares documents and figures; it is not legal, tax or accounting advice.

## Quick start

Python 3.11 or newer.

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

Open <http://127.0.0.1:8000>: the dashboard asks for your first name, then guides you. To look
around with fictitious data first, run `python -m scripts.demo` and open
<http://localhost:8000/demo> for a guided tour (see [demo mode](docs/installation.md#demo-data)).
Once a password is set, the sign-in page also offers « Découvrir la démo »: the demo starts by itself,
in a separate process that never sees your data (`DEMO_ENABLED=0` to remove it).

For production:

- **Raspberry Pi** (systemd, port 8080): [docs/installation.md](docs/installation.md#raspberry-pi-systemd)
  and the French step-by-step guide [deploy/README-pi.md](deploy/README-pi.md).
- **Docker** (amd64 or arm64): [docs/installation.md](docs/installation.md#docker).
- **HTTPS** (needed to install the app and for passkeys and notifications):
  [docs/installation.md](docs/installation.md#https).

## Documentation

| | |
| --- | --- |
| [User guide](docs/user-guide.md) | Every page and feature, step by step. |
| [Installation](docs/installation.md) · [Configuration](docs/configuration.md) · [Operations](docs/operations.md) · [Security](docs/security.md) | Installing, configuring, backing up, monitoring and securing the application. |
| [API and webhooks](docs/api.md) | Read-only API, signed webhooks, exports. |
| [Architecture](docs/architecture.md) · [Data model](docs/data-model.md) · [Development](docs/development.md) | How the code is organised and how to change it. |
| [Specifications](docs/specs/README.md) | Every requirement, linked to the tests that verify it ([traceability matrix](docs/specs/traceability.md)). |
| [CHANGELOG](CHANGELOG.md) | What changed in each release. |

The index of all documents is [docs/README.md](docs/README.md).

## Tests

```bash
python -m pytest
```

About 500 tests, no network needed. Browser tests (every page, phone layout, accessibility) run
with `E2E=1 python -m pytest tests/e2e` after `python -m playwright install chromium`. Every
requirement in `docs/specs` names its tests and every test verifies a requirement, checked by
`python scripts/check_traceability.py`. CI runs all of it on Python 3.11 and 3.13, plus a Docker
build; see [docs/development.md](docs/development.md#continuous-integration).

## Design choices

- Light enough for a Raspberry Pi: FastAPI, SQLite, Jinja2 and HTMX, one process, no build step,
  few dependencies.
- Your data stays at home: files are plain files in a folder you own, the server calls no AI and
  no third-party service except your own mail and Nextcloud accounts, candidates' documents are
  never stored.
- Money in integer cents, ISO dates in the database and `DD/MM/YYYY` on screen.

## Presentation video

`promo/` holds a short presentation video made with Remotion, independent of the application,
with the scripts that seed the demo data, capture the screens and synthesize the soundtrack. See
[promo/README.md](promo/README.md).
