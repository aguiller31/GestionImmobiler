import sqlite3
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from app.config import settings
from app.db import create_db_engine, initialize_database
from app.services import backups
from scripts.restore import restore_snapshot
from tests.test_pi_deployment import _create_document


def test_encryption_round_trip_detects_wrong_phrase_and_truncation(tmp_path):
    source = tmp_path / "plain.bin"
    source.write_bytes(b"x" * (backups.CHUNK * 2 + 123))
    sealed, back = tmp_path / "sealed.enc", tmp_path / "back.bin"
    backups.encrypt_file(source, sealed, "phrase secrète")
    assert b"xxxx" not in sealed.read_bytes()[:200]
    backups.decrypt_file(sealed, back, "phrase secrète")
    assert back.read_bytes() == source.read_bytes()
    with pytest.raises(ValueError, match="incorrecte"):
        backups.decrypt_file(sealed, back, "autre phrase")
    truncated = tmp_path / "truncated.enc"
    truncated.write_bytes(sealed.read_bytes()[: len(sealed.read_bytes()) // 2])
    with pytest.raises(ValueError):
        backups.decrypt_file(truncated, back, "phrase secrète")


def test_encrypted_backup_is_restored_with_the_passphrase(tmp_path):
    data_dir = tmp_path / "source"
    data_dir.mkdir()
    engine = create_db_engine(str(data_dir / "app.db"))
    initialize_database(engine)
    _create_document(engine, data_dir)
    snapshot = backups.create_backup(data_dir, tmp_path / "backups", 2, passphrase="secret")
    assert (snapshot / "app.db.enc").is_file() and not (snapshot / "app.db").exists()

    with pytest.raises(ValueError, match="phrase secrète"):
        restore_snapshot(snapshot, tmp_path / "nope")
    restored = tmp_path / "restored"
    assert restore_snapshot(snapshot, restored, passphrase="secret") == 1
    connection = sqlite3.connect(restored / "app.db")
    try:
        assert connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 1
    finally:
        connection.close()


def test_run_backup_records_status_and_nightly_schedule(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    initialize_database(create_db_engine(str(data_dir / "app.db")))
    config = replace(settings, data_dir=data_dir, library_dir=data_dir / "library",
                     backup_dir=tmp_path / "backups", backup_hour=3, backup_passphrase=None)
    night = datetime(2026, 12, 7, 2, 0).astimezone().astimezone(timezone.utc)
    morning = datetime(2026, 12, 7, 4, 0).astimezone().astimezone(timezone.utc)
    assert not backups.is_due(config, night)
    assert backups.is_due(config, morning)

    snapshot = backups.run_backup(config)
    status = backups.read_status(data_dir)
    assert status["last_snapshot"] == snapshot.name and status["last_error"] is None
    overview = backups.overview(config)
    assert overview["snapshots"][0]["name"] == snapshot.name

    broken = replace(config, data_dir=tmp_path / "missing")
    (tmp_path / "missing").mkdir()
    with pytest.raises(ValueError):
        backups.run_backup(broken)
    assert "absente" in backups.read_status(tmp_path / "missing")["last_error"]


def test_backups_page_explains_how_to_enable(tmp_path):
    from app.services.users import create_user
    from fastapi.testclient import TestClient
    from sqlmodel import Session

    from app.db import get_session
    from app.main import app

    engine = create_db_engine(str(tmp_path / "app.db"))
    initialize_database(engine)
    with Session(engine) as session:
        user = create_user(session, "Alice")

        def override():
            yield session

        app.dependency_overrides[get_session] = override
        try:
            client = TestClient(app)
            client.cookies.set("current_user_id", str(user.id))
            page = client.get("/settings/backups")
        finally:
            app.dependency_overrides.clear()
    assert page.status_code == 200
    assert "Sauvegardes" in page.text


def test_full_export_holds_database_and_library(tmp_path):
    import zipfile

    from app.services.export_all import build_export

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    engine = create_db_engine(str(data_dir / "app.db"))
    initialize_database(engine)
    _create_document(engine, data_dir)
    archive = build_export(data_dir, data_dir / "library", tmp_path / "tmp")
    with zipfile.ZipFile(archive) as content:
        names = content.namelist()
        assert "app.db" in names and "LISEZ-MOI.txt" in names
        assert "bibliotheque/Bien de test/_Non classés/document.pdf" in names
        assert content.read("bibliotheque/Bien de test/_Non classés/document.pdf") == b"snapshot file"
