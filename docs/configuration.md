# Configuration reference

All settings are environment variables, read once at start-up by `app/config.py`
(`load_settings`). Locally they come from `.env` (copy [`.env.example`](../.env.example)); with
systemd from `EnvironmentFile=`; with Docker from `env_file: .env` plus the paths fixed in
`compose.yaml`. An invalid value stops start-up with a message naming the variable and its range.

Booleans accept `1/true/yes/on` and `0/false/no/off` (case ignored).

Per-user settings (Gmail accounts, SMTP server, Nextcloud calendar, phone calls folder, profile,
signature, notifications) are not environment variables: each user sets them in « Mes réglages ».

## Paths and server

| Variable | Default | Range / rule | Purpose |
| --- | --- | --- | --- |
| `APP_DATA_DIR` | `./data` | Directory, created | Database, thumbnails, trash, temporary files, keys. Never synchronise it. |
| `APP_LIBRARY_DIR` | `APP_DATA_DIR/library` | Must not contain the database nor overlap `thumbs` or `trash` | Readable tree of documents and photo originals; may be a Nextcloud-synchronised folder. |
| `APP_TMP_DIR` | `APP_DATA_DIR/tmp` | Not inside the library | Upload spool. Keep it on disk, not in `/tmp` (RAM on recent Raspberry Pi OS). |
| `APP_BACKUP_DIR` | unset (no automatic backup) | Directory | Destination of backups. Put it off the SD card. |
| `APP_HOST` | `127.0.0.1` | Not empty | Listening address (`0.0.0.0` for the LAN). |
| `APP_PORT` | `8000` | 1–65535 | Listening port (8080 on the Pi by convention). |
| `APP_VERSION` | release from `app/__init__.py` | Any text; `dev` is ignored | Version shown in the sidebar and on `/status`. |
| `APP_SQL_ECHO` | `0` | Boolean | Logs every SQL statement. Diagnosis only. |
| `UVICORN_SSL_CERTFILE`, `UVICORN_SSL_KEYFILE` | unset | Paths | Read by Uvicorn itself to serve HTTPS without a reverse proxy (see [installation.md](installation.md#https)). |

## Uploads and imports

| Variable | Default | Range | Purpose |
| --- | --- | --- | --- |
| `APP_MAX_UPLOAD_SIZE_MB` | `100` | ≥ 1 | Maximum size of one uploaded file. The total of a multi-file upload is limited by the reverse proxy. |
| `APP_JSON_IMPORT_MAX_SIZE_MB` | `5` | 1–50 | Maximum size of a JSON import. |

## Text index

| Variable | Default | Range | Purpose |
| --- | --- | --- | --- |
| `FTS_ENABLED` | `1` | Boolean | Index PDF text in SQLite FTS5 for full-text search. |
| `FTS_INDEX_SENSITIVE` | `0` | Boolean | Also index documents flagged sensitive. |
| `FTS_MAX_PAGES` | `30` | ≥ 1 | Pages read per PDF. |
| `FTS_MAX_CHARS` | `100000` | ≥ 1 | Characters kept per PDF. |

## Library maintenance

| Variable | Default | Range | Purpose |
| --- | --- | --- | --- |
| `LIBRARY_SCAN_ON_STARTUP` | `1` | Boolean | Reconcile the library with the database at start-up. |
| `LIBRARY_SCAN_INTERVAL_MIN` | `0` | ≥ 0 (0 = off) | Periodic reconciliation, for libraries changed by Nextcloud. |
| `LIBRARY_SCAN_NICE` | `0` | Boolean | Run the scan at low CPU and I/O priority. Recommended on the Pi. |
| `TRASH_RETENTION_DAYS` | `30` | ≥ 1 | Days before deleted documents are purged. |

## Backups

| Variable | Default | Range | Purpose |
| --- | --- | --- | --- |
| `BACKUP_HOUR` | `3` | −1–23 (−1 = by hand only) | Local hour of the nightly backup. |
| `BACKUP_RETAIN` | `7` | 1–365 | Number of backups kept. |
| `APP_BACKUP_PASSPHRASE` | empty | Any | Encrypts the database inside each backup (AES-256-GCM, key from scrypt). Without it the backups cannot be restored. |

## E-mail and phone calls

| Variable | Default | Range | Purpose |
| --- | --- | --- | --- |
| `MAIL_SYNC_INTERVAL_MIN` | `60` | 0 or 5–1440 | Background Gmail synchronisation of accounts with « Synchronisation automatique ». |
| `MAIL_TIMEOUT_SEC` | `30` | ≥ 5 | IMAP and SMTP network timeout. |
| `MAIL_ATTACHMENT_MAX_MB` | `25` | 1–200 | Maximum size of an e-mail attachment imported as a document (read in memory). |
| `GMAIL_ACCOUNT_INDEX` | `0` | ≥ 0 | Fallback `/u/<n>/` index in Gmail links when the account address is unknown. |
| `GMAIL_APP_PASSWORD` | empty | Any | Example of a variable an account can name instead of storing its app password. |
| `CALL_IMPORT_DIR` | empty | Directory | Legacy: copied to the first user's calls folder at migration 7. |
| `CALL_IMPORT_AUTO` | `0` | Boolean | Watch the calls folders automatically. |
| `CALL_IMPORT_POLL_SEC` | `60` | ≥ 10 | Polling interval of the calls folders. |
| `CALL_IMPORT_MAX_MB` | `20` | 1–500 | Maximum size of a call log file. |
| `CALL_IMPORT_COLUMNS` | `number,date,duration,type,name` | Comma list | Column order of headerless Tasker dumps. |

## Calendar (Nextcloud CalDAV)

| Variable | Default | Range | Purpose |
| --- | --- | --- | --- |
| `CALDAV_SYNC_INTERVAL_MIN` | `15` | 0 or 5–1440 | Periodic synchronisation (changes made in the app are sent within seconds anyway). |
| `CALDAV_TIMEOUT_SEC` | `20` | 5–120 | Timeout of one CalDAV request. |

## Notifications, privacy, administration

| Variable | Default | Range | Purpose |
| --- | --- | --- | --- |
| `NOTIFY_HOUR` | `8` | −1–23 (−1 = off) | Hour of the daily push digest, and of the Monday e-mail summary (INT-013). |
| `PUSH_CONTACT` | `mailto:noreply@example.com` | `mailto:` or `https://` | Contact sent to push services (Apple requires a real one). |
| `PRIVACY_RETENTION_YEARS` | `5` | 1–30 | Years after the end of a lease before a former tenant is listed for anonymization. |
| `ADMIN_USERNAME` | empty | User name | Only this user (case and accents ignored) manages users. Empty, or no such user yet: everyone may. |
| `APP_SELF_UPDATE` | `0` | `0`/`1` | Opens « Outils → Mise à jour » to the administrator: fetch a branch, review its commits, check it out and/or fast-forward it, restart. Needs `ADMIN_USERNAME`, a signed-in session and a git checkout. See [operations.md](operations.md#updating-from-the-interface). |
| `DEMO_ENABLED` | `1` | `0`/`1` | « Découvrir la démo » on the sign-in page: a demo with fictitious data, run as a separate process that never sees your data. `0` hides it and builds or starts nothing. See [installation.md](installation.md#demo-data). |
| `DEMO_DIR` | `<data dir>/demo` | Path | Where the demo keeps its data (rebuilt each month, not backed up). |
| `DEMO_IDLE_MIN` | `20` | 0–1440 | Minutes without a visit before the demo process stops (it frees about 110 MB); `0` keeps it running once started. |
| `DEMO_MODE` | `0` | `0`/`1` | Demo mode, set by `python -m scripts.demo`: banner and guided tour (`/demo`), nothing sent to another server, no passwords, data restored from `<data dir>.pristine` at every start and by « Réinitialiser ». Never on a real installation. See [installation.md](installation.md#demo-data). |
| `APP_UPDATE_CHECK_SEC` | `30` | `0` or 10–86400 | With `APP_SELF_UPDATE=1`: how often every branch of `origin` is fetched to tell the administrator about new commits (banner once, phone notification, count in the menu). `0` turns the check off. See [operations.md](operations.md#watching-for-new-commits). |

## Profiles

### Development (Windows or Linux)

```
APP_DATA_DIR=./data
APP_HOST=127.0.0.1
APP_PORT=8000
MAIL_SYNC_INTERVAL_MIN=0
CALDAV_SYNC_INTERVAL_MIN=0
BACKUP_HOUR=-1
```

### Raspberry Pi (systemd)

```
APP_DATA_DIR=/var/lib/gestion-locative
APP_LIBRARY_DIR=/var/lib/gestion-locative/library
APP_HOST=0.0.0.0
APP_PORT=8080
LIBRARY_SCAN_NICE=1
APP_BACKUP_DIR=/mnt/usb/gestion-locative-backups
APP_BACKUP_PASSPHRASE=<a long phrase kept elsewhere>
ADMIN_USERNAME=<your first name>
```

### Docker

`APP_HOST`, `APP_PORT`, `APP_DATA_DIR`, `APP_LIBRARY_DIR` and `APP_BACKUP_DIR` are fixed by
`compose.yaml` (`/data`, `/data/library`, `/backups`); every other variable comes from `.env`.
