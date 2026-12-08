import hashlib
import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlmodel import Session

from app import __version__
from app.config import Settings
from app.db import create_db_engine, initialize_database
from app.models import (
    ChecklistItem,
    Document,
    DocumentCategory,
    DocumentText,
    LoanApplication,
    LoanStatus,
    MemberRole,
    Property,
    PropertyKind,
    PropertyMember,
    User,
)
from app.routes import web
from app.services.text_index import (
    _record_result,
    _index_one,
    initialize_text_index,
    search_document_text,
    set_document_sensitive,
    start_text_indexer,
    stop_text_indexer,
    text_index_status,
)
from app.services.applications import checklist_progress_by_application
from app.services.library import resolve
from scripts.backup import create_backup
from scripts.restore import restore_snapshot


def _create_document(engine, data_dir):
    digest = hashlib.sha256(b"snapshot file").hexdigest()
    library_dir = data_dir / "library"
    rel_path = "Bien de test/_Non classés/document.pdf"
    file_path = resolve(rel_path, library_dir)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_bytes(b"snapshot file")
    (data_dir / "thumbs").mkdir(parents=True, exist_ok=True)
    (data_dir / "thumbs" / f"{digest}.jpg").write_bytes(b"thumbnail")
    with Session(engine) as session:
        user = User(name="Alice")
        property_ = Property(
            kind=PropertyKind.APARTMENT,
            name="Bien de test",
            library_dir="Bien de test",
            address="Adresse de test",
        )
        session.add_all((user, property_))
        session.flush()
        session.add(
            PropertyMember(
                user_id=user.id, property_id=property_.id, role=MemberRole.OWNER
            )
        )
        document = Document(
            property_id=property_.id,
            display_name="document.pdf",
            original_name="document.pdf",
            sha256=digest,
            rel_path=rel_path,
            file_status="ok",
            mtime_ns=file_path.stat().st_mtime_ns,
            mime="application/pdf",
            size_bytes=len(b"snapshot file"),
            category=DocumentCategory.OTHER,
            uploaded_by=user.id,
        )
        session.add(document)
        session.commit()
        session.refresh(document)
        return user.id, property_.id, document.id


