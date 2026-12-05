"""Import of phone call logs: SMS Backup & Restore XML, generic CSV, Tasker dumps.

Only calls whose number matches a known contact are stored. Everything else is
counted and discarded. Imports are idempotent (external_id = date|number|type).
"""

import csv
import logging
import re
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

from sqlalchemy import func
from sqlmodel import Session, select

from app.models import (
    Contact,
    ContactPhone,
    ContactProperty,
    Interaction,
    InteractionSource,
)
from app.services.contact_points import normalize_phone
from app.services.text import normalize

logger = logging.getLogger(__name__)

DEFAULT_COLUMNS = ("number", "date", "duration", "type", "name")
BATCH_SIZE = 500
SETTLE_SECONDS = 15
IGNORED_TYPES = {6}  # blocked
# Android CallLog types -> interaction direction. 5 (rejected) counts as missed.
TYPE_DIRECTIONS = {1: "incoming", 2: "outgoing", 3: "missed", 4: "incoming", 5: "missed", 7: "incoming"}


class CallFormatError(ValueError):
    """The file is not a supported call log."""


@dataclass(frozen=True)
class CallRecord:
    occurred_at: datetime  # naive UTC
    phone_norm: str
    direction: str
    duration: int | None
    epoch_ms: int
    call_type: int

    @property
    def external_id(self) -> str:
        return f"{self.epoch_ms}|{self.phone_norm}|{self.call_type}"


def _epoch_to_ms(value: str) -> int | None:
    value = value.strip()
    if not value.isdigit():
        return None
    number = int(value)
    if len(value) == 13:
        return number
    if len(value) == 10 and value[0] in "12":
        return number * 1000
    return None


def _make_record(
    number: str | None, epoch_ms: int | None, call_type: int | None, duration: str | None
) -> CallRecord | None:
    if epoch_ms is None or call_type is None:
        return None
    if call_type in IGNORED_TYPES or call_type not in TYPE_DIRECTIONS:
        return None
    phone_norm = normalize_phone(number)
    if not phone_norm:
        return None
    try:
        seconds = int(float(duration)) if duration not in (None, "") else None
    except ValueError:
        seconds = None
    occurred = datetime.fromtimestamp(epoch_ms / 1000, timezone.utc).replace(tzinfo=None)
    return CallRecord(
        occurred_at=occurred,
        phone_norm=phone_norm,
        direction=TYPE_DIRECTIONS[call_type],
        duration=seconds if seconds and seconds > 0 else None,
        epoch_ms=epoch_ms,
        call_type=call_type,
    )


def parse_xml(path: Path) -> Iterator[CallRecord]:
    """Stream <call> elements with constant memory (clear as we go)."""
    with path.open("rb") as handle:
        head = handle.read(4096).lower()
    if b"<!entity" in head or b"<!doctype" in head and b"[" in head:
        raise CallFormatError("Ce fichier XML contient des entités non autorisées.")
    context = ET.iterparse(str(path), events=("start", "end"))
    try:
        _, root = next(context)
    except (StopIteration, ET.ParseError) as exc:
        raise CallFormatError("Fichier XML illisible.") from exc
    try:
        for event, element in context:
            if event != "end" or element.tag != "call":
                continue
            attrs = element.attrib
            epoch = _epoch_to_ms(attrs.get("date", ""))
            try:
                call_type = int(attrs.get("type", ""))
            except ValueError:
                call_type = None
            record = _make_record(attrs.get("number"), epoch, call_type, attrs.get("duration"))
            element.clear()
            root.clear()
            if record is not None:
                yield record
    except ET.ParseError as exc:
        raise CallFormatError("Fichier XML illisible.") from exc


_DIRECTION_WORDS = {
    "incoming": 1, "in": 1, "inbound": 1, "entrant": 1, "recu": 1, "received": 1,
    "outgoing": 2, "out": 2, "outbound": 2, "sortant": 2, "emis": 2, "sent": 2,
    "missed": 3, "manque": 3, "absence": 3, "rejected": 5, "rejete": 5, "refuse": 5,
}


