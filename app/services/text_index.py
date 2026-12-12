import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import Engine, func, text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, select

from app.config import Settings
from app.models import Document, DocumentText


logger = logging.getLogger(__name__)
_fts_available = False
_worker: threading.Thread | None = None
_stop_event: threading.Event | None = None
_worker_lock = threading.Lock()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def initialize_text_index(engine: Engine, enabled: bool) -> bool:
    global _fts_available
    _fts_available = False
    if not enabled:
        return False
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE VIRTUAL TABLE IF NOT EXISTS document_fts "
                "USING fts5(document_id UNINDEXED, content)"
            )
    except OperationalError as exc:
        logger.warning("SQLite FTS5 unavailable; text search is disabled: %s", exc)
        return False
    _fts_available = True
    return True


def text_index_available() -> bool:
    return _fts_available


def text_index_status(engine: Engine, enabled: bool) -> dict[str, int | bool]:
    if not enabled or not _fts_available:
        return {
            "enabled": False,
            "indexed": 0,
            "no_text": 0,
            "skipped": 0,
            "pending": 0,
            "errors": 0,
        }
    with Session(engine) as session:
        counts = {
            status: session.exec(
                select(func.count(DocumentText.document_id)).where(
                    DocumentText.status == status
                )
            ).one()
            for status in ("ok", "no_text", "skipped", "error")
        }
        pending = session.exec(
            select(func.count(Document.id))
            .outerjoin(DocumentText, DocumentText.document_id == Document.id)
            .where(
                DocumentText.document_id.is_(None),
                Document.trashed_at.is_(None),
            )
        ).one()
    return {
        "enabled": True,
        "indexed": counts["ok"],
        "no_text": counts["no_text"],
        "skipped": counts["skipped"],
        "pending": pending,
        "errors": counts["error"],
    }


def clear_document_index(
    session: Session, document_id: int, status: str | None = None
) -> None:
    _delete_fts_content(session, document_id)
    record = session.get(DocumentText, document_id)
    if status is None:
        if record is not None:
            session.delete(record)
        return
    if record is None:
        record = DocumentText(
            document_id=document_id, indexed_at=_utcnow(), status=status
        )
    else:
        record.indexed_at = _utcnow()
        record.status = status
    session.add(record)


def _delete_fts_content(session: Session, document_id: int) -> None:
    has_fts_table = session.execute(
        text(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' "
            "AND name = 'document_fts'"
        )
    ).first()
    if has_fts_table:
        session.execute(
            text("DELETE FROM document_fts WHERE document_id = :document_id"),
            {"document_id": document_id},
        )


def set_document_sensitive(session: Session, document: Document, sensitive: bool) -> None:
    document.is_sensitive = sensitive
    session.add(document)
    if sensitive:
        clear_document_index(session, document.id, status="skipped")
    else:
        clear_document_index(session, document.id)
    session.commit()


def search_document_text(
    session: Session,
    user_id: int,
    query: str,
    *,
    property_id: int | None = None,
    index_sensitive: bool = False,
    limit: int = 50,
) -> list[dict]:
    if not _fts_available or not query.strip():
        return []
    if session.execute(text("SELECT 1 FROM sqlite_master WHERE name = 'document_fts'")).first() is None:
        return []  # index not built in this database (yet): no text results rather than an error
    # Every word, in any order (each quoted, so that FTS operators typed by the user stay plain text).
    words = [word.replace('"', '""') for word in query.strip()[:200].split() if word.strip('"')][:12]
    if not words:
        return []
    phrase = " ".join(f'"{word}"' for word in words)
    conditions = [
        "document_fts MATCH :query",
        "dt.status = 'ok'",
        "d.trashed_at IS NULL",
    ]
    params: dict[str, object] = {"query": phrase, "user_id": user_id, "limit": limit}
    if not index_sensitive:
        conditions.append("d.is_sensitive = 0")
    if property_id is not None:
        conditions.append("d.property_id = :property_id")
        params["property_id"] = property_id
    result = session.execute(
        text(
            "SELECT d.id AS document_id, d.property_id, d.display_name, "
            "p.name AS property_name, "
            "snippet(document_fts, 1, '‹', '›', '…', 12) AS snippet "
            "FROM document_fts "
            "JOIN documents d ON d.id = CAST(document_fts.document_id AS INTEGER) "
            "JOIN document_text dt ON dt.document_id = d.id "
            "JOIN properties p ON p.id = d.property_id "
            "JOIN property_members pm ON pm.property_id = d.property_id "
            "WHERE " + " AND ".join(conditions) + " AND pm.user_id = :user_id "
            "ORDER BY d.id DESC LIMIT :limit"
        ),
        params,
    )
    return [dict(row._mapping) for row in result]