def test_backup_restore_is_consistent_and_requires_empty_destination(tmp_path):
    data_dir = tmp_path / "source"
    data_dir.mkdir()
    engine = create_db_engine(str(data_dir / "app.db"))
    initialize_database(engine)
    _create_document(engine, data_dir)
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA journal_mode").scalar_one().lower() == "wal"

    backup_target = tmp_path / "backups"
    snapshot = create_backup(data_dir, backup_target, retain=1)
    assert (snapshot / "app.db").is_file()
    assert not (snapshot / "app.db-wal").exists()
    assert (snapshot / "library" / "Bien de test" / "_Non classés" / "document.pdf").is_file()
    assert not (snapshot / "files").exists()  # old storage, not created when empty
    assert "library/" in (snapshot / "LISEZMOI.txt").read_text(encoding="utf-8")

    second_snapshot = create_backup(data_dir, backup_target, retain=1)
    assert second_snapshot != snapshot
    assert list(backup_target.iterdir()) == [second_snapshot]

    occupied = tmp_path / "occupied"
    occupied.mkdir()
    (occupied / "keep.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(ValueError, match="dossier de données vide"):
        restore_snapshot(second_snapshot, occupied)
    assert (occupied / "keep.txt").read_text(encoding="utf-8") == "keep"

    restored = tmp_path / "restored"
    assert restore_snapshot(second_snapshot, restored) == 1
    connection = sqlite3.connect(restored / "app.db")
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 1
    finally:
        connection.close()
    engine.dispose()


def test_health_and_french_status_page_report_database_state(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    engine = create_db_engine(str(data_dir / "app.db"))
    initialize_database(engine)
    config = Settings(data_dir, "127.0.0.1", 8000, 100 * 1024 * 1024, fts_enabled=False)
    monkeypatch.setattr(web, "settings", config)
    monkeypatch.setattr(web, "engine", engine)

    app = FastAPI()
    app.include_router(web.router)
    app.mount(
        "/static",
        StaticFiles(directory=str(Path(web.APP_DIR) / "static")),
        name="static",
    )

    def override_session():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[web.get_session] = override_session
    with TestClient(app) as client:
        health = client.get("/health")
        status = client.get("/status")
    assert health.status_code == 200
    assert health.json()["version"] == __version__
    assert health.json()["document_count"] == 0
    assert health.json()["index_status"]["enabled"] is False
    assert status.status_code == 200
    assert "État du service" in status.text
    engine.dispose()


def test_text_index_is_property_scoped_and_sensitive_content_is_removed(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    engine = create_db_engine(str(data_dir / "app.db"))
    initialize_database(engine)
    user_id, property_id, document_id = _create_document(engine, data_dir)
    if not initialize_text_index(engine, enabled=True):
        pytest.skip("SQLite FTS5 is unavailable")

    with Session(engine) as session:
        _record_result(session, document_id, "Fenêtres rénovées en 2025", "ok")
        assert len(
            search_document_text(
                session, user_id, "fenêtres", property_id=property_id
            )
        ) == 1
        assert text_index_status(engine, enabled=True)["indexed"] == 1
        other_user = User(name="Bob")
        session.add(other_user)
        session.commit()
        assert search_document_text(session, other_user.id, "fenêtres") == []
        document = session.get(Document, document_id)
        set_document_sensitive(session, document, True)
        assert session.get(DocumentText, document_id).status == "skipped"
        assert text_index_status(engine, enabled=True)["skipped"] == 1
        assert search_document_text(
            session, user_id, "fenêtres", property_id=property_id
        ) == []
        assert session.execute(
            text(
                "SELECT COUNT(*) FROM document_fts WHERE document_id = :document_id"
            ),
            {"document_id": document_id},
        ).scalar_one() == 0
    snapshot = create_backup(data_dir, tmp_path / "fts-backups", retain=1)
    restored = tmp_path / "fts-restored"
    assert restore_snapshot(snapshot, restored) == 1
    restored_connection = sqlite3.connect(restored / "app.db")
    try:
        assert restored_connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert restored_connection.execute(
            "SELECT status FROM document_text WHERE document_id = ?",
            (document_id,),
        ).fetchone()[0] == "skipped"
    finally:
        restored_connection.close()
    engine.dispose()


def test_pdf_indexer_marks_scanned_image_pdf_without_text(tmp_path):
    pypdf = pytest.importorskip("pypdf")
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    engine = create_db_engine(str(data_dir / "app.db"))
    initialize_database(engine)
    _user_id, _property_id, document_id = _create_document(engine, data_dir)
    with Session(engine) as session:
        document = session.get(Document, document_id)
        writer = pypdf.PdfWriter()
        writer.add_blank_page(width=72, height=72)
        path = resolve(
            "Bien de test/_Non classés/document.pdf", data_dir / "library"
        )
        with path.open("wb") as target:
            writer.write(target)
        config = Settings(data_dir, "127.0.0.1", 8000, 100 * 1024 * 1024)
        _index_one(session, document, data_dir, config)
        assert session.get(DocumentText, document_id).status == "no_text"
    engine.dispose()


def test_pdf_indexer_obeys_page_and_text_caps(tmp_path):
    pypdf = pytest.importorskip("pypdf")
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    engine = create_db_engine(str(data_dir / "app.db"))
    initialize_database(engine)
    user_id, property_id, document_id = _create_document(engine, data_dir)
    if not initialize_text_index(engine, enabled=True):
        pytest.skip("SQLite FTS5 is unavailable")

    writer = pypdf.PdfWriter()
    for label in ("Alpha", "SecondPage"):
        page = writer.add_blank_page(width=300, height=300)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        font_ref = writer._add_object(font)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})}
        )
        stream = DecodedStreamObject()
        stream.set_data(
            f"BT /F1 12 Tf 10 100 Td ({label}) Tj ET".encode("ascii")
        )
        page[NameObject("/Contents")] = writer._add_object(stream)
    path = resolve(
        "Bien de test/_Non classés/document.pdf", data_dir / "library"
    )
    with path.open("wb") as target:
        writer.write(target)

    with Session(engine) as session:
        document = session.get(Document, document_id)
        config = Settings(
            data_dir,
            "127.0.0.1",
            8000,
            100 * 1024 * 1024,
            fts_max_pages=1,
            fts_max_chars=5,
        )
        _index_one(session, document, data_dir, config)
        assert session.get(DocumentText, document_id).status == "ok"
        assert len(
            search_document_text(
                session, user_id, "Alpha", property_id=property_id
            )
        ) == 1
        assert search_document_text(
            session, user_id, "SecondPage", property_id=property_id
        ) == []
    engine.dispose()