def _call_type(value: str) -> int | None:
    """Android type number, or a (French/English) direction word."""
    text = normalize(value or "")
    if not text:
        return None
    if text.isdigit():
        return int(text)
    if text in _DIRECTION_WORDS:
        return _DIRECTION_WORDS[text]
    for word in text.split():
        if word in _DIRECTION_WORDS and word != "in":
            return _DIRECTION_WORDS[word]
    return None


_FR_DATE = re.compile(
    r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})(?:[ T]+(\d{1,2})[:h](\d{2})(?::(\d{2}))?)?$"
)


def _parse_date_text(value: str) -> int | None:
    ms = _epoch_to_ms(value)
    if ms is not None:
        return ms
    value = value.strip().replace("Z", "+00:00")
    french = _FR_DATE.match(value)
    if french:
        day, month, year, hour, minute, second = french.groups()
        try:
            moment = datetime(
                int(year), int(month), int(day), int(hour or 0), int(minute or 0), int(second or 0)
            ).astimezone()
        except ValueError:
            return None
        return int(moment.timestamp() * 1000)
    for candidate in (value, value.replace(" ", "T")):
        try:
            moment = datetime.fromisoformat(candidate)
        except ValueError:
            continue
        if moment.tzinfo is None:
            moment = moment.astimezone()
        return int(moment.timestamp() * 1000)
    return None


def _duration_seconds(value: str | None) -> str | None:
    """Seconds as text from ``45``, ``45.0``, ``01:23``, ``1:02:03`` or ``1 min 30 s``."""
    text = (value or "").strip().casefold()
    if not text:
        return None
    if re.fullmatch(r"\d+(?:[.,]\d+)?", text):
        return str(int(float(text.replace(",", "."))))
    if re.fullmatch(r"\d+(?::\d{1,2}){1,2}", text):
        seconds = 0
        for part in text.split(":"):
            seconds = seconds * 60 + int(part)
        return str(seconds)
    found = re.findall(r"(\d+)\s*(h|min|mn|m|s|sec)?", text)
    if found and found[0][1]:
        factors = {"h": 3600, "min": 60, "mn": 60, "m": 60, "s": 1, "sec": 1}
        seconds, previous = 0, None
        for amount, unit in found:
            if not unit:  # "1 min 30" / "1h30": the bare tail is the next smaller unit
                unit = {"h": "min", "min": "s", "mn": "s", "m": "s"}.get(previous)
                if unit is None:
                    return None
            seconds += int(amount) * factors[unit]
            previous = unit
        return str(seconds)
    return None


# Header names accepted for each column (compared after text.normalize()).
_HEADER_SYNONYMS = {
    "date": {"date", "datetime", "date heure", "date et heure", "horodatage", "timestamp", "call date", "jour"},
    "time": {"heure", "time", "hour"},
    "number": {
        "number", "numero", "num", "phone", "phone number", "telephone", "tel",
        "numero de telephone", "contact number", "correspondant", "from", "to",
    },
    "type": {"type", "direction", "sens", "call type", "type d appel", "type appel"},
    "duration": {"duration", "duree", "duration seconds", "duree s", "seconds", "secondes", "duree secondes"},
}


def _header_mapping(cells: list[str]) -> dict[str, int] | None:
    mapping: dict[str, int] = {}
    for index, cell in enumerate(cells):
        name = re.sub(r"[^\w]+", " ", normalize(cell.strip().strip('"'))).strip()
        for key, synonyms in _HEADER_SYNONYMS.items():
            if key not in mapping and name in synonyms:
                mapping[key] = index
                break
    if "date" in mapping and "number" in mapping:
        return mapping
    return None


def _sniff_delimiter(line: str) -> str:
    counts = {delimiter: line.count(delimiter) for delimiter in (";", "\t", ",", "|")}
    return max(counts, key=lambda delimiter: counts[delimiter]) if any(counts.values()) else ";"


