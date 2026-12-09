import hashlib
import io
import os
import time
import unicodedata
from pathlib import Path

import pytest
from sqlmodel import select

from app.models import (
    Document,
    DocumentCategory,
    DocumentTag,
    Folder,
    Photo,
    Property,
    PropertyKind,
    Tag,
    User,
)
from app.services import library
from app.services.documents import delete_document, upload_document
from app.services.folders import create
from app.services.photos import upload_photo
from app.services.text import normalize


def _property(session, name="Appartement"):
    user = User(name="Alice")
    session.add(user)
    session.flush()
    property_ = Property(
        kind=PropertyKind.APARTMENT,
        name=name,
        library_dir="Bien",
        address="Toulouse",
    )
    session.add(property_)
    session.commit()
    return user, property_


def _record_file(
    session,
    user,
    property_,
    root: Path,
    rel_path: str,
    content: bytes,
    *,
    folder_id: int | None = None,
) -> Document:
    path = library.resolve(rel_path, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    stat = path.stat()
    document = Document(
        property_id=property_.id,
        folder_id=folder_id,
        display_name=path.name,
        original_name=path.name,
        sha256=hashlib.sha256(content).hexdigest(),
        rel_path=rel_path,
        file_status="ok",
        mime="application/pdf",
        size_bytes=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
        category=DocumentCategory.OTHER,
        uploaded_by=user.id,
    )
    session.add(document)
    session.commit()
    return document


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("bad<>:\"/\\|?*name.pdf", "bad_________name.pdf"),
        ("CON.txt", "_CON.txt"),
        ("report. ", "report"),
        ("", "sans-nom"),
    ],
)
def test_sanitize_name_replaces_invalid_characters_and_reserved_names(name, expected):
    assert library.sanitize_name(name) == expected


def test_sanitize_name_normalizes_unicode_and_enforces_segment_limit():
    composed = library.sanitize_name("cafe\u0301.pdf")
    assert composed == unicodedata.normalize("NFC", composed)
    assert composed == "café.pdf"
    assert len(library.sanitize_name("x" * 150 + ".pdf")) <= 120
    assert library.sanitize_name("LPT9.tar.gz").startswith("_LPT9")


def test_unique_path_uses_case_and_accent_insensitive_collisions(tmp_path):
    root = tmp_path / "library"
    directory = root / "Bien"
    directory.mkdir(parents=True)
    (directory / "Café.pdf").write_bytes(b"first")

    candidate = library.unique_path(directory, "cafe.pdf", library_root=root)

    assert candidate.name == "cafe (2).pdf"


@pytest.mark.parametrize(
    "rel_path",
    ["../outside.pdf", "Bien/../../outside.pdf", "C:\\outside.pdf", "/outside.pdf"],
)
def test_resolve_rejects_paths_outside_library(tmp_path, rel_path):
    with pytest.raises(ValueError):
        library.resolve(rel_path, tmp_path / "library")


def test_upload_rolls_back_file_when_database_commit_fails(
    session, tmp_path, monkeypatch
):
    user, property_ = _property(session)
    data_dir = tmp_path / "data"

    def fail_commit():
        raise RuntimeError("simulated commit failure")

    monkeypatch.setattr(session, "commit", fail_commit)
    with pytest.raises(RuntimeError, match="simulated"):
        upload_document(
            session,
            property_.id,
            user.id,
            "receipt.pdf",
            io.BytesIO(b"%PDF-1.7\nreceipt"),
            data_dir,
            1024,
            library_root=data_dir / "library",
        )

    assert not list((data_dir / "library").rglob("receipt.pdf"))
    assert not list((data_dir / "library").rglob("*.part"))


