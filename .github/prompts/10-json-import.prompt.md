---
agent: agent
description: "Step 10: JSON import/export wherever data is entered manually, designed for external AI extraction"
---
Follow `.github/copilot-instructions.md`. This is step 10: JSON import. All previous steps are in place.

Goal: wherever I type data by hand, I can (a) download a JSON template and a ready-to-paste AI prompt, (b) give my
documents plus that template to an EXTERNAL AI, (c) paste or upload the returned JSON, (d) review a preview,
(e) apply. The app never calls any AI and never sends anything out.

## Format (one versioned envelope; every section optional)
```json
{
  "schema": "gestion-locative/1",
  "property":   { "name": "", "kind": "apartment", "address": "", "lot": "", "surface_m2": null, "floor": null,
                  "purchase_price_eur": null, "purchase_date": null, "notes": "" },
  "key_infos":  [ { "label": "", "value": "", "source": "", "confidence": "high" } ],
  "tenants":    [ { "name": "", "phone": "", "email": "", "rent_eur": null, "charges_eur": null, "deposit_eur": null,
                    "lease_start": null, "lease_end": null, "notice_date": null, "notes": "", "source": "", "confidence": "high" } ],
  "events":     [ { "kind": "works", "date": null, "title": "", "description": "", "source": "", "confidence": "high" } ],
  "documents":  [ { "match": { "document_id": null, "file_name": "" }, "display_name": "", "category": "",
                    "folder": "", "doc_date": null, "supplier": "", "amount_eur": null, "tags": [],
                    "sensitive": null, "notes": "", "source": "", "confidence": "high" } ],
  "photos":     [ { "match": { "photo_id": null, "file_name": "" }, "room": "", "caption": "", "taken_at": null } ],
  "loan_applications": [ { "bank_name": "", "status": "", "amount_eur": null, "rate_percent": null,
                    "duration_months": null, "monthly_payment_eur": null, "insurance_monthly_eur": null,
                    "applied_on": null, "decided_on": null, "notes": "", "source": "", "confidence": "high" } ],
  "contacts":   [ { "kind": "person", "display_name": "", "first_name": "", "last_name": "", "organization_name": "",
                    "email": "", "phone": "", "address": "", "aliases": [],
                    "roles": [ { "role": "notary", "start_date": null, "end_date": null } ],
                    "appears_in": [ { "file_name": "", "document_id": null, "role": "", "page": null, "note": "" } ],
                    "notes": "", "source": "", "confidence": "high" } ]
}
```
Rules: dates `YYYY-MM-DD` (be lenient on input, also accept `DD/MM/YYYY`); amounts in decimal euros and
`rate_percent` as a decimal (3.45), converted with `Decimal` to integer cents and basis points (no float errors);
unknown keys are warnings; `null` or empty never overwrites existing data; enums use the database values and unknown
enum values are flagged, not silently mapped. `folder` is a path such as `Copropriété/PV d'AG`; an unknown path shows
as "create folder" in the preview. `sensitive` can only turn a flag ON, never off.

## Tasks
1. `app/schemas/import_v1.py`: Pydantic v2 models. Generate the template, field help and JSON Schema from them.
2. Parsing (`services/json_import.py`): pasted text or `.json` upload (max 5 MB, configurable); strip UTF-8 BOM and
   Markdown code fences; precise error paths (`tenants[1].lease_start: invalid date`); valid items can be imported
   while invalid ones are listed and skipped.
