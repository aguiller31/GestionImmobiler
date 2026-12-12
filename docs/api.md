# API and webhooks

The application offers a small **read-only** JSON API for scripts and dashboards, and **webhooks**
that push every recorded action to an HTTPS endpoint. Both are managed in « Outils → API et
webhooks » (`/settings/api`). Requirements: [INT-020, INT-021](specs/13-integrations.md).

The machine-readable description of every route is at `/openapi.json` (signed in). The generated
`/docs` and `/redoc` pages are turned off because they load their scripts from a CDN.

## Authentication

1. Create a key in « API et webhooks ». It is shown once (prefix `imm_`); only its SHA-256 is
   stored. Delete it from the same page to revoke it.
2. Send it as a bearer token:

   ```bash
   curl -H "Authorization: Bearer imm_..." https://immo.example/api/v1/properties
   ```

A key reads exactly what its user can see (properties they are a member of). A missing or wrong
key answers `401` with `WWW-Authenticate: Bearer`. `/api/` is exempt from sign-in and from the
cross-site check, and is rate-limited like the tenant portal (120 requests a minute per address).

## Conventions

- Amounts are integers in **cents** (`"unit": "cents"`, `"currency": "EUR"` where stated).
- Dates are ISO 8601 (`2026-12-07`).
- Errors are JSON `{"detail": "<French message>"}` with the HTTP status.

## Endpoints

### `GET /api/v1/properties`

The user's properties.

```json
{
  "properties": [
    {"id": 1, "name": "T2 Capitole", "kind": "apartment", "address": "12 rue ..., Toulouse",
     "surface_m2": 42.5, "furnished": false, "archived": false}
  ]
}
```

`kind` is one of `apartment`, `parking`, `cellar`, `other`.

### `GET /api/v1/properties/{id}/tenants`

Leases of one property, most recent first. `404` when the property is not the user's.

```json
{
  "tenants": [
    {"id": 3, "name": "Léa Petit", "email": "lea@example.org", "phone": "06 11 22 33 44",
     "rent_cents": 52000, "charges_cents": 4000, "deposit_cents": 52000,
     "lease_start": "2025-09-01", "lease_end": null, "rent_due_day": 5}
  ]
}
```

### `GET /api/v1/agenda?days=90`

Deadlines of the next `days` days (1–730, default 90): rents, revisions, tasks, lease ends,
diagnostics, contracts, guarantees, deposits, maintenance.

```json
{
  "items": [
    {"date": "2026-12-20", "kind": "contract", "title": "Échéance : Électricité — EDF",
     "detail": "...", "property_id": 1, "property_name": "T2 Capitole", "overdue": false}
  ]
}
```

### `GET /api/v1/finances/{year}`

Yearly totals (1990–2100, else `400`), in total and per property.

```json
{
  "year": 2026, "currency": "EUR", "unit": "cents",
  "totals": {"rent": 624000, "charges": 48000, "stays": 0, "income": 672000,
             "expenses": 210000, "result": 462000},
  "properties": [{"id": 1, "name": "T2 Capitole", "rent": 624000, "...": "..."}]
}
```

## Webhooks

Add an HTTPS URL in « API et webhooks ». A secret is generated for it. Every action written to a
property's history (rent marked as paid, document added, task, lease change...) is posted to the
webhooks of **the property's members only**.

### Request

```
POST <your URL>
Content-Type: application/json
User-Agent: gestion-immobiliere-webhook
X-Immobilier-Event: rent
X-Immobilier-Signature: sha256=<hex HMAC-SHA256 of the raw body with the webhook secret>
```

```json
{"event": "rent", "property_id": 1, "action": "rent", "label": "Loyer de mars coché",
 "target_type": "tenant", "target_id": 3, "occurred_at": "2026-03-05T08:12:44Z", "user_id": 1}
```

### Delivery

- Sent from a background thread right after the action; 5-second timeout; no retry.
- The last status (`HTTP 200`, or the failure) is shown next to the webhook. « Tester » sends a
  test event.
- A failing receiver never blocks or fails the action in the application.

### Verifying the signature

Python:

```python
import hashlib
import hmac

def is_valid(secret: str, body: bytes, header: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)
```

Always compute the HMAC on the raw body bytes, before parsing the JSON.

## Other machine-readable outputs

| URL | Format | Content |
| --- | --- | --- |
| `/health` | JSON | Service status and checks (see [operations.md](operations.md#health-and-status)) |
| `/agenda.ics` | iCalendar | Deadlines, for a calendar application |
| « Finances » CSV export | CSV (French: `;`, decimal comma, UTF-8 BOM) | Yearly summary |
| `/finances/fec` | Text (tab separated) | Accounting entries, French chart of accounts |
| Loan schedule CSV | CSV | Amortization table |
| JSON export of a property | JSON (`gestion-locative/1`) | Re-importable data (see [user-guide.md](user-guide.md#json-import-and-export)) |
