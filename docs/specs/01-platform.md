# 01 — Platform

Scope: configuration, database, deployment on the Raspberry Pi and in Docker, health and
monitoring, backups and restore, HTTP security, progressive web app shell.

## Configuration and storage

### PLAT-001 Configuration from environment variables

**Statement.** The application SHALL read its settings from environment variables with documented
defaults (`APP_DATA_DIR`, `APP_LIBRARY_DIR`, `APP_HOST`, `APP_PORT`, `APP_MAX_UPLOAD_SIZE_MB`, ...).
It SHALL create the data, library, temporary and backup directories it needs at start-up. An
invalid value SHALL stop start-up with a message naming the variable and its accepted range.

**Rationale.** One code base runs on Windows (development), the Pi and Docker without changes.

**Verified by:**
- `tests/test_app.py::test_configuration_reads_environment_and_creates_directories`
- `tests/test_pwa.py::test_config_names_the_setting_that_is_out_of_range`

### PLAT-002 SQLite tuned for a small device

**Statement.** Every database connection SHALL enable `foreign_keys=ON` and the WAL journal mode.

**Verified by:**
- `tests/test_app.py::test_sqlite_pragmas_are_enabled`

### PLAT-003 Versioned schema migrations

**Statement.** Schema changes SHALL be applied at start-up by ordered migrations tracked with
SQLite `user_version`. A migration SHALL be idempotent, SHALL only add columns or tables, and SHALL
move legacy data to its new place when a column is replaced.

**Verified by:**
- `tests/test_folders.py::test_user_version_migration_adds_folder_contact_and_inventory_columns`
- `tests/test_interactions.py::test_migration_moves_legacy_contact_columns`
- `tests/test_multi_user.py::test_migration_7_assigns_contact_owners_and_renormalizes_phones`
- `tests/test_json_import.py::test_migration_copies_points_of_previously_imported_contacts`

### PLAT-004 Release version

**Statement.** The version shown in the sidebar and on `/status` SHALL default to the release
number of the code (`app.__version__`, matching `CHANGELOG.md`). `APP_VERSION` MAY override it;
the legacy value `dev` SHALL be ignored.

**Verified by:**
- `tests/test_pi_deployment.py::test_version_defaults_to_release`

### PLAT-005 Temporary files stay on disk

**Statement.** Uploads SHALL be spooled in the application temporary directory (`APP_TMP_DIR`,
default `APP_DATA_DIR/tmp`), never in `/tmp` which may be in RAM. Stale temporary files SHALL be
removed.

**Verified by:**
- `tests/test_pwa.py::test_uploads_are_spooled_in_the_app_temp_dir_and_stale_files_removed`

## Health and monitoring

### PLAT-010 Health endpoint and status page

**Statement.** `GET /health` SHALL answer without signing in, with the database state and the
version, including when the database file does not exist yet. The French status page `/status`
SHALL show the same state for people.

**Verified by:**
- `tests/test_pi_deployment.py::test_health_and_french_status_page_report_database_state`
- `tests/test_monitoring.py::test_status_page_and_health_show_checks`

### PLAT-011 Operational checks

**Statement.** The monitoring service SHALL check free disk space, the last backup, the mail
synchronisation and the calendar synchronisation. Each check SHALL be reported as OK, failing (with
a reason) or not applicable when the feature is not configured; `/health` SHALL list them.

**Verified by:**
- `tests/test_monitoring.py::test_checks_report_disk_backup_and_mail`

### PLAT-012 Alerts on change only

**Statement.** An alert SHALL be sent when a check changes state (OK to failing or back), and SHALL
NOT be repeated while the state stays the same.

**Verified by:**
- `tests/test_monitoring.py::test_alerts_only_when_a_check_changes`

## Backups

### PLAT-020 Scheduled backups