def _record_result(session: Session, document_id: int, content: str, status: str) -> None:
    _delete_fts_content(session, document_id)
    if status == "ok":
        session.execute(
            text(
                "INSERT INTO document_fts (document_id, content) "
                "VALUES (:document_id, :content)"
            ),
            {"document_id": document_id, "content": content},
        )
    record = session.get(DocumentText, document_id)
    if record is None:
        record = DocumentText(
            document_id=document_id, indexed_at=_utcnow(), status=status
        )
    else:
        record.indexed_at = _utcnow()
        record.status = status
    session.add(record)
    session.commit()


def _index_one(
    session: Session, document: Document, data_dir: Path, config: Settings
) -> None:
    session.refresh(document)
    if document.is_sensitive and not config.fts_index_sensitive:
        _record_result(session, document.id, "", "skipped")
        return
    if document.mime != "application/pdf":
        _record_result(session, document.id, "", "skipped")
        return
    try:
        from pypdf import PdfReader
        from app.services.library import open_for_read

        with open_for_read(document, config.library_path) as source:
            reader = PdfReader(source)
            chunks: list[str] = []
            size = 0
            for page in reader.pages[: config.fts_max_pages]:
                text_value = page.extract_text() or ""
                if not text_value:
                    continue
                remaining = config.fts_max_chars - size
                if remaining <= 0:
                    break
                text_value = text_value[:remaining]
                chunks.append(text_value)
                size += len(text_value)
        content = "\n".join(chunks)
        session.refresh(document)
        if document.is_sensitive and not config.fts_index_sensitive:
            _record_result(session, document.id, "", "skipped")
            return
        _record_result(session, document.id, content, "ok" if content.strip() else "no_text")
    except Exception as exc:
        logger.warning("Text indexing failed for document %s: %s", document.id, exc)
        _record_result(session, document.id, "", "error")


def index_pending(engine: Engine, config: Settings) -> int:
    """Index every document still waiting, now (the demo data is indexed before it is copied)."""
    if not initialize_text_index(engine, config.fts_enabled):
        return 0
    count = 0
    with Session(engine) as session:
        while True:
            document = session.exec(
                select(Document)
                .outerjoin(DocumentText, DocumentText.document_id == Document.id)
                .where(DocumentText.document_id.is_(None), Document.trashed_at.is_(None))
                .order_by(Document.id)
                .limit(1)
            ).first()
            if document is None:
                return count
            _index_one(session, document, config.data_dir, config)
            count += 1


def _index_loop(
    engine: Engine, data_dir: Path, config: Settings, stop_event: threading.Event
) -> None:
    if os.name == "posix":
        try:
            os.nice(10)
        except OSError:
            logger.warning("Could not lower text-index worker priority")
    while not stop_event.is_set():
        try:
            with Session(engine) as session:
                document = session.exec(
                    select(Document)
                    .outerjoin(
                        DocumentText, DocumentText.document_id == Document.id
                    )
                    .where(
                        DocumentText.document_id.is_(None),
                        Document.trashed_at.is_(None),
                    )
                    .order_by(Document.id)
                    .limit(1)
                ).first()
                if document is not None:
                    _index_one(session, document, data_dir, config)
                    continue
        except Exception:
            logger.exception("Text-index worker iteration failed")
        stop_event.wait(5)


def start_text_indexer(engine: Engine, config: Settings) -> bool:
    global _worker, _stop_event
    available = initialize_text_index(engine, config.fts_enabled)
    if not available:
        stop_text_indexer()
        return False
    with _worker_lock:
        if _worker is not None and _worker.is_alive():
            if _stop_event is not None:
                _stop_event.clear()
            return True
        _stop_event = threading.Event()
        _worker = threading.Thread(
            target=_index_loop,
            args=(engine, config.data_dir, config, _stop_event),
            name="document-text-indexer",
            daemon=True,
        )
        _worker.start()
    return True


def stop_text_indexer() -> None:
    global _worker, _stop_event
    with _worker_lock:
        if _stop_event is not None:
            _stop_event.set()
        worker = _worker
    if worker is not None:
        worker.join(timeout=2)
    with _worker_lock:
        if _worker is worker and (worker is None or not worker.is_alive()):
            _worker = None
            _stop_event = None