def test_folder_rename_moves_descendants_and_keeps_document_links(session, tmp_path):
    user, property_ = _property(session)
    root = tmp_path / "library"
    parent = create(session, property_.id, "Acquisition")
    child = create(session, property_.id, "Notaire", parent.id)
    document = _record_file(
        session,
        user,
        property_,
        root,
        "Bien/Acquisition/Notaire/acte.pdf",
        b"%PDF-1.7\nacte",
        folder_id=child.id,
    )
    tag = Tag(name="Avant achat")
    session.add(tag)
    session.commit()
    session.add(DocumentTag(document_id=document.id, tag_id=tag.id))
    session.commit()

    library.rename_folder(session, parent, "Achat", root)

    assert library.resolve(document.rel_path, root).is_file()
    assert document.rel_path == "Bien/Achat/Notaire/acte.pdf"
    assert session.exec(
        select(DocumentTag).where(DocumentTag.document_id == document.id)
    ).one().tag_id == tag.id


def test_scan_skips_unchanged_files_without_reading_them(session, tmp_path, monkeypatch):
    user, property_ = _property(session)
    root = tmp_path / "library"
    document = _record_file(
        session, user, property_, root, "Bien/_Non classés/unchanged.pdf", b"unchanged"
    )
    path = library.resolve(document.rel_path, root)
    old_time = time.time_ns() - 20_000_000_000
    os.utime(path, ns=(old_time, old_time))
    document.mtime_ns = path.stat().st_mtime_ns
    session.add(document)
    session.commit()

    def fail_hash(_path):
        raise AssertionError("unchanged files must not be hashed")

    monkeypatch.setattr(library, "_hash_file", fail_hash)
    result = library.scan(session, library_root=root, data_dir=tmp_path / "data")

    assert result["skipped"] == 1
    assert result["modified"] == 0


def test_scan_detects_modified_files_and_marks_missing_files(session, tmp_path):
    user, property_ = _property(session)
    root = tmp_path / "library"
    modified = _record_file(
        session, user, property_, root, "Bien/_Non classés/modified.pdf", b"before"
    )
    missing = _record_file(
        session, user, property_, root, "Bien/_Non classés/missing.pdf", b"gone"
    )
    missing_path = library.resolve(missing.rel_path, root)
    missing_path.unlink()
    modified_path = library.resolve(modified.rel_path, root)
    modified_path.write_bytes(b"after with different size")
    old_time = time.time_ns() - 20_000_000_000
    os.utime(modified_path, ns=(old_time, old_time))

    result = library.scan(session, library_root=root, data_dir=tmp_path / "data")

    session.refresh(modified)
    session.refresh(missing)
    assert result["modified"] == 1
    assert result["missing"] == 1
    assert modified.sha256 == hashlib.sha256(b"after with different size").hexdigest()
    assert missing.file_status == "missing"


def test_scan_reconciles_renames_and_preserves_links(session, tmp_path):
    user, property_ = _property(session)
    root = tmp_path / "library"
    document = _record_file(
        session, user, property_, root, "Bien/Old/acte.pdf", b"%PDF-1.7\nacte"
    )
    tag = Tag(name="Notaire")
    session.add(tag)
    session.commit()
    session.add(DocumentTag(document_id=document.id, tag_id=tag.id))
    session.commit()
    old_path = library.resolve(document.rel_path, root)
    new_path = library.resolve("Bien/New name/renamed.pdf", root)
    new_path.parent.mkdir(parents=True)
    old_path.replace(new_path)
    old_time = time.time_ns() - 20_000_000_000
    os.utime(new_path, ns=(old_time, old_time))

    result = library.scan(session, library_root=root, data_dir=tmp_path / "data")

    session.refresh(document)
    assert result["moved"] == 1
    assert document.rel_path == "Bien/New name/renamed.pdf"
    assert document.original_name == "renamed.pdf"
    assert document.folder_id is not None
    assert session.exec(
        select(DocumentTag).where(DocumentTag.document_id == document.id)
    ).one().tag_id == tag.id


