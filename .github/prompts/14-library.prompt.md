---
agent: agent
description: "Step 14: real file tree with original names (Nextcloud-friendly), disk scan/reconciliation, trash, migration from hash storage"
---
Follow `.github/copilot-instructions.md` (apply the updated "Document storage principle"). This is step 14.
The existing code is the source of truth: read how `services/storage.py`, documents, photos, ZIP export, thumbnails,
the step 7 importer, the step 8 backup/restore and the FTS indexer use files BEFORE changing anything, and give me
your plan first.

Goal: files must keep their ORIGINAL names on disk, inside a real folder tree, so I can use them directly from
Nextcloud (open, rename, move, add files) without going through the app. The app must stay consistent with
whatever I change on disk.

## Design (already decided)
- `APP_LIBRARY_DIR` (default `./data/library`, can point to a Nextcloud-synced folder). DB, `data/thumbs`, temp and
  `data/trash` stay in `APP_DATA_DIR`, never inside the library. Refuse to start if the library is inside
  `APP_DATA_DIR/thumbs` or contains the DB file.
- Layout: `<Property dir>/<folder path from step 5>/<file name>`; unfiled documents go to `<Property dir>/_Non classés/`;
  photo originals go to `<Property dir>/Photos/<room>/<file name>`. Derived images (thumbnails, display versions)
  stay in `data/thumbs` keyed by hash, never in the library.
- `Property.library_dir` stores the sanitized directory name (unique, stable; renaming a property offers to rename
  the directory).
- One physical file per Document. The same content in two properties = two physical copies (no symlinks, storage is
  unlimited). Everything else (tags, loan applications, contacts, inspections, listings) stays a DB link.
- The file name on disk = the ORIGINAL uploaded/imported name (sanitized minimally). `Document.display_name` stays a
  UI label (the step 7 importer may keep a cleaned display name while the disk keeps the original name). Renaming in
  the UI renames the disk file too (checkbox "Renommer aussi le fichier", ON by default).

## Tasks
1. Config + migration. Add `Document.rel_path` (unique, nullable until migrated), `file_status` (ok|missing),
   `size_bytes`, `mtime_ns`; same for `Photo` (original file). Relax the step 2 rule "unique (property, sha256)":
   uniqueness is now `rel_path`; several Documents with the same hash in one property are allowed on disk and are
   flagged "doublon" in the UI. Uploading content whose hash already exists in the property still warns
   ("déjà présent: <name>") and skips by default, with a "Ajouter quand même" option.
2. `services/library.py` (the ONLY place that builds disk paths). Plain functions:
   - `sanitize_name(name)`: NFC-normalize; replace `<>:"/\|?*` and control characters; strip trailing dots/spaces;
     avoid Windows reserved names (CON, PRN, AUX, NUL, COM1-9, LPT1-9, also with an extension); keep the extension;
     max 120 chars per segment (truncate the stem, keep the extension); the full path must stay under 240 chars
     (shorten the stem if needed). Never produce an empty name.
   - `unique_path(dir, name)`: collisions are checked case-insensitively and accent-insensitively (Nextcloud and
     Windows are case-insensitive): add ` (2)`, ` (3)`.
   - `resolve(rel_path)`: join with the library root and REJECT anything that escapes it (path traversal, absolute
     paths, `..`, drive letters), also after resolving.
   - `save_upload(stream, property, folder, original_name)`: stream in 1 MB chunks, SHA-256 on the fly, write to
     `<target>.<random>.part` in the SAME directory (Nextcloud ignores `*.part`; verify and say so), then atomic
     `os.replace`. Never leave a partial file. Create the Document/Photo row after the move; roll back the file if the
     DB commit fails.
   - `move_document(doc, folder)`, `rename_document(doc, new_name)`, `rename_folder(folder, new_name)` (renames the
     directory and updates `rel_path` of every descendant in ONE transaction; on DB failure, rename back),
     `rename_property_dir`, `move_photo_to_room`.
   - `delete_document(doc)`: moves the file to `data/trash/<YYYY-MM-DD>/<property>/<rel_path>` (never deletes
     directly); `purge_trash(older_than_days)` with a setting (default 30) and a button. Restoring from the trash
     recreates the row at its old place when possible.
   - `open_for_read(doc)`: Range-capable streaming path used by preview, download, ZIP, thumbnail generation and
     the FTS indexer. All of them must go through it. Missing files show a clear "Fichier introuvable" state, never a 500.