3. Endpoints:
   - `GET /import/template?scope=<section|bundle>&property_id=<id>&prefill=<0|1>` (prefill = current values).
   - `GET /import/ai-prompt?scope=...&property_id=...`: copyable plain text with the instructions below, the compact
     template, per-field rules (from Pydantic descriptions), the document manifest (id, display name, original name,
     current folder, category), the list of existing folder paths, loan application banks/sections, and contact names
     so the AI reuses exact values.
   - `GET /properties/{id}/manifest.json` and `GET /properties/{id}/export.json` (same format, round-trip).
   Documents with `is_sensitive = true` are NEVER listed in the manifest or prompt, and an imported item matching a
   sensitive document is flagged in the preview. Add an "include sensitive documents" checkbox, off by default, with a
   French warning.
   Instructions embedded in the AI prompt (English):
   - Output ONE valid JSON object and nothing else (no Markdown, no commentary). Same keys as the template, no extra
     keys, null when unknown, never guess.
   - Dates `YYYY-MM-DD`; amounts as decimal euros without symbols; rate as a percentage number.
   - Fill `source` with "<file name>, page <n>: short quote" and `confidence` high|medium|low.
   - Do NOT extract national ID numbers, IBAN or account numbers, social security numbers, passwords or card numbers.
   - One entry per distinct person/organization, name variants in `aliases`, every file where they appear in `appears_in`.
   - Loan applications: take amount, rate, duration, monthly payment and insurance only from offer/agreement documents.
   - Keep text values in the language of the source (French). For `folder`, use only the listed paths when one fits.
4. Matching (idempotent: importing the same JSON twice changes nothing):
   - property: current one in scoped imports; in a bundle, by normalized name else propose creation.
   - key_infos by normalized label; tenants by (normalized name, lease_start) or linked contact;
     events by (kind, date, normalized title); loan_applications by normalized bank_name (plus applied_on if several).
   - documents/photos by id, then `sha256`, then exact original name, then display name; several matches = ambiguous,
     flagged, never guessed. Tags are created if missing, added, never removed.
   - contacts via step 9 `find_candidates`; ambiguity is resolved in the preview (create / merge into candidate / skip).
     `roles` create `ContactProperty`; `appears_in` creates `DocumentContact` with source `ai_import`.
5. Conflict policy per import: `fill_empty_only` (default), `overwrite`, `skip_existing`. `confidence: low` items are
   unchecked by default.
6. Preview UI (HTMX, `<dialog>`, Pico.css): table of items with action (create / update / unchanged / skip / conflict /
   invalid), per-field diff, `source`, confidence badge, checkbox per item. Nothing is written until "Appliquer", which
   runs in ONE transaction.
7. "Import JSON" buttons, pre-scoped, next to every manual entry place: property form, key info block, tenants,
   events, documents table (bulk metadata, folders, tags), photos, loan application form and block, contacts list, plus
   a global "Import bundle" page. 3-step dialog: copy prompt / download template, paste or upload, preview and apply.
   French warning: "Les documents envoyés à une IA externe quittent votre serveur: évitez pièces d'identité et relevés bancaires."
8. History and undo: `ImportBatch(id, user_id, property_id, scope, created_at, status, raw_json, summary, changes)`
   where `changes` records created records and snapshots of previous values (covering folders, tags, applications and
   contacts too). Page `/imports` with "Annuler"; undo warns if records were edited afterwards.
9. Permissions: only property owners can import into it.
10. Tests: fenced JSON and BOM, French date normalization, euro -> cents and percent -> basis points without float
    error, empty never overwrites, `sensitive` only turns on, the three conflict policies, idempotency, round trip
    (`export.json` re-imported = all unchanged), ambiguous document and contact matches, unknown folder path,
    sensitive documents absent from the manifest, partial import with invalid items, undo, viewer forbidden,
    per-item checkbox exclusion.

Acceptance criteria:
- A hand-written bundle (property, key infos, tenant, events, document metadata with folders, a loan application with
  its terms, contacts with `appears_in`) goes through preview and apply, and the pages from steps 5, 6 and 9 show it.
- Re-importing the same JSON creates nothing; undo restores the previous state.
- The generated AI prompt lists real documents, folder paths and bank names, and contains none of the sensitive files.
- No new dependency; a 5 MB JSON is parsed and previewed without a noticeable RAM spike (report it).