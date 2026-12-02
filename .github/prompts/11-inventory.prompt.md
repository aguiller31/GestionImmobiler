---
agent: agent
description: "Step 11: property inventory (rooms, items, quantities, condition, photos, purchase document)"
---
Follow `.github/copilot-instructions.md`. This is step 11: the inventory. Steps 1-10 are in place
(the existing code is the source of truth; reuse the photo pipeline from step 4 and the documents from step 2).

Context: the apartment is rented furnished. I need to know what is in each property (room by room), how many,
in what condition, with photos and the purchase invoice (my archive has tickets and invoices such as
"Ticket Conforama Matelas", "Facture IDMarket Meuble Cuisine"). Step 12 will snapshot this inventory
into entry/exit inspections, and step 13 will reuse the furniture list in listings.

Tasks:
1. Migration + models:
   - `Property.is_furnished` bool nullable.
   - `InventoryRoom(id, property_id, name, name_norm, sort_order)`; unique (property_id, name_norm).
   - `InventoryItem(id, property_id, room_id, label, label_norm, category, quantity int default 1 (>= 0),
     brand_model, condition, purchase_date nullable, purchase_price_cents nullable,
     purchase_document_id nullable (ON DELETE SET NULL), notes, is_active bool default true, sort_order)`.
   - `InventoryItemPhoto(id, item_id, photo_id, sort_order)`; unique (item_id, photo_id); both FKs cascade
     on delete of the LINK only (deleting an item never deletes a Photo; deleting a Photo removes its links).
   - Enums (French labels in UI): condition = new (Neuf), good (Bon état), worn (État d'usage),
     poor (Mauvais état), broken (Hors service), missing (Absent); category = structure (murs, sols, plafond),
     openings (fenêtres, portes, volets), electrical, plumbing, heating_ventilation, furniture, appliance,
     kitchenware, textile, decoration, other. Put the enums in ONE module reused by step 12.
2. `app/data/inventory_templates.toml`: presets of rooms with typical items (Entrée, Séjour, Cuisine, Chambre,
   Salle de bain, WC, Balcon/Terrasse, Cave, Parking) used by an "Ajouter une pièce depuis un modèle" action
   (adds a room and its items with quantity 1 and condition good; the user edits). Idempotent per room name.
3. `services/inventory.py`, plain functions: get_inventory (TWO or THREE queries total: rooms, items, photo
   counts via GROUP BY), room/item CRUD, move item to another room, duplicate item, bulk set condition,
   attach/detach photo, link/unlink purchase document (only documents of the same property), totals
   (item count, total quantity, total purchase value in integer cents), CSV export.
4. UI (French, HTMX, mobile-friendly, no new JS library): property page tab "Inventaire":
   - Rooms as accordions; inside, a table with inline edit (label, quantity stepper -/+, category, condition
     select with text AND icon, never colour only, brand/model, notes). Quick-add row: type a label, Enter,
     repeat. Room rename/reorder/delete (deleting a non-empty room requires moving or deleting its items).
   - Per item: photos (thumbnails; upload with camera capture reusing the step 4 pipeline, sequential
     processing; the new Photo gets `room` = room name and caption = item label so it also appears in the
     gallery) and a purchase document picker (search over the property's documents, defaulting to category
     "Factures & travaux"), with a small chip linking to the document preview. Setting a purchase document
     does NOT parse its content.
   - Filters: by condition, category, text; summary line with totals ("indicatif").
   - Printable inventory page (`@media print`): rooms and items, optional photos checkbox.
   - CSV export (UTF-8 BOM, `;` separator).
   - The property form gets the "Meublé" checkbox; document view shows "Utilisé comme justificatif de: <item>".
5. Tests: templates idempotency, normalized uniqueness (accents/apostrophes), quantity >= 0, move/duplicate,
   photo link cascade rules, purchase document restricted to the same property, totals in integer cents,
   CSV content, query count of the inventory tab stays constant with 200 items (assert it).

Acceptance criteria:
- I can build the apartment inventory from a template in a few minutes on a phone, add photos and link the
  Conforama matelas ticket to the "Matelas" item.
- 200 items render in a constant, small number of queries (report it).
- Deleting an item or a room never deletes a Photo or a Document.