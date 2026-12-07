"""Backups: consistent snapshots of the database and files, made by hand or every night.

A snapshot is a folder named after its UTC time (``20261207T030000123456Z``) that holds
``app.db`` and copies of ``files``, ``thumbs``, ``trash`` and the library. Unchanged files are
hard links to the previous snapshot, so a nightly backup costs little disk space. Each snapshot
is checked (SQLite integrity and file fingerprints) before older ones are removed.

With ``APP_BACKUP_PASSPHRASE`` set, the database (tenants, contacts, saved passwords...) is
stored encrypted as ``app.db.enc`` (AES-256-GCM, key derived with scrypt). Library files are
not encrypted: they are the same documents that Nextcloud already syncs.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import struct
import threading
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config import validate_library_path
from app.services.snapshots import reject_symlinks, verify_database

logger = logging.getLogger(__name__)

SNAPSHOT_PATTERN = re.compile(r"20\d{6}T\d{12}Z\Z")
STATUS_FILE = "backup-status.json"

# ------------------------------------------------------------------ encryption

MAGIC = b"GLBACKUP1"
CHUNK = 1024 * 1024
SCRYPT = {"n": 2**15, "r": 8, "p": 1}


def _key(passphrase: str, salt: bytes) -> bytes:
    import hashlib

    return hashlib.scrypt(
        passphrase.encode("utf-8"), salt=salt, maxmem=64 * 1024 * 1024, dklen=32, **SCRYPT
    )


def encrypt_file(source: Path, target: Path, passphrase: str) -> None:
    """Stream ``source`` into ``target`` by 1 MiB chunks, each authenticated; the last
    chunk is marked so that a truncated file is detected."""
    salt = os.urandom(16)
    prefix = os.urandom(8)
    aead = AESGCM(_key(passphrase, salt))
    with source.open("rb") as reader, target.open("wb") as writer:
        writer.write(MAGIC + salt + prefix)
        counter = 0
        chunk = reader.read(CHUNK)
        while True:
            following = reader.read(CHUNK)
            last = not following
            nonce = prefix + struct.pack(">I", counter)
            sealed = aead.encrypt(nonce, chunk, b"1" if last else b"0")
            writer.write(struct.pack(">I", len(sealed)) + sealed)
            if last:
                break
            chunk, counter = following, counter + 1


def decrypt_file(source: Path, target: Path, passphrase: str) -> None:
    with source.open("rb") as reader:
        header = reader.read(len(MAGIC) + 24)
        if not header.startswith(MAGIC) or len(header) != len(MAGIC) + 24:
            raise ValueError("Ce fichier n’est pas une sauvegarde chiffrée.")
        salt, prefix = header[len(MAGIC):len(MAGIC) + 16], header[len(MAGIC) + 16:]
        aead = AESGCM(_key(passphrase, salt))
        counter, finished = 0, False
        with target.open("wb") as writer:
            while raw := reader.read(4):
                (size,) = struct.unpack(">I", raw)
                sealed = reader.read(size)
                nonce = prefix + struct.pack(">I", counter)
                try:
                    plain = aead.decrypt(nonce, sealed, b"1")
                    finished = True
                except Exception:
                    try:
                        plain = aead.decrypt(nonce, sealed, b"0")
                    except Exception as exc:
                        raise ValueError("Phrase secrète incorrecte ou sauvegarde abîmée.") from exc
                writer.write(plain)
                counter += 1
                if finished:
                    break
    if not finished:
        target.unlink(missing_ok=True)
        raise ValueError("Sauvegarde chiffrée incomplète.")


# ------------------------------------------------------------------- snapshots


def list_snapshots(target: Path) -> list[Path]:
    if not target.is_dir():
        return []
    return sorted(
        (
            path
            for path in target.iterdir()
            if not path.is_symlink() and path.is_dir() and SNAPSHOT_PATTERN.fullmatch(path.name)
        ),
        key=lambda path: path.name,
    )


def snapshot_time(snapshot: Path) -> datetime:
    return datetime.strptime(snapshot.name, "%Y%m%dT%H%M%S%fZ").replace(tzinfo=timezone.utc)


def _copy_tree_incrementally(source: Path, destination: Path, previous: Path | None) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    if not source.exists():
        return
    for source_path in source.rglob("*"):
        if source_path.is_symlink():
            raise ValueError(f"Les liens symboliques ne sont pas pris en charge : {source_path}")
        relative = source_path.relative_to(source)
        target_path = destination / relative
        if source_path.is_dir():
            target_path.mkdir(parents=True, exist_ok=True)
            continue
        target_path.parent.mkdir(parents=True, exist_ok=True)
        previous_path = previous / relative if previous is not None else None
        source_stat = source_path.stat()
        if (
            previous_path is not None
            and previous_path.is_file()
            and previous_path.stat().st_size == source_stat.st_size
            and previous_path.stat().st_mtime_ns == source_stat.st_mtime_ns
        ):
            try:
                os.link(previous_path, target_path)
                continue
            except OSError:
                pass
        shutil.copy2(source_path, target_path)


def copy_database(database_path: Path, target: Path) -> None:
    """Consistent copy of a live SQLite database (online backup API, not a raw copy)."""
    source = sqlite3.connect(str(database_path), timeout=30)
    try:
        destination = sqlite3.connect(str(target), timeout=30)
        try:
            source.backup(destination, pages=128, sleep=0.1)
            destination.execute("PRAGMA journal_mode=DELETE")
            destination.commit()
        finally:
            destination.close()
    finally:
        source.close()


def create_backup(
    data_dir: Path,
    target: Path,
    retain: int,
    library_dir: Path | None = None,
    passphrase: str | None = None,
) -> Path:
    database_path = data_dir / "app.db"
    if not database_path.is_file():
        raise ValueError(f"Base SQLite absente : {database_path}")
    if retain < 1:
        raise ValueError("Le nombre de sauvegardes à conserver doit être supérieur à zéro.")
    data_dir = data_dir.resolve()
    library_dir = Path(library_dir or data_dir / "library").expanduser().resolve()
    validate_library_path(data_dir, library_dir)
    target = target.expanduser().resolve()
    if any(
        target == source or target in source.parents or source in target.parents
        for source in (data_dir, library_dir)
    ):
        raise ValueError("Le dossier de sauvegarde et les données ne doivent pas se chevaucher.")
    target.mkdir(parents=True, exist_ok=True)
    reject_symlinks(data_dir)
    if library_dir.exists() and not (library_dir == data_dir or data_dir in library_dir.parents):
        reject_symlinks(library_dir)
    existing = list_snapshots(target)
    previous = existing[-1] if existing else None
    if previous is not None:
        reject_symlinks(previous)
    snapshot = target / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    snapshot.mkdir()
    try:
        copy_database(database_path, snapshot / "app.db")
        for directory in ("files", "thumbs", "trash"):
            source = data_dir / directory
            if source.is_dir() and any(source.iterdir()):  # « files »: storage of old versions only
                _copy_tree_incrementally(source, snapshot / directory, previous / directory if previous else None)
        _copy_tree_incrementally(
            library_dir, snapshot / "library", previous / "library" if previous else None
        )
        verify_database(snapshot / "app.db", snapshot)
        (snapshot / "LISEZMOI.txt").write_text(
            "Sauvegarde de Gestion immobilière\n\n"
            "library/ : vos documents et photos, rangés par bien et par dossier\n"
            "app.db (ou app.db.enc si chiffrée) : la base de données (biens, baux, loyers, contacts…)\n"
            "thumbs/, trash/ : miniatures et corbeille\n\n"
            "Restauration : python scripts/restore.py <ce dossier>\n",
            encoding="utf-8",
        )
        if passphrase:
            encrypt_file(snapshot / "app.db", snapshot / "app.db.enc", passphrase)
            (snapshot / "app.db").unlink()
        for old in list_snapshots(target)[:-retain]:
            shutil.rmtree(old)
    except Exception:
        shutil.rmtree(snapshot, ignore_errors=True)
        raise
    return snapshot


# ------------------------------------------------------- automatic backups


_lock = threading.Lock()
_stop: threading.Event | None = None
_thread: threading.Thread | None = None


def read_status(data_dir: Path) -> dict:
    try:
        return json.loads((data_dir / STATUS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_status(data_dir: Path, **values) -> None:
    status = read_status(data_dir) | values
    (data_dir / STATUS_FILE).write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8")


def run_backup(config) -> Path | None:
    """Make one backup now (skipped when another one is running). The result, success or
    error, is kept in ``backup-status.json`` for the backups and status pages."""
    if config.backup_dir is None:
        raise ValueError("Aucun dossier de sauvegarde : définissez APP_BACKUP_DIR.")
    if not _lock.acquire(blocking=False):
        return None
    started = datetime.now(timezone.utc)
    try:
        snapshot = create_backup(
            config.data_dir, config.backup_dir, config.backup_retain,
            config.library_path, config.backup_passphrase,
        )
        _write_status(
            config.data_dir, last_success=started.isoformat(), last_snapshot=snapshot.name,
            last_error=None, last_error_at=None,
        )
        return snapshot
    except Exception as exc:
        logger.exception("backup failed")
        _write_status(config.data_dir, last_error=str(exc), last_error_at=started.isoformat())
        raise
    finally:
        _lock.release()


def backup_running() -> bool:
    return _lock.locked()


def run_backup_in_background(config) -> None:
    def run() -> None:
        try:
            run_backup(config)
        except Exception:
            pass  # recorded in the status file

    threading.Thread(target=run, name="backup-now", daemon=True).start()


def is_due(config, now: datetime) -> bool:
    """Once a day, at or after BACKUP_HOUR (local time), when today has no backup yet."""
    if config.backup_dir is None or config.backup_hour < 0:
        return False
    local = now.astimezone()
    if local.hour < config.backup_hour:
        return False
    snapshots = list_snapshots(config.backup_dir)
    if snapshots and snapshot_time(snapshots[-1]).astimezone().date() == local.date():
        return False
    last_error = read_status(config.data_dir).get("last_error_at")
    if last_error:  # after a failure, wait an hour before trying again
        failed = datetime.fromisoformat(last_error)
        if (now - failed).total_seconds() < 3600:
            return False
    return True


def start_backup_scheduler(config) -> None:
    global _stop, _thread
    if config.backup_dir is None or config.backup_hour < 0:
        return
    if _thread is not None and _thread.is_alive():
        return
    _stop = threading.Event()
    stop = _stop

    def loop() -> None:
        while not stop.wait(600):
            try:
                if is_due(config, datetime.now(timezone.utc)):
                    run_backup(config)
            except Exception:
                pass  # recorded in the status file

    _thread = threading.Thread(target=loop, name="backup-scheduler", daemon=True)
    _thread.start()


def stop_backup_scheduler() -> None:
    global _stop, _thread
    if _stop is not None:
        _stop.set()
    if _thread is not None:
        _thread.join(timeout=2)
    _stop = _thread = None


def overview(config) -> dict:
    """What the backups page shows."""
    snapshots = list_snapshots(config.backup_dir) if config.backup_dir else []
    return {
        "configured": config.backup_dir is not None,
        "directory": config.backup_dir,
        "hour": config.backup_hour,
        "retain": config.backup_retain,
        "encrypted": bool(config.backup_passphrase),
        "running": backup_running(),
        "status": read_status(config.data_dir),
        "snapshots": [
            {
                "name": snapshot.name,
                "at": snapshot_time(snapshot),
                "encrypted": (snapshot / "app.db.enc").is_file(),
            }
            for snapshot in reversed(snapshots)
        ],
    }
