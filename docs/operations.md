# Operations

Day-to-day running of a production instance: health, monitoring, backups and restore, library
maintenance, logs, resource limits and command-line tools.

## Health and status

| Endpoint | Audience | Content |
| --- | --- | --- |
| `GET /health` | Monitors, Docker health check | JSON: `status` (`ok` or `problem`), database state, version, and the monitoring checks. Works without signing in and before the database file exists. |
| `GET /status` | People | French « État du service » page: version, database, disk, backups, mail and calendar synchronisation, whether the app is installable (HTTPS, service worker). |

## Monitoring and alerts

`services/monitoring.py` runs every hour:

| Check | Fails when |
| --- | --- |
| `disk` | Free space on the data volume under 1 GB or 5 % |
| `backup` | The last backup failed, or none succeeded for two days (not applicable without `APP_BACKUP_DIR`) |
| `mail` | A Gmail account's last synchronisation failed (not applicable without accounts) |
| `calendar` | A Nextcloud synchronisation failed (not applicable without accounts) |

When a check changes state (failing, or fixed), every user receives a push notification and an
e-mail to their own address. Nothing is repeated while the state stays the same; the last states
are kept in `APP_DATA_DIR/monitoring.json`.

## Backups

### What a backup holds

A timestamped folder under `APP_BACKUP_DIR` with:

- `app.db` — a consistent copy made with the SQLite online backup API (safe while the app runs and
  in WAL mode), or `app.db.enc` when `APP_BACKUP_PASSPHRASE` is set (AES-256-GCM, key derived
  with scrypt);
- `library/`, `trash/` and, when present, `thumbs/` and the legacy `files/`.

The Web Push key (`APP_DATA_DIR/vapid.pem`) is not part of a backup. After a restore on a new
machine a new key is created on first use and each device turns notifications on again in
« Mes réglages ».

Unchanged files are hard links to the previous backup, so a nightly backup costs little space;
when the file system refuses hard links they are copied. Each backup is verified (SQLite
`integrity_check`, presence and SHA-256 of every referenced file) before older backups beyond
`BACKUP_RETAIN` are deleted.

### Schedule

Every night at `BACKUP_HOUR` (local time). « Outils → Sauvegardes » lists the backups, the last
error and has « Sauvegarder maintenant ». `BACKUP_HOUR=-1` keeps manual backups only.

Keep backups off the SD card: a USB disk, or a folder synchronised by Nextcloud for an off-site
copy. Keep the passphrase somewhere else: without it an encrypted backup cannot be restored.

### Manual backup

```bash
cd /opt/gestion-locative && . .venv/bin/activate
python scripts/backup.py --target /mnt/usb/gestion-locative-backups --retain 7
```

`--data-dir` and `--library-dir` default to the configured ones.

### Restore

The application must be stopped, and the destination must be empty (the script refuses
otherwise):

```bash
sudo systemctl stop gestion-locative
sudo mv /var/lib/gestion-locative /var/lib/gestion-locative.old
APP_BACKUP_PASSPHRASE='<phrase>' python scripts/restore.py /mnt/usb/gestion-locative-backups/<timestamp> --data-dir /var/lib/gestion-locative
sudo chown -R pi:pi /var/lib/gestion-locative
sudo systemctl start gestion-locative
```

With an external library add `--library-dir` with the path configured in `.env`. The script
checks the database integrity and every file's fingerprint before reporting success. Check
`/health` afterwards.

### Full export

« Sauvegardes → Télécharger l’export (.zip) » streams the database and the whole library (by
property and folder, with original names) plus a short French readme. It needs no backup folder
and is readable without the application: give it to an heir or an accountant.

### Restore drill

Restore the latest backup to a temporary folder at least once a quarter and start a second
instance on it (`APP_DATA_DIR=/tmp/drill APP_PORT=8099 uvicorn app.main:app`) to make sure the
backups are usable and the passphrase is known.

## Library maintenance

- **Scan.** At start-up (`LIBRARY_SCAN_ON_STARTUP=1`) and every `LIBRARY_SCAN_INTERVAL_MIN`, the
  scan reconciles the library with the database: unchanged files are skipped (size and
  modification time), modified ones re-hashed, missing ones marked, files moved or renamed outside
  the app recognised by hash. « Outils → Bibliothèque » shows the last report and ambiguous cases.
- **Trash.** Deleted documents stay in `APP_DATA_DIR/trash` for `TRASH_RETENTION_DAYS` and can be
  restored from « Corbeille ».
- **Nextcloud.** When the library is synchronised by the Nextcloud client, never synchronise
  `APP_DATA_DIR`. When it is a Nextcloud « local external storage », run `occ files:scan` after the
  app writes, or schedule it. Anyone with access to the synchronised folder can read sensitive
  documents: the sensitive flag only protects them inside the app.

## Updating from the interface

« Outils → Mise à jour » (`/settings/updates`) updates a git installation without a terminal.
It is closed unless all of these hold:

- `APP_SELF_UPDATE=1` in `.env` (off by default);
- `ADMIN_USERNAME` is set, that user exists and is the one using the page;
- the administrator signed in with a password or a passkey (the `current_user_id` cookie alone,
  used while sign-in is off, is not enough);
- the application runs from a git checkout (`.git` present, `git` installed). The Docker image is
  updated with `docker compose up -d --build` instead.

The service user (`User=` in the unit) must own the checkout and be able to fetch from the remote
without a prompt: a public HTTPS remote, or an SSH deploy key of that user. Git runs with
`GIT_TERMINAL_PROMPT=0` and SSH in batch mode, so a missing credential fails instead of hanging.