3. `scan(property_id=None, dry_run=False, progress=None)` reconciles disk and DB, cheap by design:
   - Walk the library; for each file compare (size, mtime_ns) with the DB; unchanged = skipped without hashing.
   - Ignore `*.part`, `~$*`, `.~lock.*`, `Thumbs.db`, `desktop.ini`, hidden files, `.nextcloud*` and files modified in
     the last 10 seconds (maybe still syncing; they are picked up next scan).
   - Changed content at a known path: recompute the hash, update size/mime/hash, mark the thumbnail stale, queue
     reindexing if the FTS index is enabled.
   - Unknown path whose hash matches a Document currently "missing" in the same property: it is a MOVE/RENAME.
     Update `rel_path`, `original_name`, and `folder_id` (create folders with `ensure_path` from the directory),
     keep ALL links (tags, applications, contacts, inventory purchase documents).
   - Unknown path, unknown hash: NEW file. Create a Document in the matching folder (or "Non classés"), category from
     the folder default, `is_sensitive` from the folder default, `uploaded_by` = NULL or "scan". Images under
     `Photos/` become Photo rows.
   - Known path whose file vanished and no hash match: `file_status = missing` (never delete the row automatically).
     Offer "Retirer l'enregistrement" per item.
   - Ambiguous cases (several candidates with the same hash) are listed for manual choice, never guessed.
   - Directories that exist on disk but not as Folder rows become Folder rows (respect max depth 4; deeper paths
     attach to the depth-4 folder and are flagged). Never delete or rename folders on disk during a scan.
   - Returns a summary (new, moved, modified, missing, ambiguous, skipped, duration). Streaming hash, one file at a
     time, constant memory.
4. Triggers: a "Scanner maintenant" button (runs in a background thread with a progress indicator polled by HTMX, one
   scan at a time via a lock); a scan at startup (can be disabled); optional periodic scan thread with
   `LIBRARY_SCAN_INTERVAL_MIN` (default 0 = off), low priority, sleeps between files if `LIBRARY_SCAN_NICE=1`.
5. `scripts/migrate_to_library.py`: migrate existing data from `data/files/<hash>` to the library.
   Default = DRY-RUN with a CSV report (`reports/`). `--apply` copies (never moves) each file to its computed
   `rel_path` using the ORIGINAL name (`Document.original_name`, fall back to display_name), verifies the SHA-256 of
   the copy, then sets `rel_path`. Resumable and idempotent. Photos too (originals). Old `data/files` is kept until
   `--purge-old` is passed explicitly AND every row verified. Documents shared between properties are copied once per
   property. Print the total size and the number of collisions renamed.
6. Update every consumer: upload, preview/download, rename, delete, ZIP exports (documents, loan applications,
   listings photo ZIP), photo pipeline (step 4), inventory/inspection photo uploads, thumbnail generation, FTS
   indexer, `scripts/import_folder.py` (copy into the library using the original names and folder paths from the
   mapping, NOT hash paths; the cleaned name stays `display_name`), `scripts/backup.py` and `scripts/restore.py`
   (back up DB + library incrementally by rel_path; restore verifies that every `rel_path` exists and its hash
   matches; `data/thumbs` is regenerable and optional in backups). Remove dead hash-path code once nothing uses it.
7. UI (French, HTMX): documents table shows `file_status` (badge "Introuvable"), "doublon" badge, "Ouvrir le dossier"
   shows the on-disk path (`rel_path`) with a copy button; rename dialog with the "Renommer aussi le fichier" box;
   folder rename/move now moves directories; settings page "Bibliothèque": library path, free disk space, last scan
   summary, scan button, trash (list, restore, purge), missing files list, ambiguous cases list.
   README: document both setups: (a) library inside a folder synced by the Nextcloud desktop/mobile client or on a
   machine that syncs with the server; (b) Nextcloud server on the same Pi reading the library as a local external
   storage (needs `occ files:scan` or a periodic rescan after app writes). Say clearly that the DB and thumbnails
   must not be synced, and that sensitive documents are now visible to anyone with access to the synced folder.
8. Tests (all in `tmp_path`): sanitizer (forbidden chars, reserved names, trailing dots, NFC vs NFD, length limits,
   case-insensitive collisions), `resolve` traversal rejection, atomic save with a simulated DB failure, rename/move
   and folder rename updating descendants, trash and restore, scan cases (unchanged skipped without hashing — assert
   no read — modified, renamed, moved between folders, new, missing, ambiguous, recently modified ignored, `.part`
   ignored), links preserved after a rename detected by the scan, duplicate flag, photo move by room, migration dry-run
   and apply idempotency, backup/restore round trip, ZIP names, source of truth stays consistent after repeated scans.

## Acceptance criteria
- Opening the library folder in Explorer/Nextcloud shows `Appartement/Achat/Notaire/Attestation Achat Notaire.pdf`
  style paths with the original names, and I can open a file from there directly.
- I rename a file and move another one in Explorer, press "Scanner": the app shows the new names/folders, the
  Documents keep their tags, loan applications and contacts.
- Deleting a document in the app puts the file in the trash; nothing is ever deleted without a way back.
- A scan of 5 000 unchanged files finishes quickly without hashing (report the duration and RAM); the idle RAM target
  still holds.
- The migration dry-run on my real data runs without errors and reports collisions; the DB and thumbnails are not
  inside the library.