---
agent: agent
description: "Step 12: entry/exit inspections (états des lieux) built from the inventory, with comparison, issues and printable report"
---
Follow `.github/copilot-instructions.md`. This is step 12: inspections. Step 11 (inventory) is in place and its
enums, photo linking and services must be reused, not duplicated.

Context: for each tenant I do an entry inspection and later an exit inspection. Both list what is in the
apartment, quantities, condition, meter readings, keys, problems found and photos. The exit inspection must be
compared with the entry one. I mostly fill it on my phone during the visit.

Tasks:
1. Migration + models:
   - `Inspection(id, property_id, tenant_id nullable, kind: entry|exit, inspection_date, status: draft|finalized,
     is_furnished bool, linked_entry_id nullable (exit -> entry), present_people text, keys_count int nullable,
     keys_notes, general_notes, finalized_at nullable, source_document_id nullable (ON DELETE SET NULL),
     created_by, created_at)`.
   - `InspectionMeter(id, inspection_id, kind: electricity|water_cold|water_hot|gas|other, label, reading text, unit)`.
   - `InspectionRoom(id, inspection_id, name, name_norm, sort_order, general_condition nullable, notes)`.
   - `InspectionItem(id, inspection_id, room_id, inventory_item_id nullable (SET NULL), reference_item_id nullable
     (the entry InspectionItem, SET NULL), label, category, quantity, condition nullable, checked bool default false,
     comment, sort_order)`.
   - `InspectionIssue(id, inspection_id, room_id nullable, item_id nullable, description, severity:
     minor|moderate|major, responsibility: tenant|owner|wear|unknown, estimated_cost_cents nullable,
     status: open|resolved|deducted|dismissed, note)`.
   - `InspectionPhoto(id, inspection_id, room_id nullable, item_id nullable, issue_id nullable, photo_id, caption)`;
     links only, deleting a link never deletes the Photo.
2. `services/inspections.py` as plain functions:
   - `create_entry(property_id, tenant_id, date)`: snapshot of active inventory rooms and items (condition and
     quantity copied from the inventory, `checked = false`).
   - `create_exit(entry_id)`: copies ALL entry rooms/items with `reference_item_id`, quantity prefilled,
     `condition = null`, `checked = false`.
   - `create_legacy(property_id, tenant_id, kind, date, document_id)`: an inspection with no detail, only linked to an
     existing PDF document (my archive already has "Etat des lieux entrant/sortant <tenant>.pdf").
   - `compare(exit_id)`: pure function returning rows per room with entry vs exit quantity and condition and a status:
     identical, degraded (worse condition rank), missing (lower quantity or condition missing), improved, added
     (no reference), unchecked. Condition rank: new < good < worn < poor < broken < missing.
   - `finalize` (requires all items checked, or an explicit "ignore unchecked" flag) locks editing; `reopen` needs
     confirmation. `apply_to_inventory(inspection_id, preview=True)`: opt-in, shows a diff and then updates inventory
     quantities/conditions and adds new items.
   - Cost arithmetic in integer cents: total of issues with responsibility = tenant and status open|deducted, compared
     with the tenant's `deposit_cents`.
3. Phone-first UI (French, HTMX, autosave per field with a short debounce, no full-page reloads, no new JS library):
   - List of inspections per property and per tenant; "Nouvel état des lieux d'entrée / de sortie" and
     "Ajouter un état des lieux existant (PDF)".
   - Fill page: progress bar (checked/total), room tabs, large tap targets; per item: condition as segmented buttons
     (text + icon), quantity stepper, comment, "Vérifié" toggle, camera button; per room: general condition, notes,
     photo button; "Ajouter un problème" pre-linked to the item/room; an item that exists in the room but not in the
     list can be added in two taps.
   - Header block: date, tenant, present people (free text; if step 9 contacts exist, allow picking contacts),
     meters (add/remove readings, optionally with a photo), keys count and notes.
   - Photos: reuse the step 4 pipeline (sequential processing, thumbnails). Each new Photo gets `room` = room name and
     is linked with InspectionPhoto. Show thumbnails inline, full view in the existing viewer.
4. Issues page/panel: list with severity, responsibility, estimated cost, status, photos. Exit summary shows
   "Retenues proposées (indicatif)" vs the deposit, with a French notice: "Montants indicatifs à valider; la vétusté
   et les règles légales applicables ne sont pas calculées par l'outil." No legal advice and no automatic wear rules.
5. Comparison page for an exit inspection: table by room (entry vs exit), filter "Seulement les différences",
   side-by-side photos (entry on the left, exit on the right) for the same item, link to each issue, printable.
6. Printable report (`@media print`, no PDF library): header (property, tenant, date, kind), meters, keys, one table per
   room, issues, optional photo appendix (display versions, checkbox), two signature blocks (Propriétaire / Locataire).
   "Joindre le scan signé": upload creates a Document (category "Bail & locataires", folder `Locataires et baux`
   via `ensure_path` if folders exist, tag "État des lieux d'entrée" or "État des lieux de sortie") and sets
   `source_document_id`.
7. Integration: the property page shows the latest entry/exit inspection and the count of open issues; the tenant
   section links to the tenant's inspections. Finalized inspections are read-only except `status` of issues.
8. Tests: snapshot from inventory, exit creation, compare statuses and condition ranking, finalize lock and reopen,
   unchecked items blocking, apply_to_inventory preview and result, deposit arithmetic in cents, legacy inspection,
   photo link cascade rules, viewer/owner permissions consistent with the rest of the app, query count of the fill
   page and comparison page constant with 100 items (assert it).

Acceptance criteria:
- I can create an entry inspection from the inventory on my phone, fill it room by room with photos, finalize it,
  print it, and attach the signed scan.
- Creating the exit inspection and opening the comparison shows degraded/missing items and the issues, with
  entry/exit photos side by side.
- The fill page stays responsive with 100 items (report the number of queries and the HTML size).
- The legacy PDFs for Thibault Leroux can be attached to inspections without any detail.