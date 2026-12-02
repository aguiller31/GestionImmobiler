---
agent: agent
description: "Step 8: Raspberry Pi deployment, backup/restore, health, text index, lightness checks"
---
Follow `.github/copilot-instructions.md`. This is step 8: deployment and lightness verification on the
Raspberry Pi. Steps 1-7 are in place and the real data has been imported on the dev machine.

Tasks:
1. `deploy/gestion-locative.service`: systemd unit (dedicated user or `pi`, `WorkingDirectory`, `EnvironmentFile`,
   `Restart=on-failure`, `MemoryMax=300M`, `Nice=10`, `IOSchedulingClass=idle`, single uvicorn worker on `0.0.0.0:8080`).
2. `deploy/README-pi.md`: step-by-step install (`python3 -m venv`, `pip install -r requirements.txt`, `.env`, enable
   the service, access by local IP), update procedure (`git pull`, restart). Bash commands allowed in this file only.
3. `scripts/backup.py`: consistent database copy with the SQLite backup API (never a raw copy of a WAL `.db`), then an
   incremental copy of `data/files` and `data/thumbs` to a configurable target (e.g. a Nextcloud folder). Works on
   Windows and Linux without external dependency. Timestamped snapshots with a retention count.
4. `scripts/restore.py`: restore a snapshot into an EMPTY data directory (refuse otherwise), verify the DB with
   `PRAGMA integrity_check` and check that every referenced hash exists on disk. Document the dev -> Pi data transfer:
   stop the service, copy the snapshot to the Pi, restore, start. Everything is hash-based, so no path rewriting.
5. `/health` (version, DB size, document count, index status) and a simple French status page.
6. Optional text index (disable with `FTS_ENABLED=0`): at startup check that SQLite FTS5 is available and disable the
   feature gracefully if not. Table `document_text(document_id, indexed_at, status: ok|no_text|skipped|error)`
   plus an FTS5 virtual table. One low-priority thread, one file at a time, `pypdf`, page limit (`FTS_MAX_PAGES`,
   default 30), text size cap per document, resumes after restart. Documents with `is_sensitive = true` are NEVER
   indexed unless `FTS_INDEX_SENSITIVE=1`; toggling a document to sensitive removes its text from the index
   immediately. Add a search box (documents page and global) querying the index with snippets, restricted to the
   properties visible to the current user.
7. Verify and document, on Windows and on the Pi if I run it there: idle RAM, RAM during an upload and during
   indexing, response time of the dashboard, property page, documents page (tree) and application page, query counts
   (no N+1, SQL logging in dev), backup then restore on a clean directory.

Acceptance criteria: same commands as dev on the Pi (apart from venv activation), no native dependency to compile,
a restore of the real dataset passes the checks, RAM at idle stays under the target in CLAUDE/instructions.