def test_scan_reports_ambiguous_hash_matches_and_ignores_temporary_paths(
    session, tmp_path
):
    user, property_ = _property(session)
    root = tmp_path / "library"
    digest = hashlib.sha256(b"same").hexdigest()
    for name in ("first.pdf", "second.pdf"):
        session.add(
            Document(
                property_id=property_.id,
                display_name=name,
                original_name=name,
                sha256=digest,
                rel_path=f"Bien/_Non classés/{name}",
                file_status="ok",
                mime="application/pdf",
                size_bytes=4,
                category=DocumentCategory.OTHER,
                uploaded_by=user.id,
            )
        )
    session.commit()
    for name in ("first.pdf", "second.pdf"):
        library.resolve(f"Bien/_Non classés/{name}", root).unlink(missing_ok=True)
    unknown = library.resolve("Bien/_Non classés/new.pdf", root)
    unknown.parent.mkdir(parents=True, exist_ok=True)
    unknown.write_bytes(b"same")
    ignored = library.resolve("Bien/_Non classés/.hidden/visible.pdf", root)
    ignored.parent.mkdir(parents=True, exist_ok=True)
    ignored.write_bytes(b"ignored")
    part = library.resolve("Bien/_Non classés/upload.part", root)
    part.write_bytes(b"partial")
    old_time = time.time_ns() - 20_000_000_000
    os.utime(unknown, ns=(old_time, old_time))
    os.utime(ignored, ns=(old_time, old_time))
    os.utime(part, ns=(old_time, old_time))

    result = library.scan(session, library_root=root, data_dir=tmp_path / "data")

    assert result["ambiguous"] == 1
    assert result["new"] == 0
    assert session.exec(select(Document).where(Document.display_name == "visible.pdf")).first() is None


def test_photo_room_move_changes_original_path(tmp_path, session):
    user, property_ = _property(session)
    data_dir = tmp_path / "data"
    photo, _ = upload_photo(
        session,
        property_.id,
        user.id,
        "room.jpg",
        io.BytesIO(_jpeg()),
        data_dir,
        1024 * 1024,
        room="Cuisine",
        library_root=data_dir / "library",
    )
    original_path = library.resolve(photo.rel_path, data_dir / "library")

    library.move_photo_to_room(session, photo, "Salon", data_dir / "library")

    assert not original_path.exists()
    assert library.resolve(photo.rel_path, data_dir / "library").is_file()
    assert photo.room == "Salon"


def test_trash_hides_document_and_restore_brings_it_back(session, tmp_path):
    from app.services.documents import list_documents

    user, property_ = _property(session)
    data_dir = tmp_path / "data"
    root = data_dir / "library"
    document, _ = upload_document(
        session,
        property_.id,
        user.id,
        "bail.pdf",
        io.BytesIO(b"%PDF-1.7\nbail"),
        data_dir,
        1024,
        library_root=root,
    )
    tag = Tag(name="bail")
    session.add(tag)
    session.commit()
    session.add(DocumentTag(document_id=document.id, tag_id=tag.id))
    session.commit()
    original = library.resolve(document.rel_path, root)

    delete_document(session, document, data_dir, root)

    assert not original.exists()
    assert (data_dir / document.trash_rel_path).is_file()
    assert document.trashed_at is not None
    assert document in library.list_trash(session)
    listed, total = list_documents(session, property_.id)
    assert document.id not in {item.id for item in listed}
    assert total == 0

    library.restore_document(session, document, data_dir, root)

    assert original.is_file()
    assert document.trashed_at is None
    assert document.file_status == "ok"
    assert session.get(DocumentTag, (document.id, tag.id)) is not None