**Statement.** A backup SHALL be taken every night at `BACKUP_HOUR` (local time; `-1` disables
it) into `APP_BACKUP_DIR`, keeping the last `BACKUP_RETAIN` archives. Each run SHALL record its
date, result and size, shown on the backups page.

**Verified by:**
- `tests/test_backups.py::test_run_backup_records_status_and_nightly_schedule`
- `tests/test_backups.py::test_backups_page_explains_how_to_enable`

### PLAT-021 Encrypted backups

**Statement.** When `APP_BACKUP_PASSPHRASE` is set, the database inside each backup SHALL be
encrypted (authenticated encryption). Restoring SHALL require the passphrase and SHALL detect a
wrong passphrase or a truncated file.

**Verified by:**
- `tests/test_backups.py::test_encryption_round_trip_detects_wrong_phrase_and_truncation`
- `tests/test_backups.py::test_encrypted_backup_is_restored_with_the_passphrase`

### PLAT-022 Consistent backup and safe restore

**Statement.** A backup SHALL be a consistent copy of the database taken while the application
runs (SQLite online backup). Restore SHALL refuse a non-empty destination.

**Verified by:**
- `tests/test_pi_deployment.py::test_backup_restore_is_consistent_and_requires_empty_destination`

### PLAT-023 Full export

**Statement.** The full export SHALL be one ZIP archive holding the database and the whole library
of documents and photos.

**Verified by:**
- `tests/test_backups.py::test_full_export_holds_database_and_library`

## Deployment

### PLAT-030 Container image keeps secrets out

**Statement.** The Docker build context SHALL exclude `data/`, `.env`, backups, private keys and
WireGuard configurations, and the container SHALL run as the non-root user `app` with its data and
backups in volumes.

**Verified by:**
- `tests/test_pi_deployment.py::test_docker_files_keep_secrets_out`

### PLAT-031 Update from the interface is opt-in and for the administrator

**Statement.** « Mise à jour » SHALL be closed unless `APP_SELF_UPDATE` is on, `ADMIN_USERNAME`
names an existing user who is the one asking, that user signed in with a password or a passkey
(the user cookie alone is not enough), and the application runs from a git checkout. Every other
user SHALL get 403 on its actions.

**Verified by:**
- `tests/test_updates.py::test_update_page_is_for_the_signed_in_admin_only`

### PLAT-032 Fetch and review before updating

**Statement.** The page SHALL list the remote's branches, fetch them without any prompt, and for
the chosen branch show the commits it would bring (at most 50), the files it changes and warnings
when it changes the dependencies, the database migrations, the systemd unit or the settings. A
branch name SHALL be accepted only when it is a branch of the remote.

**Verified by:**
- `tests/test_updates.py::test_fetch_and_compare_list_the_new_commits_and_risky_files`

### PLAT-033 Checkout and pull without losing anything

**Statement.** The administrator SHALL choose to switch to the branch (checkout, tracking the
remote branch) and/or update it (fast-forward only), with an optional backup first. The
dependencies SHALL be reinstalled when `requirements.txt` changed and the new code SHALL be
imported before any restart. Nothing SHALL be done while tracked files are modified, and a branch
with local commits missing on the remote SHALL be left as it is. The previous branch and commit
SHALL be kept so that one action goes back to them.

**Verified by:**
- `tests/test_updates.py::test_apply_fast_forwards_switches_branch_and_goes_back`
- `tests/test_updates.py::test_apply_never_overwrites_local_work`

### PLAT-034 Restart through systemd

**Statement.** After an update, under systemd, the service SHALL stop gracefully and exit with code
75 so that `Restart=on-failure` starts the new code; without systemd it SHALL ask for a manual
restart.

**Verified by:**
- `tests/test_updates.py::test_restart_stops_the_server_and_exits_for_systemd`

### PLAT-035 Watching for new commits

