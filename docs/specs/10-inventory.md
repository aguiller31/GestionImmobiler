# 10 — Inventory and inspections

Scope: furnished inventory by room, its import and export, and inspections (« état des lieux »)
at entry and exit.

## Inventory

### INV-001 Rooms

**Statement.** Room names SHALL be normalized ignoring case, accents and apostrophes. Applying an
inventory template SHALL be idempotent per normalized room. A room that still holds items SHALL NOT
be deleted until they are removed or moved.

**Verified by:**
- `tests/test_inventory.py::test_room_normalization_handles_accents_and_apostrophes`
- `tests/test_inventory.py::test_template_application_is_idempotent_per_normalized_room`
- `tests/test_inventory.py::test_nonempty_room_cannot_be_deleted_until_items_are_removed_or_moved`

### INV-002 Items

**Statement.** An item SHALL have a label, a category, a condition and a non-negative quantity
(checked in the service and by a database constraint). It MAY be moved to another room or
duplicated. Its purchase document SHALL belong to the same property.

**Verified by:**
- `tests/test_inventory.py::test_quantity_is_nonnegative_in_service_and_database`
- `tests/test_inventory.py::test_move_and_duplicate_item`
- `tests/test_inventory.py::test_purchase_document_is_restricted_to_same_property`

### INV-003 Photos on items

**Statement.** An item MAY show photos, linked from the property's gallery. Deleting an item SHALL
never delete a photo; deleting a photo SHALL only remove its inventory links. The gallery SHALL open
from the item's row in a dialog listing first the photos whose caption or file name holds a word of
the item's label or model (« fourchette.jpg » for « Fourchettes »; plurals, case, accents and noise
words such as « IMG » ignored), then the photos of the item's room (room names compared
without case or accents; gallery rooms matched with the usual names, « Séjour » for the living room,
« Chambre 2 » for a bedroom), then the other rooms, all shown at once; several photos SHALL be ticked or unticked and saved
at once. The dialog SHALL also take or import a new photo for the item, sent to the item's row.

**Verified by:**
- `tests/test_inventory.py::test_item_row_shows_photos_and_links_one_from_the_gallery`
- `tests/test_inventory.py::test_photo_link_cascade_never_deletes_photo_when_item_is_deleted`
- `tests/test_inventory.py::test_deleting_photo_removes_only_its_inventory_links`
- `tests/test_inventory.py::test_gallery_dialog_puts_the_item_room_first_and_saves_the_ticked_photos`
- `tests/test_inventory.py::test_gallery_rooms_match_the_usual_inventory_room_names`
- `tests/test_inventory.py::test_gallery_suggests_photos_whose_caption_or_file_name_names_the_item`

### INV-013 Crop and drawing on an item's photo

**Statement.** A photo of an item SHALL open in an editor to zoom, crop and draw freehand (six
colours, three widths, undo, clear), from the item's row or from the gallery before the photo is
linked (saving then links it). The crop and the strokes SHALL be stored as checked JSON on the
item's link to the photo, in fractions of the photo, and drawn over the untouched file with an SVG
in the inventory and in the printed report: no new image SHALL be stored, and the same photo SHALL
stay unchanged in the gallery and for the other items. Malformed edits SHALL be refused (400).

**Verified by:**
- `tests/test_photo_edits.py::test_photo_edits_are_checked_and_kept_small`
- `tests/test_photo_edits.py::test_photo_edit_view_draws_the_crop_and_strokes_in_photo_space`
- `tests/test_photo_edits.py::test_inventory_photo_is_cropped_and_annotated_without_a_new_image`

### INV-004 Totals, CSV and performance

**Statement.** Inventory values SHALL be summed in integer cents and exported as French CSV
(semicolon, decimal comma, UTF-8 with BOM). The inventory page SHALL use a constant number of
queries (checked with 200 items).

**Verified by:**
- `tests/test_inventory.py::test_inventory_totals_use_integer_cents_and_csv_is_french_csv`
- `tests/test_inventory.py::test_inventory_page_uses_constant_queries_with_200_items`

### INV-010 Inventory import

**Statement.** An inventory MAY be imported from JSON or from the exported CSV, with French room
labels, dates and prices. « Compléter » SHALL update items of the same name and add the others,
keeping other rooms; « Remplir les vides » SHALL keep values already set; « Remplacer » MAY be
undone, restoring the items and their photo links. Invalid files SHALL be refused with a message.

**Verified by:**
- `tests/test_inventory_import.py::test_rooms_accept_french_labels_dates_and_prices`
- `tests/test_inventory_import.py::test_complete_updates_same_name_adds_the_rest_and_keeps_other_rooms`
- `tests/test_inventory_import.py::test_fill_empty_only_keeps_values_already_set`
- `tests/test_inventory_import.py::test_json_import_replace_then_undo_restores_items_and_photo_links`
- `tests/test_inventory_import.py::test_inventory_page_import_rejects_bad_files`