def test_purge_trash_only_removes_old_items(session, tmp_path):
    from datetime import timedelta

    from app.timeutil import utcnow

    user, property_ = _property(session)
    data_dir = tmp_path / "data"
    root = data_dir / "library"
    old, _ = upload_document(
        session, property_.id, user.id, "old.pdf",
        io.BytesIO(b"%PDF-1.7\nold"), data_dir, 1024, library_root=root,
    )
    recent, _ = upload_document(
        session, property_.id, user.id, "recent.pdf",
        io.BytesIO(b"%PDF-1.7\nrecent"), data_dir, 1024, library_root=root,
    )
    delete_document(session, old, data_dir, root)
    delete_document(session, recent, data_dir, root)
    old.trashed_at = utcnow() - timedelta(days=45)
    session.add(old)
    session.commit()
    old_trash = data_dir / old.trash_rel_path
    recent_trash = data_dir / recent.trash_rel_path

    assert library.purge_trash(session, data_dir, 30) == 1

    assert not old_trash.exists()
    assert recent_trash.is_file()
    assert session.get(Document, recent.id) is not None


def test_migration_dry_run_then_apply_is_idempotent(tmp_path):
    from sqlmodel import Session, SQLModel

    from app.db import create_db_engine
    from scripts.migrate_to_library import migrate_to_library

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    content = b"%PDF-1.7\nlegacy"
    digest = hashlib.sha256(content).hexdigest()
    legacy = data_dir / "files" / digest[:2] / digest
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(content)
    engine = create_db_engine(str(data_dir / "app.db"))
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        user, property_ = _property(session)
        session.add(
            Document(
                property_id=property_.id,
                display_name="Attestation propre",
                original_name="Attestation Achat.pdf",
                sha256=digest,
                mime="application/pdf",
                size_bytes=len(content),
                category=DocumentCategory.OTHER,
                uploaded_by=user.id,
            )
        )
        session.commit()
    engine.dispose()
    library_dir = tmp_path / "library"
    report = tmp_path / "report.csv"

    dry = migrate_to_library(data_dir, library_dir, report_path=report)
    assert dry["errors"] == 0 and dry["documents"] == 1
    assert report.is_file()
    assert not list(library_dir.rglob("*.pdf"))

    applied = migrate_to_library(data_dir, library_dir, apply=True, report_path=report)
    assert applied["errors"] == 0
    copied = list(library_dir.rglob("Attestation Achat.pdf"))
    assert len(copied) == 1
    assert copied[0].read_bytes() == content
    assert legacy.is_file()

    again = migrate_to_library(data_dir, library_dir, apply=True, report_path=report)
    assert again["errors"] == 0
    assert len(list(library_dir.rglob("*.pdf"))) == 1


def _jpeg() -> bytes:
    from PIL import Image

    output = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(output, format="JPEG")
    return output.getvalue()


def test_one_bad_file_does_not_stop_the_scan(session, tmp_path, monkeypatch):
    """A photo that cannot be read (here Pillow's « division by zero » on a picture with no
    height) or a broken picture among the documents is listed with its reason; the other files
    are still imported (LIB-003)."""
    from app.services import photos

    user, property_ = _property(session)
    root = tmp_path / "library"
    old_time = time.time_ns() - 20_000_000_000
    files = {
        "Bien/Photos/Salon/zero.jpg": b"\xff\xd8 not really a jpeg",
        "Bien/_Non classés/bail.pdf": b"%PDF-1.4 fictif",
        "Bien/_Non classés/scan cassé.png": b"\x89PNG broken",
    }
    for rel, raw in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        os.utime(path, ns=(old_time, old_time))

    def zero_height(*_args, **_kwargs):
        raise ZeroDivisionError("division by zero")

    monkeypatch.setattr(photos, "create_photo_derivatives", zero_height)
    result = library.scan(session, library_root=root, data_dir=tmp_path / "data")

    assert result["new"] == 2  # the PDF, and the broken PNG kept as a document without thumbnail
    assert result["errors"] == [{"rel_path": "Bien/Photos/Salon/zero.jpg",
                                 "error": "image illisible (dimensions nulles)"}]
    names = {document.display_name for document in session.exec(select(Document)).all()}
    assert names == {"bail.pdf", "scan cassé.png"}
    assert session.exec(select(Photo)).first() is None