def parse_csv(path: Path) -> Iterator[CallRecord]:
    """CSV with a header (any column order, French or English names, delimiter
    ``;`` ``,`` tab or ``|``), or headerless ``date;number;direction;duration``."""
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
        mapping = {"date": 0, "number": 1, "type": 2, "duration": 3}
        # The header and the data rows may use different separators (Tasker
        # writes "number,date,..." then "0612...;1796...;..."): the header's is
        # sniffed on its own line, the data's once on the first data row.
        data_delimiter = None
        for line in handle:
            if not line.strip():
                continue
            header = _header_mapping(next(csv.reader([line], delimiter=_sniff_delimiter(line)), []))
            if header is not None:
                mapping = header
                continue
            if data_delimiter is None:
                data_delimiter = _sniff_delimiter(line)
            row = next(csv.reader([line], delimiter=data_delimiter), [])
            if not row or not any(cell.strip() for cell in row):
                continue
            if max(mapping.get("date", 0), mapping.get("number", 0)) >= len(row):
                continue

            def cell(key: str) -> str | None:
                index = mapping.get(key)
                return row[index].strip() if index is not None and index < len(row) else None

            date_text = cell("date") or ""
            if cell("time"):
                date_text = f"{date_text} {cell('time')}"
            epoch = _parse_date_text(date_text)
            raw_type = cell("type")
            # No direction column: count the call as incoming rather than losing it.
            call_type = _call_type(raw_type) if raw_type is not None else 1
            record = _make_record(cell("number"), epoch, call_type, _duration_seconds(cell("duration")))
            if record is not None:
                yield record


_SEPARATORS = re.compile(r"[;\t|,]")


def _split_tasker(line: str) -> list[str]:
    return [part.strip().strip('"').strip("'") for part in _SEPARATORS.split(line)]


def _from_mapping(values: dict[str, str]) -> CallRecord | None:
    call_type = values.get("type", "")
    return _make_record(
        values.get("number"),
        _epoch_to_ms(values.get("date", "")),
        int(call_type) if call_type.isdigit() else None,
        values.get("duration"),
    )


def _heuristic(parts: list[str]) -> CallRecord | None:
    """Find the date (epoch), the number (+ or long), then duration and type among
    the remaining numeric fields (duration first, Android type last)."""
    epoch = None
    date_index = None
    for index, part in enumerate(parts):
        ms = _epoch_to_ms(part)
        if ms is not None and len(part) == 13:
            epoch, date_index = ms, index
            break
    if epoch is None:
        for index, part in enumerate(parts):
            ms = _epoch_to_ms(part)
            if ms is not None:
                epoch, date_index = ms, index
                break
    if epoch is None:
        return None
    number = None
    number_index = None
    for index, part in enumerate(parts):
        if index == date_index:
            continue
        digits = re.sub(r"\D", "", part)
        if part.startswith("+") or (len(digits) >= 6 and re.fullmatch(r"[+\d ()./-]+", part)):
            number, number_index = part, index
            break
    others = [
        part
        for index, part in enumerate(parts)
        if index not in (date_index, number_index) and part.isdigit()
    ]
    if number is None or not others:
        return None
    call_type = int(others[-1]) if len(others) >= 2 or others[-1] in "1234567" else None
    duration = others[0] if len(others) >= 2 else None
    return _make_record(number, epoch, call_type, duration)


def parse_tasker_lines(
    lines: Iterable[str], columns: tuple[str, ...] = DEFAULT_COLUMNS
) -> Iterator[CallRecord]:
    """Tasker "SQL Query" dump: one call per line, columns separated by , ; | or tab.

    A header line (containing the column names) is detected and used; otherwise
    ``columns`` gives the order, with a heuristic fallback when it does not fit.
    """
    active = tuple(columns)
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        parts = _split_tasker(line)
        lowered = [part.casefold() for part in parts]
        if "number" in lowered and "date" in lowered:
            active = tuple(lowered)
            continue
        if all("=" in part for part in parts):
            mapping = {}
            for part in parts:
                key, _, value = part.partition("=")
                mapping[key.strip().casefold()] = value.strip()
            record = _from_mapping(mapping)
        else:
            record = None
            if len(parts) >= len(active[:4]):
                record = _from_mapping(dict(zip(active, parts)))
            if record is None:
                record = _heuristic(parts)
        if record is not None:
            yield record


