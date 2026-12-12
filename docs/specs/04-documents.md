# 04 — Documents, library and photos

Scope: document upload and storage, folders and tags, the library on disk (Nextcloud friendly),
trash, photos, PDF text index, filing suggestions.

## Documents

### DOC-001 Streamed, hashed upload

**Statement.** An upload SHALL be streamed to disk in chunks while its SHA-256 is computed, without
loading the file in memory. The name typed or sent by the user SHALL never be used as a disk path
without going through the library sanitizer.

**Rationale.** Raspberry Pi memory budget; path traversal.

**Verified by:**
- `tests/test_documents.py::test_streamed_upload_hashes_and_never_uses_user_filename_as_path`

### DOC-002 Size limit

**Statement.** A file larger than `APP_MAX_UPLOAD_SIZE_MB` SHALL be refused and its partial copy
SHALL be removed.

**Verified by:**
- `tests/test_documents.py::test_upload_enforces_size_limit_and_cleans_partial_files`

### DOC-003 Duplicates

**Statement.** Uploading a file already present in the same property (same SHA-256) SHALL NOT
create a second document and SHALL tell the user. The same file MAY be attached to another
property.

**Verified by:**
- `tests/test_documents.py::test_duplicate_is_suppressed_per_property_but_shared_between_properties`

### DOC-004 Metadata, renaming and tags

**Statement.** A document SHALL have a display name, a category, an optional date, amount,
supplier, sensitivity flag and tags. Renaming SHALL change the display name (and the file name in
the library) without changing its content.

**Verified by:**
- `tests/test_documents.py::test_rename_metadata_and_tags`

### DOC-005 Filters and invoice totals

