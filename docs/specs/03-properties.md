# 03 — Properties

Scope: properties and their kinds, key information, access items, landlord entities, user profile
and signature, property merge.

## Properties and kinds

### PROP-001 Property kinds drive the features

**Statement.** A property SHALL be an apartment (or house), a parking space, a cellar or another kind; a parking
MAY be enclosed (box). The kind SHALL decide which features apply: an open parking space SHALL
have no inventory and SHALL list its access items (badges, remotes, keys) instead; a box and a
flat SHALL keep the inventory and every tab. A property SHALL have one tab bar: the parts of its
overview (to do, exchanges, loans and listings, history) and its other pages, the least used under
« Autres ». The add forms of the key information SHALL be folded once there is something to show.

**Verified by:**
- `tests/test_property_kinds.py::test_features_follow_the_kind`
- `tests/test_property_kinds.py::test_parking_page_has_no_inventory_and_lists_badges`
- `tests/test_property_kinds.py::test_box_and_flat_keep_inventory_and_tabs`

### PROP-002 Access items and diagnostics are editable and linked

**Statement.** Access items (keys, badges, remotes) and diagnostics SHALL be editable after
creation, and a diagnostic MAY be linked to the document holding the report.

**Verified by:**
- `tests/test_property_kinds.py::test_access_item_and_diagnostic_can_be_edited_and_linked`

### PROP-003 Key information

**Statement.** A property SHALL hold ordered key information items (codes, meters, contacts on
site) that can be added, edited, deleted and reordered.

**Verified by:**
- `tests/test_app.py::test_key_info_crud_and_reordering`

## Landlord identity

### PROP-010 Landlord entities

**Statement.** A user MAY create landlord entities (SCI at income tax or corporate tax, indivision,
...) with a name, a kind and a 9-digit SIREN. Invalid input (empty name, unknown kind, wrong SIREN)
SHALL be refused. A property MAY belong to an entity; the entity SHALL then be the landlord named
on generated documents, and the finances MAY be filtered by entity.

**Verified by:**
- `tests/test_entities.py::test_parse_form_validates`
- `tests/test_entities.py::test_entity_is_landlord_on_documents`
- `tests/test_entities.py::test_pages_select_and_finance_filter`

### PROP-011 User profile

**Statement.** Each user SHALL have a profile (first and last name, postal address, phone, e-mail)
used as landlord identity on receipts, letters and leases. The tenant's address SHALL come from
their contact card when known, else from the property address.

**Verified by:**
- `tests/test_identity.py::test_display_name_and_lines`
- `tests/test_identity.py::test_tenant_address_fallbacks`
- `tests/test_identity.py::test_profile_form_and_receipt`

### PROP-012 Handwritten signature

**Statement.** A user MAY upload an image of their signature. It SHALL be cropped, flattened on
white and stored as a bounded JPEG, invalid files SHALL be refused, and it SHALL appear on the
profile and on generated PDFs and printable pages (receipts, letters, leases…), always preceded by
« Lu et approuvé ». Next to each kind of signed document, a box « Avec ma signature » (shown only
when a signature is saved, remembered on the device per kind) SHALL let the user produce it with or
without the signature: a document asked with `?signature=0` (link, form or e-mail draft) SHALL carry
neither the image nor « Lu et approuvé », for that request only.

**Verified by:**
- `tests/test_signature.py::test_normalize_crops_flattens_and_rejects_bad_files`
- `tests/test_signature.py::test_upload_shows_on_profile_receipt_and_pdf`
- `tests/test_signature.py::test_signature_is_preceded_by_lu_et_approuve_and_can_be_left_out`
- `tests/test_signature.py::test_each_document_asks_with_or_without_signature`
- `tests/test_signature.py::test_user_flag_follows_the_saved_signature_and_the_migration_sets_it`

## Merge

### PROP-020 Merge preview

**Statement.** Merging a duplicate property into another SHALL first show a preview listing the
conflicting fields (with the value kept by default) and the duplicate documents.

**Verified by:**
- `tests/test_property_merge.py::test_preview_lists_conflicts_and_duplicates`
- `tests/test_property_merge.py::test_merge_routes`

### PROP-021 Merge moves everything

**Statement.** The merge SHALL move every linked record (documents, photos, folders, inventory,
tenants, members, ...) to the kept property, apply the chosen value of each conflict, and delete
the duplicate. Merging a property into itself SHALL be refused.

**Verified by:**
- `tests/test_property_merge.py::test_merge_moves_everything_and_resolves_conflicts`
- `tests/test_property_merge.py::test_same_property_is_refused`

### PROP-022 Merge is all or nothing

**Statement.** When the merge fails, the database SHALL be rolled back and files already moved on
disk SHALL be put back.

**Verified by:**
- `tests/test_property_merge.py::test_failed_merge_puts_files_back`