Steps:

1. Pick a branch of `origin` and press « Récupérer les nouveautés » (`git fetch --prune origin`).
2. Read the new commits (at most 50 listed) and the warnings: new dependencies
   (`requirements.txt`), database migrations (`app/db.py`), a changed systemd unit, new settings.
3. Tick what to do: « Passer sur la branche » (checkout, creating a local branch that tracks the
   remote one) and/or « Mettre à jour » (pull, fast-forward only); a backup first (when
   `APP_BACKUP_DIR` is set); reinstalling the dependencies (always done when `requirements.txt`
   changed); restarting.
4. The job runs in the background and its log is shown on the page. Before any restart the new
   code is imported in a separate process (`python -c "import app.main"`): a broken update is
   reported and the running service keeps going.
5. Restart: the service stops gracefully and exits with code 75; `Restart=on-failure` in the
   systemd unit starts it again on the new code, and the page reloads once `/health` answers.
   Without systemd (`INVOCATION_ID` unset) the page asks to restart by hand.

Safety: nothing happens while tracked files are modified on the server; a branch whose local
commits are missing on the remote is never merged or reset; branch names must be branches of the
remote. The previous branch and commit are kept in `APP_DATA_DIR/update-state.json`, and
« Revenir à la version précédente » goes back to them (`git reset --keep`). Migrations already
applied to the database are not undone: restore the backup taken before the update if an older
release refuses the database. A changed `deploy/gestion-locative.service` must still be copied to
`/etc/systemd/system/` by hand.

### Watching for new commits

With `APP_SELF_UPDATE=1`, a background thread runs `git fetch --prune origin` every
`APP_UPDATE_CHECK_SEC` seconds (30 by default, `0` turns it off) and looks at every branch of the
remote, not only the one in service. A branch whose tip changed and that has commits the running
version lacks is reported to the administrator once: a banner on the next page they open (« Voir »,
« Ignorer »), a notification on their devices that accept them, and a count next to « Mise à
jour » in the menu. Ignored, or simply left alone, it is not reported again; only a new commit is.
The very first check only takes note of the branches. What was reported is kept in
`APP_DATA_DIR/update-watch.json`. The check pauses while an update is applied and slows down
(up to 20 times the interval) while the remote cannot be reached. A fetch only downloads what is
new, so the cost on a Raspberry Pi is a few kilobytes every 30 seconds.

## Logs

The application logs to standard output. With systemd:

```bash
journalctl -u gestion-locative -f
journalctl -u gestion-locative --since "1 hour ago"
```

With Docker: `docker compose logs -f app`. `APP_SQL_ECHO=1` logs every SQL statement (diagnosis
only; very verbose).

## Resources

| Item | Target / limit |
| --- | --- |
| Memory at idle | < 100 MB RSS (systemd `MemoryMax=300M`, Docker `mem_limit: 256m`) |
| Workers | One Uvicorn worker; background threads listed in [architecture.md](architecture.md#background-workers) |
| CPU | `Nice=10` and idle I/O class in the systemd unit; `LIBRARY_SCAN_NICE=1` for the scan |
| Text index | Sequential, at most `FTS_MAX_PAGES` pages and `FTS_MAX_CHARS` characters per PDF |

Measure on the Pi:

```bash
systemctl show gestion-locative -p MemoryCurrent
ps -o pid,rss,cmd -C uvicorn
```

## Command-line tools

All tools use the same services as the web application and read the same `.env` settings.

| Command | Purpose |
| --- | --- |
| `python scripts/backup.py [--target DIR] [--retain N]` | Consistent backup (same code as the nightly one). |
| `python scripts/restore.py SNAPSHOT --data-dir DIR [--library-dir DIR]` | Restore a backup into an empty folder. |
| `python -m scripts.reset_password "Name"` | Remove a user's password and second factor and close their sessions. With no password left, sign-in is off. |
| `python scripts/import_folder.py SOURCE [--mapping FILE] [--report FILE.csv] [--apply]` | Import an existing folder of documents. Without `--apply` it only writes the plan. See [user-guide.md](user-guide.md#importing-an-existing-folder). |
| `python scripts/migrate_to_library.py [--data-dir DIR] [--library-dir DIR] [--apply] [--purge-old]` | One-off move from the old hash-named store to the readable library. Dry run by default (a CSV plan under `reports/`); `--apply` copies and verifies and keeps the old `files` tree; `--purge-old` removes that tree, only after a verified backup. |
| `python scripts/seed_contacts.py --input FILE.toml [--user NAME]` | Create contacts from a TOML file (see `seed_contacts.example.toml`). |
| `python scripts/check_traceability.py [--check]` | Check specifications against tests and regenerate the matrix (development). |

## Incident checklist

| Symptom | Look at |
| --- | --- |
| `/health` says `problem` | The failing check in `/status`; disk space; last backup error in « Sauvegardes ». |
| Service restarts in a loop | `journalctl -u gestion-locative`: an invalid environment variable names itself at start-up. |
| Documents shown as missing | Library path changed or disk not mounted; run the scan from « Bibliothèque ». |
| Mail or calendar errors | « Mes réglages »: the error is explained in French (password, network, certificate). |
| Sign-in impossible | `python -m scripts.reset_password "Name"` on the server. |
| Slow pages | Memory (`MemoryCurrent`), the text indexer running on a large import, `APP_SQL_ECHO` left on. |
