# 05 — Imports and exports

Scope: one-off import of an existing folder of documents (`scripts/import_folder.py`) and the JSON
import/export used to bring in or move data (properties, contacts, inventory, documents metadata).

## Folder import

### IMP-001 Read-only source

**Statement.** The folder import SHALL never change, move or delete files in the source folder. It
SHALL refuse a source located inside `APP_DATA_DIR`. Ignored files (system and temporary files)
SHALL be reported.

**Verified by:**
- `tests/test_import_folder.py::test_source_is_unchanged_and_ignored_files_are_reported`
- `tests/test_import_folder.py::test_apply_refuses_a_source_inside_data`

### IMP-002 Mapping rules

**Statement.** Files SHALL be assigned to a property, folder, category and loan application section
by the rules of `import_mapping.toml`: an explicit path rule SHALL win over a keyword rule; among
path rules, priority SHALL come before prefix length and ties SHALL go to the longest prefix;
application sections SHALL be read from the next folder only; a rule giving only a section SHALL
add it to the inherited application. Keywords SHALL match across apostrophes and camel case.

**Verified by:**
- `tests/test_import_folder.py::test_path_rule_priority_beats_keyword_fallback`
- `tests/test_import_folder.py::test_priority_precedes_prefix_length_and_ties_use_longest_prefix`
- `tests/test_import_folder.py::test_application_sections_are_taken_from_next_folder_only`
- `tests/test_import_folder.py::test_section_only_rule_adds_section_to_inherited_application`
- `tests/test_import_folder.py::test_keywords_match_apostrophes_and_camel_case`

### IMP-003 Sensitivity is never lost

**Statement.** A file SHALL be sensitive when any of its rules or duplicate paths says so (logical
OR). A keyword folder SHALL only fill what the path rule left empty.

**Verified by:**
- `tests/test_import_folder.py::test_sensitive_is_or_and_keyword_folder_fills_only_missing_path_rule`
- `tests/test_import_folder.py::test_sensitive_flag_is_or_when_duplicate_paths_are_merged`

### IMP-004 Duplicates

**Statement.** Exact duplicates (same hash) SHALL be imported once per property, merging their path
rules. The same content MAY also be attached to another property. Near duplicates (same name,
different content) SHALL be flagged and never merged.

**Verified by:**
- `tests/test_import_folder.py::test_exact_duplicates_merge_path_rules_per_property`
- `tests/test_import_folder.py::test_also_attaches_same_hash_to_another_property`
- `tests/test_import_folder.py::test_near_duplicates_are_flagged_but_not_merged`

### IMP-005 Display names

**Statement.** Display names SHALL be cleaned (separators, scanner prefixes, dates moved out of the
name into the document date, flags such as « signé ») and collisions SHALL get a numbered suffix.

**Verified by:**
- `tests/test_import_folder.py::test_display_name_cleanup`
- `tests/test_import_folder.py::test_display_name_collisions_get_numbered_suffix`

### IMP-006 Report and robustness

**Statement.** Files that match no rule SHALL be listed as unassigned. Long Unicode paths SHALL be
walked and hashed. Applying the import twice SHALL be idempotent and SHALL create the expected
properties, folders, documents and applications.

**Verified by:**
- `tests/test_import_folder.py::test_unmapped_files_are_listed_as_unassigned`
- `tests/test_import_folder.py::test_long_unicode_paths_are_walked_and_hashed`
- `tests/test_import_folder.py::test_apply_is_idempotent_and_creates_expected_entities`

## JSON import and export

### IMP-010 Tolerant parser

**Statement.** The JSON import SHALL accept a byte order mark, Markdown code fences around the JSON
and French dates (`DD/MM/YYYY`), and SHALL skip invalid items with a message instead of failing the
whole file. Amounts and rates SHALL be converted with `Decimal`, never with floats.

**Rationale.** The JSON is often produced by an AI assistant from a prompt the app provides.

**Verified by:**
- `tests/test_json_import.py::test_parser_accepts_bom_fences_and_french_dates_and_skips_invalid_items`
- `tests/test_json_import.py::test_money_and_rate_conversion_are_decimal_exact`

### IMP-011 Template and prompt

**Statement.** The import page SHALL provide the JSON template and schema, and an uploaded file in
fences SHALL be accepted. Sensitive documents SHALL be excluded from the document manifest and from
the prompt given to an assistant.

**Verified by:**
- `tests/test_json_import.py::test_template_schema_and_uploaded_fenced_json`
- `tests/test_json_import.py::test_sensitive_documents_are_excluded_from_manifest_and_prompt`

### IMP-012 Preview, apply and undo

**Statement.** An import SHALL be previewed before it is applied. Apply and undo SHALL each be
atomic. Money SHALL be rounded to the cent. A viewer of the property SHALL NOT preview or apply
imports.

**Verified by:**
- `tests/test_json_import.py::test_preview_apply_and_undo_are_atomic_and_round_money`
- `tests/test_json_import.py::test_import_history_shows_property_names_and_french_labels`
- `tests/test_json_import.py::test_viewer_cannot_preview_imports`

### IMP-013 Conflicts

**Statement.** For each existing value the user SHALL choose a conflict policy (keep, replace, fill
empty only). Empty imported values SHALL NOT erase data. Items MAY be excluded one by one.

**Verified by:**
- `tests/test_json_import.py::test_conflict_policies_empty_values_and_item_exclusion`

### IMP-014 Round trip

**Statement.** Exporting a property to JSON and importing the result SHALL change nothing. The
export SHALL be offered to the property's owners (« Plus → Exporter en JSON ») and refused to the
other members.

**Verified by:**
- `tests/test_json_import.py::test_export_reimport_is_idempotent`
- `tests/test_json_import.py::test_property_menu_offers_the_json_export_to_owners_only`

### IMP-015 No guessing

**Statement.** A reference that matches several documents or contacts SHALL be reported as
ambiguous and never resolved by guess.

**Verified by:**
- `tests/test_json_import.py::test_ambiguous_documents_and_contacts_are_never_guessed`

### IMP-016 Contacts and roles

**Statement.** Imported contacts SHALL be linked to the property with their role (including former
roles) and to the documents they come from; their e-mail addresses and phones SHALL be shown on the
contact page; undo SHALL remove what the import added.

**Verified by:**
- `tests/test_json_import.py::test_contact_import_links_property_role_and_document_source`
- `tests/test_json_import.py::test_imported_contact_shows_its_email_and_phone_and_undo_removes_them`
- `tests/test_json_import.py::test_former_role_is_exported_imported_and_undone`
- `tests/test_json_import.py::test_every_contact_role_can_be_exported`

### IMP-017 New properties

**Statement.** A property created by an import SHALL get its library folder and its filing folders
like a property created by hand.

**Verified by:**
- `tests/test_json_import.py::test_imported_new_property_gets_library_folder_and_filing_folders`