**Statement.** When updating from the interface is on and `APP_UPDATE_CHECK_SEC` is not 0, the
application SHALL fetch the remote every `APP_UPDATE_CHECK_SEC` seconds (30 by default) and look at
every branch. A branch whose tip changed and that brings commits the running version lacks SHALL be
reported to the administrator once: a banner on the next page (« Voir », « Ignorer »), a
notification on their devices and a count in the menu. The same commit SHALL NOT be reported
again, whether the administrator ignores it or does nothing; a new commit SHALL be. The first
check SHALL only take note of the branches; news SHALL disappear once applied or ignored, and
only the administrator SHALL see or ignore them. No check SHALL run without the feature, a git
checkout, or while an update is applied.

**Verified by:**
- `tests/test_updates.py::test_watcher_reports_each_new_commit_once_on_every_branch`
- `tests/test_updates.py::test_watcher_banner_and_ignore_for_the_admin`
- `tests/test_updates.py::test_watcher_thread_needs_the_feature_and_a_repository`

## HTTP security

### PLAT-040 Security headers

**Statement.** Every response SHALL carry `X-Content-Type-Options: nosniff`,
`X-Frame-Options: SAMEORIGIN` and `Referrer-Policy: same-origin`. No page SHALL load a script or a
style sheet from another site; FastAPI's generated `/docs` and `/redoc` pages, which would, are
turned off.

**Verified by:**
- `tests/test_security_middleware.py::test_security_headers_are_added`
- `tests/test_security_middleware.py::test_no_page_loads_scripts_or_styles_from_another_site`

### PLAT-041 Cross-site requests refused

**Statement.** A state-changing request (POST, PUT, PATCH, DELETE) whose `Sec-Fetch-Site` is
`cross-site` or `same-site`, or whose `Origin` does not match the host (including `null`), SHALL
be refused with 403. Requests without these browser headers (scripts), reads, and the token API
under `/api/` SHALL NOT be affected.

**Verified by:**
- `tests/test_security_middleware.py::test_cross_site_changes_are_refused`

### PLAT-042 Request rate limit

**Statement.** The number of requests per minute from one client SHALL be limited; above the limit
the application SHALL answer 429. The public tenant portal (`/locataire/...`) SHALL have its own,
lower limit.

**Verified by:**
- `tests/test_security_middleware.py::test_requests_per_minute_are_limited`

## Background work

### PLAT-050 Text indexer lifecycle

**Statement.** The background PDF text indexer SHALL start with the application and stop cleanly
with it, without leaving threads behind.

**Verified by:**
- `tests/test_pi_deployment.py::test_text_indexer_lifecycle_starts_and_stops_cleanly`

## Quality

### PLAT-060 Specifications and tests are linked

**Statement.** Every requirement in `docs/specs/` SHALL name at least one existing test, every test
SHALL verify at least one requirement, requirement IDs SHALL be unique, and the traceability matrix
SHALL be up to date. The check SHALL run in the test suite and in CI.

**Verified by:**
- `tests/test_traceability.py::test_specifications_and_tests_are_linked`

### PLAT-062 Numbers are shown the French way

**Statement.** Amounts SHALL be shown with a comma and two decimals, thousands separated by a
narrow space; surfaces and quantities SHALL be shown with a comma and without useless decimals
(« 28 m² », « 96,5 m² »).

**Verified by:**
- `tests/test_formatting.py::test_numbers_are_shown_the_french_way`

### PLAT-061 Documentation stays navigable

**Statement.** Every relative link of the README, the CHANGELOG and the documents under `docs/`,
`deploy/` and `promo/` SHALL lead to an existing file and, when it names an anchor, to an existing
heading of that file (GitHub anchors). Every document of `docs/` SHALL be listed in the index
`docs/README.md`, and the README SHALL link the index and the user guide.

**Verified by:**
- `tests/test_docs.py::test_documentation_links_and_anchors_resolve`
- `tests/test_docs.py::test_every_document_is_listed_in_the_index`
- `tests/test_docs.py::test_slug_follows_github`