def parse_call_file(path: Path, columns: tuple[str, ...] = DEFAULT_COLUMNS) -> Iterator[CallRecord]:
    with path.open("rb") as handle:
        head = handle.read(2048).lstrip(b"\xef\xbb\xbf \t\r\n")
    if head.startswith(b"<"):
        return parse_xml(path)
    with path.open("r", encoding="utf-8-sig", errors="replace") as handle:
        sample = handle.read(4096)
    first = next((line for line in sample.splitlines() if line.strip()), "")
    delimiter = _sniff_delimiter(first)
    head_parts = next(csv.reader([first], delimiter=delimiter), [])
    if _header_mapping(head_parts) is not None:
        return parse_csv(path)
    semicolon_parts = first.split(";")
    if len(semicolon_parts) >= 3 and _parse_date_text(semicolon_parts[0]) is not None:
        return parse_csv(path)
    return _tasker_file(path, columns)


def _tasker_file(path: Path, columns: tuple[str, ...]) -> Iterator[CallRecord]:
    with path.open("r", encoding="utf-8-sig", errors="replace") as handle:
        yield from parse_tasker_lines(handle, columns)


# --------------------------------------------------------------------- matching


def build_phone_index(session: Session, contact_ids: list[int] | None = None) -> dict[str, list[int]]:
    """phone_norm -> contact ids. ``contact_ids`` restricts to visible contacts."""
    query = select(ContactPhone.phone_norm, ContactPhone.contact_id)
    if contact_ids is not None:
        if not contact_ids:
            return {}
        query = query.where(ContactPhone.contact_id.in_(contact_ids))
    index: dict[str, list[int]] = {}
    for phone_norm, contact_id in session.exec(query).all():
        index.setdefault(phone_norm, []).append(contact_id)
    return index


def _single_property_by_contact(session: Session, contact_ids: Iterable[int]) -> dict[int, int]:
    ids = list(set(contact_ids))
    if not ids:
        return {}
    rows = session.exec(
        select(ContactProperty.contact_id, func.min(ContactProperty.property_id))
        .where(ContactProperty.contact_id.in_(ids))
        .group_by(ContactProperty.contact_id)
        .having(func.count(func.distinct(ContactProperty.property_id)) == 1)
    ).all()
    return {contact_id: property_id for contact_id, property_id in rows}


def _batches(records: Iterable[CallRecord], size: int) -> Iterator[list[CallRecord]]:
    batch: list[CallRecord] = []
    for record in records:
        batch.append(record)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def process_calls(
    session: Session,
    records: Iterable[CallRecord],
    index: dict[str, list[int]],
    *,
    user_id: int | None,
    write: bool,
) -> dict:
    """Match, dedupe and (optionally) store. Returns counters; stores nothing for
    unmatched numbers."""
    summary = {"total": 0, "unmatched": 0, "duplicates": 0, "new": 0, "per_contact": {}}
    seen_in_run: set[tuple[int, str]] = set()
    for batch in _batches(records, BATCH_SIZE):
        summary["total"] += len(batch)
        matched: list[tuple[CallRecord, int]] = []
        for record in batch:
            contacts = index.get(record.phone_norm)
            if not contacts:
                summary["unmatched"] += 1
                continue
            matched.extend((record, contact_id) for contact_id in contacts)
        if not matched:
            continue
        ids = {record.external_id for record, _ in matched}
        existing = {
            (contact_id, external_id)
            for contact_id, external_id in session.exec(
                select(Interaction.contact_id, Interaction.external_id).where(
                    Interaction.source == InteractionSource.CALL_IMPORT.value,
                    Interaction.external_id.in_(ids),
                )
            ).all()
        }
        properties = _single_property_by_contact(session, (cid for _, cid in matched))
        for record, contact_id in matched:
            key = (contact_id, record.external_id)
            if key in existing or key in seen_in_run:
                summary["duplicates"] += 1
                continue
            seen_in_run.add(key)
            summary["new"] += 1
            summary["per_contact"][contact_id] = summary["per_contact"].get(contact_id, 0) + 1
            if write:
                session.add(
                    Interaction(
                        contact_id=contact_id,
                        property_id=properties.get(contact_id),
                        kind="call",
                        direction=record.direction,
                        occurred_at=record.occurred_at,
                        duration_seconds=record.duration,
                        source=InteractionSource.CALL_IMPORT.value,
                        external_id=record.external_id,
                        created_by=user_id,
                    )
                )
        if write:
            session.commit()
    return summary