**Statement.** The documents page SHALL filter by text, category, folder, tag and year, and SHALL
show the total amount of the listed invoices in integer cents. The text SHALL match when every word,
in any order and whatever the case and accents, is in the document's name, file name, supplier,
notes, category or one of its tags (and, on the page of all documents, the property's name). The
page of all documents SHALL also filter by tag, and the global search SHALL list the documents
found this way next to those found in their text.

**Verified by:**
- `tests/test_documents.py::test_document_filters_and_invoice_totals`
- `tests/test_documents.py::test_search_finds_every_word_in_name_tags_supplier_notes_category_ignoring_case_and_accents`

### DOC-006 Selection and bulk actions

**Statement.** The documents page SHALL offer « tout sélectionner » for the documents matching the
current filters, including those not shown on the current page, and a pseudo-folder
« Non classés » for documents without folder.

**Verified by:**
- `tests/test_document_selection.py::test_matching_ids_follow_the_filters`
- `tests/test_document_selection.py::test_unclassified_folder_lists_documents_without_folder`
- `tests/test_document_selection.py::test_documents_page_offers_select_all`

### DOC-007 ZIP download

**Statement.** Selected documents SHALL be downloadable as one ZIP built as a stream, with stored
(uncompressed) entries and unique names.

**Verified by:**
- `tests/test_documents.py::test_zip_contains_selected_files_without_compression`

### DOC-008 Preview and thumbnails

**Statement.** PDF documents SHALL be served with HTTP range support for in-browser preview.
Image thumbnails SHALL be generated once at 320 pixels and cached. A file whose content does not
match its type (a « PDF » that is not one) SHALL be refused. A document's name in the lists SHALL
open its preview page (with « Télécharger »); a file that cannot be shown in the browser SHALL get
the same page with a message instead of an error.

**Verified by:**
- `tests/test_documents.py::test_image_thumbnail_is_cached_at_320_pixels_and_wrong_pdf_is_rejected`
- `tests/test_documents.py::test_document_routes_upload_preview_range_rename_and_zip`

### DOC-009 Deletion goes to the trash

**Statement.** Deleting a document SHALL move it to the trash; documents of other properties
SHALL NOT be affected.

**Verified by:**
- `tests/test_documents.py::test_deletion_moves_each_document_to_trash`

## Folders

### DOC-010 Filters and sorting by column

**Statement.** The document tables (a property's documents, its invoices, all documents) SHALL
carry a filter under each column title: name (every word, case and accents ignored), file type
(PDF, images, others), category, a date range, tag, property (all documents), supplier and an
amount range (invoices). A malformed date, amount or type SHALL be refused (400). A click on a
sortable title SHALL sort by that column, a second click reversing the order. The pagination and
the sort links SHALL keep every filter, and a filter that matches nothing SHALL keep the filter
row with a way to clear it.

**Verified by:**
- `tests/test_documents.py::test_document_tables_filter_and_sort_by_column`

### DOC-020 Folder tree

**Statement.** Each property SHALL have a tree of folders with normalized names and document
counts, loaded in a constant number of queries (two). A folder SHALL NOT become its own ancestor
and the depth SHALL be bounded.

**Verified by:**
- `tests/test_folders.py::test_folder_normalization_tree_counts_and_two_queries`
- `tests/test_folders.py::test_cycle_and_depth_are_rejected`

### DOC-021 Folder defaults

**Statement.** A folder MAY carry a default category, tags and sensitivity. Moving a document into
a folder SHALL apply the nearest defaults and SHALL never clear the sensitive flag.

**Verified by:**
- `tests/test_folders.py::test_move_applies_nearest_defaults_and_never_clears_sensitive`

### DOC-022 Templates

**Statement.** A new property SHALL receive the folder template of its kind. Applying a template
again SHALL NOT create duplicates. Tag filters SHALL combine with AND.

**Verified by:**
- `tests/test_folders.py::test_apartment_template_is_applied_and_idempotent`
- `tests/test_folders.py::test_new_property_gets_template_and_tag_filters_use_and_logic`

### DOC-023 Moving and deleting folders

**Statement.** Documents SHALL be moved in bulk, the documents page SHALL use a constant number of
queries whatever the number of documents, moving SHALL keep one stored file per content hash, and
deleting a folder SHALL move its contents to the parent without deleting documents.

**Verified by:**
- `tests/test_folders.py::test_bulk_move_and_documents_page_query_count_is_constant`
- `tests/test_folders.py::test_upload_and_move_keep_one_hash_stored_file`
- `tests/test_folders.py::test_delete_moves_contents_without_deleting_documents`

## Library on disk

### LIB-001 Safe file names

**Statement.** Every name used on disk SHALL go through one sanitizer that replaces characters
invalid on Windows or Linux, avoids reserved names (`CON`, `NUL`, ...), normalizes Unicode (NFC),
limits each path segment, and makes collisions unique ignoring case and accents. A path resolving
outside the library SHALL be refused.

**Verified by:**
- `tests/test_library.py::test_sanitize_name_replaces_invalid_characters_and_reserved_names`
- `tests/test_library.py::test_sanitize_name_normalizes_unicode_and_enforces_segment_limit`
- `tests/test_library.py::test_unique_path_uses_case_and_accent_insensitive_collisions`
- `tests/test_library.py::test_resolve_rejects_paths_outside_library`

### LIB-002 File and database stay consistent

**Statement.** When the database commit of an upload fails, the file written to the library SHALL
be removed. Renaming a folder SHALL move its descendants on disk and keep every document link.
Moving a photo to another room SHALL move its original file.

**Verified by:**
- `tests/test_library.py::test_upload_rolls_back_file_when_database_commit_fails`
- `tests/test_library.py::test_folder_rename_moves_descendants_and_keeps_document_links`
- `tests/test_library.py::test_photo_room_move_changes_original_path`

### LIB-003 Library scan

**Statement.** The library scan SHALL reconcile the disk with the database: unchanged files (same
size and modification time) SHALL NOT be read; modified files SHALL be re-hashed; missing files
SHALL be marked missing; files renamed or moved outside the app SHALL be recognised by their hash
and keep their links; ambiguous hash matches SHALL be reported, not guessed; temporary files
SHALL be ignored. A file that cannot be read or imported (a damaged or zero-sized picture, a file
refused by the system) SHALL NOT stop the scan: it SHALL be listed with its path and reason, the
other files being imported; a document whose thumbnail fails SHALL be kept without one.

**Verified by:**
- `tests/test_library.py::test_scan_skips_unchanged_files_without_reading_them`
- `tests/test_library.py::test_scan_detects_modified_files_and_marks_missing_files`
- `tests/test_library.py::test_scan_reconciles_renames_and_preserves_links`
- `tests/test_library.py::test_scan_reports_ambiguous_hash_matches_and_ignores_temporary_paths`
- `tests/test_library.py::test_one_bad_file_does_not_stop_the_scan`

### LIB-004 Trash

**Statement.** A document in the trash SHALL be hidden everywhere and MAY be restored to its
place. Items older than `TRASH_RETENTION_DAYS` SHALL be purged; newer ones SHALL be kept.

**Verified by:**
- `tests/test_library.py::test_trash_hides_document_and_restore_brings_it_back`
- `tests/test_library.py::test_purge_trash_only_removes_old_items`

### LIB-005 Migration to the library

**Statement.** `scripts/migrate_to_library.py` SHALL move the hash-named store to the readable
library tree. A dry run SHALL change nothing, and applying twice SHALL be idempotent.

**Verified by:**
- `tests/test_library.py::test_migration_dry_run_then_apply_is_idempotent`

## Photos

### PHO-001 Photo upload

**Statement.** A photo upload SHALL read the EXIF orientation, keep the original file untouched,
and produce bounded derivatives (thumbnail, display size). Non-image files SHALL be refused.

**Verified by:**
- `tests/test_photos.py::test_photo_upload_reads_exif_orients_and_preserves_original`
- `tests/test_photos.py::test_photo_derivatives_are_bounded_and_non_images_are_rejected`

### PHO-002 Photo details and cover

**Statement.** A photo SHALL have a room and a caption, and one photo MAY be the property's cover,
shown on the dashboard card.

**Verified by:**
- `tests/test_photos.py::test_photo_room_caption_and_cover_updates`
- `tests/test_photos.py::test_photo_routes_upload_view_and_dashboard_cover`

### PHO-003 Shared storage

**Statement.** The same image uploaded to two properties SHALL have independent originals and
shared derivatives. A document and a photo with the same content SHALL share the original storage.

**Verified by:**
- `tests/test_photos.py::test_shared_photo_hashes_have_independent_originals_and_shared_derivatives`
- `tests/test_photos.py::test_document_and_photo_share_original_storage`

### PHO-004 Moving and deleting photos

**Statement.** A photo MAY be moved to another property of the user, and deleted.

**Verified by:**
- `tests/test_multi_user.py::test_photo_move_to_other_property_and_delete`

## Text index

### DOC-030 Full-text index

**Statement.** The text of PDF documents SHALL be indexed in SQLite FTS5 by a background worker,
scoped by property. Sensitive documents SHALL NOT be indexed unless `FTS_INDEX_SENSITIVE=1`, and
their text SHALL be removed when they become sensitive.

**Verified by:**
- `tests/test_pi_deployment.py::test_text_index_is_property_scoped_and_sensitive_content_is_removed`
- `tests/test_folders.py::test_sensitive_toggle_route_marks_and_clears_the_flag`

### DOC-031 Indexer limits

**Statement.** The indexer SHALL read at most `FTS_MAX_PAGES` pages and `FTS_MAX_CHARS` characters
per document, and SHALL mark a scanned PDF without text instead of retrying it.

**Verified by:**
- `tests/test_pi_deployment.py::test_pdf_indexer_obeys_page_and_text_caps`
- `tests/test_pi_deployment.py::test_pdf_indexer_marks_scanned_image_pdf_without_text`

## Filing suggestions

### DOC-040 Suggestions from name and content

**Statement.** For a document, the application SHALL suggest a category, a date, an amount, a
supplier and a clearer name, read from the file name and the first pages of text. A suggestion
SHALL only be made when the value is found; a readable name SHALL be kept; a bare number SHALL NOT
be taken as an amount.

**Verified by:**
- `tests/test_doc_suggest.py::test_bill_read_from_its_text_and_scan_name`
- `tests/test_doc_suggest.py::test_name_alone_and_long_dates`

### DOC-041 Known suppliers

**Statement.** A supplier already typed on another document of the user's properties SHALL be
recognised in the text and SHALL bring its category.

**Verified by:**
- `tests/test_doc_suggest.py::test_supplier_already_typed_brings_its_category`

### DOC-042 Suggestions are only applied on request

**Statement.** After an upload, suggestions SHALL be listed (« Classement suggéré ») without
changing the documents; each MAY be applied alone or all together. In the edit form, « Appliquer »
SHALL only fill the field. Once applied, nothing SHALL be left to suggest.

**Verified by:**
- `tests/test_doc_suggest.py::test_upload_offers_suggestions_and_applies_them`

### DOC-043 Sensitive documents are not read

**Statement.** The text of a sensitive document SHALL NOT be read for suggestions.

**Verified by:**
- `tests/test_doc_suggest.py::test_sensitive_document_text_is_not_read`

### DOC-044 Document lists keep their search

**Statement.** After an action on a document or a folder from a documents list (moving, marking
sensitive, a bulk action, a folder created, renamed, reordered or deleted, a change saved or a
suggestion applied without HTMX), the application SHALL go back to the same list with the same
search and filters, as the page gives it; only the property's documents or invoices list, or the
documents of all properties, SHALL be followed, any other address falling back to the property's
documents. « Retour aux documents » on a preview SHALL go back to the list as it was searched.

**Verified by:**
- `tests/test_folders.py::test_actions_on_a_document_go_back_to_the_list_with_its_search`

### DOC-045 Documents just imported

**Statement.** After an upload, the list SHALL show the documents just added, alone, with a notice
counting them and a link to all the documents; the page address SHALL name them, so an edit, an
applied suggestion or a refresh keeps every one of them listed, with their suggestions still
offered. An invalid list of documents in the address SHALL be ignored.

**Verified by:**
- `tests/test_doc_suggest.py::test_documents_just_imported_are_listed_alone_and_stay_after_an_edit`

### DOC-046 Import date by default

**Statement.** A document added without a date (upload, library scan, any other import) SHALL be
dated by its import day, marked as a default date and shown greyed with « Date d’import » in the
lists; saving a document with no date SHALL put its import date back. A date typed in, applied
from a suggestion or imported SHALL replace it and clear the mark; a JSON import that only fills
empty values SHALL treat a default date as empty, and the finances SHALL keep offering such a
bill in every year, as an undated one, until it is added. Migration 46 SHALL date the documents
stored without a date the same way.

**Verified by:**
- `tests/test_doc_suggest.py::test_document_without_date_takes_its_import_date`
- `tests/test_json_import.py::test_import_date_put_by_default_counts_as_no_date`