### INV-011 Inventory export and copy

**Statement.** The JSON export SHALL contain the inventory and re-import unchanged; the CSV
exported from one property SHALL import into another.

**Verified by:**
- `tests/test_inventory_import.py::test_json_export_contains_the_inventory_and_reimports_unchanged`
- `tests/test_inventory_import.py::test_inventory_page_imports_the_exported_csv_into_another_property`

### INV-012 Actions stay on the page

**Statement.** Every inventory action SHALL keep the user on the inventory page; with HTMX it SHALL
answer the updated block, keeping the filters, and a confirmation message. A photo action on an
item (add, link, unlink, choose in the gallery, crop or draw) SHALL answer that item's row only,
unless the filters on screen hide it. Uploaded photos SHALL be processed off the server's event loop.

**Verified by:**
- `tests/test_inventory_import.py::test_inventory_actions_answer_htmx_with_the_block_filters_and_a_message`
- `tests/test_inventory_import.py::test_every_inventory_action_stays_on_the_page`
- `tests/test_inventory_import.py::test_photo_actions_redraw_only_the_item_row`

### INV-014 A long inventory stays light

**Statement.** Each item SHALL be shown as a read-only row (label, brand and notes, quantity,
category, condition, purchase document, up to three photos, the camera and gallery buttons),
holding no field to edit and one form only. A tap on the item SHALL open a panel with its fields,
its photos (enlarge, crop, unlink, take, choose in the gallery) and the rarer actions (move,
reorder, duplicate, delete). Saving the panel SHALL redraw the item's row alone, with the totals.
On a phone each row SHALL be a card line with no horizontal scroll.

**Verified by:**
- `tests/test_inventory_import.py::test_long_inventory_rows_are_light_and_the_item_is_edited_in_a_panel`

## Inspections

### INS-001 Entry and exit

**Statement.** An entry inspection SHALL snapshot only the active inventory items. An exit inspection
SHALL copy the references of the entry one, and the comparison SHALL rank conditions in order
to flag what got worse or better.

**Verified by:**
- `tests/test_inspections.py::test_entry_snapshots_only_active_inventory_and_exit_copies_references`
- `tests/test_inspections.py::test_compare_statuses_use_ordered_condition_rank`

### INS-002 Filling an inspection

**Statement.** Lines, additions and photos SHALL be added with HTMX partial updates. Deleting a
photo link SHALL never delete the photo.

**Verified by:**
- `tests/test_inspections.py::test_fill_additions_and_photo_upload_use_htmx_partials`
- `tests/test_inspections.py::test_photo_link_deletion_never_deletes_the_photo`

### INS-003 Finalizing

**Statement.** An inspection SHALL NOT be finalized while lines are unchecked. Once finalized, it
SHALL be read-only until it is reopened with a confirmation.

**Verified by:**
- `tests/test_inspections.py::test_finalize_blocks_unchecked_and_locks_edits_until_confirmed_reopen`
- `tests/test_inspections.py::test_finalize_route_redirects_both_plain_and_htmx_submissions`

### INS-004 Applying to the inventory

**Statement.** Conditions observed at an inspection MAY be applied to the inventory after a preview;
each change SHALL be opt-in.

**Verified by:**
- `tests/test_inspections.py::test_apply_inventory_preview_and_changes_are_opt_in`

### INS-005 Costs and archive

**Statement.** Costs charged to the tenant SHALL be integer cents. The signed scan SHALL be stored as
a document of the property, with the inspection category, folder and tag; the generated PDF archive
is legacy.

**Verified by:**
- `tests/test_inspections.py::test_tenant_issue_costs_are_integer_cents_and_pdf_archive_is_legacy`
- `tests/test_inspections.py::test_signed_scan_uses_document_storage_and_attaches_category_folder_and_tag`

### INS-007 Chosen condition and printed reports

**Statement.** The condition picked for an inspection line SHALL be visibly different from the
others (a checked radio button, filled and bold). Printed inspection reports and inventories SHALL fit
an A4 page: fixed-layout tables whose text wraps, headers repeated on each page, full-size photos
(at most 115 mm high) instead of thumbnails, however many pages it takes. The printed inventory
SHALL be plain text with a title, the property, a table per room and signature blocks. A photo
shown the same way (same file, same crop and drawing) for several items SHALL be printed once,
captioned with all of them (items of another room named with their room).

**Verified by:**
- `tests/test_inspections.py::test_report_prints_wrapping_tables_and_full_size_photos`
- `tests/test_inventory.py::test_printed_inventory_is_plain_text_with_large_photos_and_signatures`
- `tests/test_photo_edits.py::test_printed_report_shows_a_shared_photo_once_with_all_its_items`
- `tests/test_inventory.py::test_print_rules_apply_on_a4_and_the_chosen_condition_stands_out`