def parse_columns(value: str | None) -> tuple[str, ...]:
    names = tuple(part.strip().casefold() for part in (value or "").split(",") if part.strip())
    return names or DEFAULT_COLUMNS


def preview_file(
    session: Session, path: Path, contact_ids: list[int] | None, columns: tuple[str, ...] = DEFAULT_COLUMNS
) -> dict:
    index = build_phone_index(session, contact_ids)
    summary = process_calls(session, parse_call_file(path, columns), index, user_id=None, write=False)
    names = {
        contact.id: contact.display_name
        for contact in session.exec(
            select(Contact).where(Contact.id.in_(list(summary["per_contact"])))
        ).all()
    } if summary["per_contact"] else {}
    summary["contacts"] = sorted(
        ((names.get(cid, "?"), count) for cid, count in summary["per_contact"].items())
    )
    return summary


def import_file(
    session: Session,
    path: Path,
    contact_ids: list[int] | None,
    user_id: int | None,
    columns: tuple[str, ...] = DEFAULT_COLUMNS,
) -> dict:
    index = build_phone_index(session, contact_ids)
    return process_calls(session, parse_call_file(path, columns), index, user_id=user_id, write=True)


# ------------------------------------------------------------- watched directory


def list_call_files(directory: Path | None, max_bytes: int) -> list[Path]:
    """Regular, settled files of the watched folder (no recursion, no hidden files)."""
    if directory is None or not directory.is_dir():
        return []
    files = []
    for path in sorted(directory.iterdir()):
        if path.name.startswith(".") or path.is_symlink() or not path.is_file():
            continue
        if path.suffix.casefold() in {".part", ".tmp", ".swp"}:
            continue
        if path.stat().st_size > max_bytes:
            continue
        files.append(path)
    return files


def validate_call_directory(value: str | None, data_dir: Path, library_dir: Path) -> str | None:
    """Check a user's phone-calls folder. Returns the resolved path (or None when
    cleared). Files there are DELETED after import, so the folder must exist and
    must not be, contain or sit inside the app data or the library."""
    text = (value or "").strip()
    if not text:
        return None
    if len(text) > 500 or "\x00" in text:
        raise ValueError("Le chemin du dossier est invalide.")
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise ValueError("Indiquez un chemin absolu (ex. /home/pi/Nextcloud/PhoneCalls).")
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError("Ce dossier n’existe pas sur le serveur.") from exc
    if not resolved.is_dir():
        raise ValueError("Ce chemin n’est pas un dossier.")
    if resolved == Path(resolved.anchor) or resolved == Path.home().resolve():
        raise ValueError("Choisissez un dossier dédié aux journaux d’appels.")
    for protected in (Path(data_dir).resolve(), Path(library_dir).resolve()):
        if resolved == protected or protected in resolved.parents or resolved in protected.parents:
            raise ValueError("Ce dossier ne doit pas recouper les données ou la bibliothèque.")
    return str(resolved)


def user_call_directory(user) -> Path | None:
    value = (getattr(user, "call_import_dir", None) or "").strip()
    return Path(value) if value else None