def test_text_indexer_lifecycle_starts_and_stops_cleanly(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    engine = create_db_engine(str(data_dir / "app.db"))
    initialize_database(engine)
    config = Settings(data_dir, "127.0.0.1", 8000, 100 * 1024 * 1024)
    if not initialize_text_index(engine, enabled=True):
        pytest.skip("SQLite FTS5 is unavailable")
    try:
        assert start_text_indexer(engine, config)
        stop_text_indexer()
        assert start_text_indexer(engine, config)
    finally:
        stop_text_indexer()
        engine.dispose()


def test_application_checklist_progress_uses_constant_query_count(tmp_path):
    engine = create_db_engine(str(tmp_path / "test.sqlite3"))
    initialize_database(engine)
    with Session(engine) as session:
        user = User(name="Alice")
        property_ = Property(
            kind=PropertyKind.APARTMENT,
            name="Bien de test",
            address="Adresse de test",
        )
        session.add_all((user, property_))
        session.flush()
        applications = []
        for number in range(5):
            application = LoanApplication(
                property_id=property_.id,
                bank_name=f"Banque {number}",
                status=LoanStatus.DRAFT,
            )
            session.add(application)
            session.flush()
            applications.append(application)
            session.add_all(
                (
                    ChecklistItem(
                        application_id=application.id,
                        label="Provided document",
                        waived=True,
                    ),
                    ChecklistItem(
                        application_id=application.id,
                        label="Missing document",
                    ),
                )
            )
        session.flush()

        statement_count = 0

        def count_statement(*_args):
            nonlocal statement_count
            statement_count += 1

        event.listen(engine, "before_cursor_execute", count_statement)
        try:
            progress = checklist_progress_by_application(session, applications)
        finally:
            event.remove(engine, "before_cursor_execute", count_statement)

        assert statement_count == 2
        assert progress[applications[0].id] == {
            "done": 1,
            "total": 2,
            "missing": 1,
            "required_done": 1,
            "required_total": 2,
        }
    engine.dispose()


def test_version_defaults_to_release(monkeypatch):
    from app.config import _version

    monkeypatch.delenv("APP_VERSION", raising=False)
    assert _version() == __version__
    monkeypatch.setenv("APP_VERSION", "dev")
    assert _version() == __version__
    monkeypatch.setenv("APP_VERSION", "2.0.0-abc123")
    assert _version() == "2.0.0-abc123"
    assert f"## {__version__}" in (Path(__file__).parent.parent / "CHANGELOG.md").read_text(encoding="utf-8")


def test_docker_files_keep_secrets_out():
    root = Path(__file__).parent.parent
    ignored = (root / ".dockerignore").read_text(encoding="utf-8").split()
    for entry in (".env", "data", "backups", "*.key", "*.conf"):
        assert entry in ignored
    assert "USER app" in (root / "Dockerfile").read_text(encoding="utf-8")