### INS-008 A long report stays light; inventory photos are reused

**Statement.** While a report is a draft, each element SHALL be a light card: its name and
quantity, six condition buttons and « Vérifié » saved as soon as they change, its photos and a
camera button, and « Détails ». « Détails » SHALL open a panel with the quantity and comment, the
report's photos of the element (each removable, the photo staying in the gallery), a problem to
record, and the photos of the inventory: those of the inventory item the element comes from,
then those of the other items of its room, each once and shown with its inventory crop, to
enlarge and to « Utiliser » without taking a new photo. Saving the panel SHALL redraw the card
alone with the progress. The first two rooms SHALL be drawn with the page and the next ones
loaded when they come into view. Adding a photo SHALL redraw that element's, room's or meter's
photos only.

**Verified by:**
- `tests/test_inspections.py::test_long_report_is_light_loads_rooms_on_demand_and_reuses_inventory_photos`

### INS-009 Paper report to fill by hand

**Statement.** « Imprimer un état des lieux à remplir à la main » SHALL print a report with the
property, blanks for the tenant, the date and the people present (or the chosen tenant and kind),
meter and key tables, then one table per inventory room listing its active items with their
quantity, one empty box per condition (Neuf, Bon, Usage, Mauvais, HS, Absent) and an observations
column, a chosen number of free lines (0 to 6), lines for the room's notes, general observations
and signature boxes. By default each room SHALL start with floor, walls, ceiling, doors, windows,
sockets, unless the inventory already has an item of that name; this can be switched off. Two
queries SHALL read the inventory whatever its size.

The header SHALL hold what décret n° 2016-382 requires: the landlord's name and address (from the
profile), a line for a representative, and for an exit report (or a kind left to tick) the
tenant's new address and the date of the entry report; the right to have the report completed
within 10 days SHALL be stated only for an entry report. Printed tables SHALL keep their headings
at the top (no sticky headings in the PDF).

**Verified by:**
- `tests/test_inspections.py::test_blank_paper_form_lists_inventory_rooms_items_quantities_and_condition_boxes`

### INS-018 Contradictory paper report

**Statement.** The paper report SHALL offer a second layout, « Bailleur, locataire, constat final »:
for each line, the element, its quantity, the condition the landlord states (the inventory's
condition, short name; empty for the standard surfaces, written by hand), an empty « Locataire »
column filled only when the tenant disagrees, an empty « Constat final » column for the condition
agreed in case of disagreement, and the observations, prefilled with the inventory item's notes.
Room notes, free lines and general observations SHALL be kept. The legend SHALL say that an empty
tenant column means agreement, and that if the parties do not agree the report is drawn up by a
commissaire de justice at shared cost (loi n° 89-462, art. 3-2).

**Verified by:**
- `tests/test_inspections.py::test_contradictory_paper_form_states_the_landlords_conditions`

### INS-010 Signing on screen and the signed copy

**Statement.** Once finalized, a report SHALL be signable on the landlord's device: the landlord
(drawn signature or the one saved in « Mon compte ») and each tenant draw their signature, named.
Each signature SHALL keep the date and the SHA-256 of the report's content; a report changed since
SHALL show it, and reopening a report SHALL delete its signatures and signing links. A draft SHALL
not be signable. When the landlord and a tenant have signed, the report SHALL be printed as a PDF
(header, meters, rooms and elements, the tenant's remarks, signatures, content fingerprint, the
right to complete it), filed in « Locataires et baux » and attached to the report, downloadable,
and sendable to the tenant by e-mail from the landlord's mailbox.

**Verified by:**
- `tests/test_inspection_signing.py::test_on_site_signatures_lock_the_content_file_the_pdf_and_reopening_clears_them`

### INS-011 Signing from home and the tenant's remarks

**Statement.** The landlord SHALL be able to create a personal signing link for a tenant, valid
14 days, shown once and optionally sent by e-mail; only its SHA-256 SHALL be stored. Without an
account, the link SHALL show the report with its photos (only the report's own photos), then a
signature to draw with « J'ai lu l'état des lieux et je l'approuve » required; it SHALL sign once,
recording the method and the IP address, and notify the landlord. After signing, the link and
the tenant's portal SHALL offer the signed PDF and, for an entry report, a request to complete
it within 10 days of the signature, or until the end of the first month of the heating period
for the heating (article 3-2 of the loi du 6 juillet 1989); each request SHALL be added to the
report and its PDF and create a task. An expired link SHALL no longer open.

**Verified by:**
- `tests/test_inspection_signing.py::test_remote_link_shows_the_report_signs_once_and_tenant_remarks_follow_the_legal_delays`

### INS-006 Performance

**Statement.** Inspection pages SHALL use a constant number of queries (checked with 100 items).

**Verified by:**
- `tests/test_inspections.py::test_inspection_pages_keep_query_counts_constant_with_100_items`
