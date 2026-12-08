# Specifications

This folder holds the functional and technical requirements of Gestion immobilière. Each
requirement is verified by one or more automated tests, and every test verifies at least one
requirement. The link is checked in CI by `scripts/check_traceability.py`, which also writes the
[traceability matrix](traceability.md).

## Documents

| File | Area | Prefix |
| --- | --- | --- |
| [01-platform.md](01-platform.md) | Configuration, database, deployment, backups, monitoring, HTTP security, documentation | `PLAT` |
| [02-access.md](02-access.md) | Users, sign-in, passkeys, roles and sharing, data isolation | `ACC` |
| [03-properties.md](03-properties.md) | Properties, kinds, key information, entities, merge, navigation | `PROP` |
| [04-documents.md](04-documents.md) | Documents, folders, library on disk, photos, text index, suggestions | `DOC`, `LIB`, `PHO` |
| [05-imports.md](05-imports.md) | Folder import, JSON import and export | `IMP` |
| [06-tenancy.md](06-tenancy.md) | Leases, tenants, co-tenants, guarantors, deposit, privacy, tenant portal | `TEN` |
| [07-rent.md](07-rent.md) | Rent tracking, payments, receipts, reminders, revisions, charges, rent control | `RENT` |
| [08-finances.md](08-finances.md) | Expenses, finances, bank, cash flow, loans, tax, accounting export, short stays | `FIN`, `LOAN`, `TAX` |
| [09-contacts.md](09-contacts.md) | Contacts, interactions (e-mail, calls), timeline, outgoing e-mail | `CON`, `COM` |
| [10-inventory.md](10-inventory.md) | Inventory, inventory import, inspections (état des lieux) | `INV`, `INS` |
| [11-letting.md](11-letting.md) | Listings, candidates, loan application files | `LET` |
| [12-upkeep.md](12-upkeep.md) | Diagnostics, maintenance, claims, contracts and subscriptions | `UPK` |
| [13-integrations.md](13-integrations.md) | Calendar sync, push notifications, API and webhooks, PWA | `INT` |
| [14-interface.md](14-interface.md) | Pages, search, onboarding, browser-level checks | `UI` |
| [15-letters.md](15-letters.md) | Letters: acceptances, refusals, notices, drafts, templates, lease templates | `LTR` |

## Writing a requirement

A requirement is a level-3 heading with a unique ID and a short title, then its text:

```markdown
### LOAN-002 Schedule matches the bank's table

**Statement.** The schedule SHALL ...

**Rationale.** Why it matters (optional).

**Verified by:**
- `tests/test_loans.py::test_schedule_matches_a_bank_table_to_the_cent`
```

Rules:

1. **IDs are permanent.** `AREA-NNN`, numbered in order inside a file. A removed requirement keeps
   its number retired; do not reuse it.
2. **Keywords.** SHALL marks a mandatory behaviour, SHOULD a recommended one, MAY an option
   (RFC 2119 meaning). One behaviour per sentence.
3. **Observable.** Describe what a user, an administrator or another system can observe, not the
   code that produces it. Name pages by their path and French labels in « guillemets » as shown.
4. **Verified.** List every test that checks the requirement as a pytest node ID, without the
   parameter part (`tests/file.py::test_name`). Parametrized tests count once.
5. **Units.** Money is in integer cents, rates in basis points (or thousandths of a percent where
   stated), dates are ISO in storage and `DD/MM/YYYY` on screen.

## Changing behaviour

1. Update or add the requirement first.
2. Write or change the test and list it under « Verified by ».
3. Implement.
4. Run `python scripts/check_traceability.py` to refresh the matrix, then `python -m pytest`.
5. Commit the spec, the test, the code and `traceability.md` together.

CI runs `python scripts/check_traceability.py --check`: it fails on an unknown test, a requirement
without test, a duplicate ID, a test that verifies no requirement, or an outdated matrix.