def process_directory(
    session: Session,
    directory: Path | None,
    *,
    max_bytes: int,
    columns: tuple[str, ...] = DEFAULT_COLUMNS,
    delete_after: bool = True,
    only: str | None = None,
    contact_ids: list[int] | None = None,
    user_id: int | None = None,
) -> dict:
    """Import every settled file (matching the given contacts, all contacts when
    None), then delete it.

    A file is deleted only after a fully successful import. Unreadable or
    unrecognized files are kept and reported. Nothing about contents is logged.
    """
    result = {"files": 0, "new": 0, "duplicates": 0, "unmatched": 0, "kept": 0, "deleted": 0}
    now = time.time()
    for path in list_call_files(directory, max_bytes):
        if only is not None and path.name != only:
            continue
        if now - path.stat().st_mtime < SETTLE_SECONDS:
            result["kept"] += 1
            continue
        result["files"] += 1
        try:
            summary = import_file(session, path, contact_ids, user_id, columns)
        except (CallFormatError, OSError, UnicodeError):
            session.rollback()
            result["kept"] += 1
            continue
        if summary["total"] == 0 and path.stat().st_size > 200:
            result["kept"] += 1  # non-trivial file with no recognizable call: keep it
            continue
        for key in ("new", "duplicates", "unmatched"):
            result[key] += summary[key]
        if delete_after:
            try:
                path.unlink()
                result["deleted"] += 1
            except OSError:
                result["kept"] += 1
    logger.info(
        "call import: files=%d new=%d duplicates=%d unmatched=%d deleted=%d kept=%d",
        result["files"], result["new"], result["duplicates"], result["unmatched"],
        result["deleted"], result["kept"],
    )
    return result


_watch_stop: threading.Event | None = None
_watch_thread: threading.Thread | None = None
_watch_lock = threading.Lock()


def process_user_directories(session: Session, *, max_bytes: int, columns: tuple[str, ...]) -> dict:
    """Each user's phone-calls folder is matched against that user's contacts only."""
    from app.models import User

    totals = {"users": 0, "new": 0, "failed": 0}
    users = session.exec(
        select(User).where(User.call_import_dir.is_not(None), User.call_import_dir != "")
    ).all()
    for user in users:
        directory = user_call_directory(user)
        if directory is None or not directory.is_dir():
            continue
        contact_ids = list(session.exec(select(Contact.id).where(Contact.user_id == user.id)).all())
        totals["users"] += 1
        try:
            result = process_directory(
                session, directory, max_bytes=max_bytes, columns=columns,
                contact_ids=contact_ids, user_id=user.id,
            )
        except Exception:
            session.rollback()
            totals["failed"] += 1
            logger.warning("call import: folder of user %s failed", user.id)
            continue
        totals["new"] += result["new"]
    return totals


def start_call_watcher(engine, config) -> None:
    """Optional polling of every user's phone-calls folder (CALL_IMPORT_AUTO=1)."""
    global _watch_stop, _watch_thread
    if not config.call_import_auto:
        return
    if _watch_thread is not None and _watch_thread.is_alive():
        return
    _watch_stop = threading.Event()
    columns = parse_columns(config.call_import_columns)

    def run() -> None:
        assert _watch_stop is not None
        while not _watch_stop.wait(config.call_import_poll_sec):
            if not _watch_lock.acquire(blocking=False):
                continue
            try:
                with Session(engine) as session:
                    process_user_directories(
                        session, max_bytes=config.call_import_max_bytes, columns=columns
                    )
            except Exception:  # never crash the thread
                logger.exception("call import watcher failed")
            finally:
                _watch_lock.release()

    _watch_thread = threading.Thread(target=run, name="call-import-watcher", daemon=True)
    _watch_thread.start()


def stop_call_watcher() -> None:
    global _watch_stop, _watch_thread
    if _watch_stop is not None:
        _watch_stop.set()
    if _watch_thread is not None:
        _watch_thread.join(timeout=2)
    _watch_stop = None
    _watch_thread = None
