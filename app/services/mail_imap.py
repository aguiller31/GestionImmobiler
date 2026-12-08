"""Read-only Gmail access over IMAP (stdlib only).

Guarantees: mailboxes are opened with readonly=True; only LIST, SELECT, SEARCH,
FETCH (BODY.PEEK / headers / structure) and LOGOUT are issued; no SMTP; message bodies
are never stored; the app password is either stored on the user's account (never
displayed back, never logged) or read from an environment variable whose NAME is
stored; addresses and subjects are never logged (counts only).

Each user has their own accounts; a background thread (MAIL_SYNC_INTERVAL_MIN)
synchronizes every account with auto_sync, one at a time, and an error on one
account (bad password...) is recorded on that account only.

A sync reads the configured folder (All Mail), then the Sent folder found by
its special-use flag, so sent mail is found even when All Mail is not readable.
"""

import base64
import binascii
import email
import email.errors
import email.header
import email.policy
import email.utils
import imaplib
import io
import logging
import os
import re
import socket
import ssl
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

from sqlmodel import Session, select

from app.models import (
    Contact,
    ContactEmail,
    ContactProperty,
    Document,
    Interaction,
    InteractionDocument,
    InteractionSource,
    MailAccount,
)
from app.services.contact_points import extract_emails, normalize_email

logger = logging.getLogger(__name__)

GMAIL_BASE_URL = "https://mail.google.com/mail/u/{account}/"
BATCH = 50
OVERLAP_DAYS = 3
FETCH_ITEMS = (
    "(UID X-GM-THRID INTERNALDATE BODYSTRUCTURE "
    "BODY.PEEK[HEADER.FIELDS (DATE FROM TO CC SUBJECT MESSAGE-ID)])"
)
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


class MailError(Exception):
    """Error with a French message that is safe to show to the user."""


# ----------------------------------------------------------------- pure helpers


def gmail_message_url(
    message_id: str | None,
    thread_ref: str | None = None,
    account_email: str | None = None,
    index: int = 0,
) -> str | None:
    """Link that opens one e-mail in Gmail's web interface.

    The account is chosen with ``?authuser=<address>``, which Gmail redirects to the
    right ``/u/N/`` mailbox (the hash is kept): the numeric index depends on the order
    of the browser's sign-ins, and ``/u/<address>/`` paths did not open. The message is
    found with an ``rfc822msgid:`` search on its Message-ID; the hex thread id is only a
    fallback for messages without one.
    """
    if account_email and "@" in account_email:
        base = "https://mail.google.com/mail/?authuser=" + quote(account_email.strip(), safe="")
    else:
        base = GMAIL_BASE_URL.format(account=index)
    message_id = (message_id or "").strip()
    if message_id and not message_id.startswith("uid:"):
        bare = message_id.strip("<>").strip()
        if bare:
            return f"{base}#search/rfc822msgid%3A{quote(bare, safe='')}"
    if thread_ref and re.fullmatch(r"[0-9a-f]+", thread_ref):
        return f"{base}#all/{thread_ref}"
    return None


def gmail_thread_url(thread_ref: str | None, index: int = 0) -> str | None:
    """Backward-compatible helper (thread only)."""
    return gmail_message_url(None, thread_ref, None, index)


def imap_date(value: datetime) -> str:
    """IMAP SINCE date (locale independent): 03-Dec-2026."""
    return f"{value.day:02d}-{_MONTHS[value.month - 1]}-{value.year}"


def compute_since(
    last_gmail_date: datetime | None,
    start_date: datetime | None,
    default_start: datetime | None,
    now: datetime | None = None,
) -> datetime:
    """Incremental sync: newest known message minus 3 days of overlap; first sync:
    the chosen start date, else the oldest property date, else one year back."""
    if last_gmail_date is not None:
        return last_gmail_date - timedelta(days=OVERLAP_DAYS)
    if start_date is not None:
        return start_date
    if default_start is not None:
        return default_start
    return (now or datetime.now(timezone.utc).replace(tzinfo=None)) - timedelta(days=365)


def build_gmail_query(addresses: list[str]) -> str:
    """Gmail X-GM-RAW expression for every address of a contact."""
    parts: list[str] = []
    for address in addresses:
        if not re.fullmatch(r"[^\s\"'()<>\\]+@[^\s\"'()<>\\]+", address):
            continue
        parts.extend((f"from:{address}", f"to:{address}", f"cc:{address}"))
    if not parts:
        raise ValueError("no usable address")
    return "(" + " OR ".join(parts) + ")"


def encode_folder(name: str) -> str:
    """Quote a mailbox name, using IMAP modified UTF-7 for non-ASCII characters."""
    out: list[str] = []
    buffer: list[str] = []

    def flush() -> None:
        if buffer:
            raw = "".join(buffer).encode("utf-16-be")
            out.append("&" + base64.b64encode(raw).decode().rstrip("=").replace("/", ",") + "-")
            buffer.clear()

    for char in name:
        if 0x20 <= ord(char) <= 0x7E:
            flush()
            out.append("&-" if char == "&" else char)
        else:
            buffer.append(char)
    flush()
    encoded = "".join(out).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{encoded}"'


def decode_header_value(raw: str | None) -> str | None:
    """Decode RFC 2047 words and normalize whitespace; None when absent."""
    if raw is None:
        return None
    value = str(raw)
    if "=?" in value:
        try:
            value = str(email.header.make_header(email.header.decode_header(value)))
        except (UnicodeError, LookupError, email.errors.HeaderParseError):
            pass
    value = re.sub(r"\s+", " ", value).strip()
    return value or None


def has_attachment(structure: bytes) -> bool:
    lowered = structure.lower()
    if b'"attachment"' in lowered:
        return True
    return b'"filename"' in lowered and b'"inline"' not in lowered


def parse_message_headers(header_bytes: bytes, account_address: str, internal_date: datetime | None) -> dict:
    """Return date (naive UTC), direction, subject, message_id, from/to/cc addresses."""
    message = email.message_from_bytes(header_bytes, policy=email.policy.compat32)
    sender = extract_emails(decode_header_value(message.get("From")))
    recipients = extract_emails(decode_header_value(message.get("To")))
    copies = extract_emails(decode_header_value(message.get("Cc")))
    occurred = None
    raw_date = message.get("Date")
    if raw_date:
        try:
            parsed = email.utils.parsedate_to_datetime(str(raw_date))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            occurred = parsed.astimezone(timezone.utc).replace(tzinfo=None)
        except (TypeError, ValueError, IndexError):
            occurred = None
    if occurred is None:
        occurred = internal_date
    own = normalize_email(account_address)
    message_id = decode_header_value(message.get("Message-ID"))
    return {
        "occurred_at": occurred,
        "direction": "outgoing" if own and own in sender else "incoming",
        "subject": (decode_header_value(message.get("Subject")) or "")[:500] or None,
        "message_id": message_id[:998] if message_id else None,
        "addresses": set(sender) | set(recipients) | set(copies),
    }


def parse_fetch_response(data: list) -> list[dict]:
    """Group an imaplib FETCH response into one dict per message: meta bytes
    (UID, X-GM-THRID, INTERNALDATE, BODYSTRUCTURE) and header bytes."""
    messages: list[dict] = []
    for item in data:
        if isinstance(item, tuple):
            messages.append({"meta": bytes(item[0]), "headers": bytes(item[1])})
        elif isinstance(item, (bytes, bytearray)) and messages:
            messages[-1]["meta"] += bytes(item)
    result = []
    for message in messages:
        meta = message["meta"]
        uid = re.search(rb"UID (\d+)", meta)
        thread = re.search(rb"X-GM-THRID (\d+)", meta)
        internal = None
        raw_internal = re.search(rb'INTERNALDATE "([^"]+)"', meta)
        if raw_internal:
            parsed = imaplib.Internaldate2tuple(b'INTERNALDATE "' + raw_internal.group(1) + b'"')
            if parsed:
                internal = datetime.fromtimestamp(time.mktime(parsed), timezone.utc).replace(tzinfo=None)
        result.append(
            {
                "uid": uid.group(1).decode() if uid else None,
                "thread": format(int(thread.group(1)), "x") if thread else None,
                "internal_date": internal,
                "attachments": has_attachment(meta),
                "headers": message["headers"],
            }
        )
    return result


def friendly_error(exc: BaseException) -> str:
    text = str(exc).casefold()
    if isinstance(exc, MailError):
        return str(exc)
    if isinstance(exc, imaplib.IMAP4.error):
        if "authenticat" in text or "credential" in text or "login" in text or "invalid" in text:
            return (
                "Connexion refusée par Gmail. Activez la validation en deux étapes "
                "sur votre compte Google, créez un « mot de passe d’application » "
                "et saisissez-le dans « Mes réglages »."
            )
        return "Gmail a refusé la commande (dossier introuvable ?)."
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "Gmail ne répond pas (délai dépassé). Réessayez plus tard."
    if isinstance(exc, (OSError, ssl.SSLError)):
        return "Connexion impossible : vérifiez le réseau et le nom du serveur IMAP."
    return "Erreur inattendue pendant la synchronisation."


# ----------------------------------------------------------------- IMAP session


def account_password(account: MailAccount) -> str | None:
    """The stored app password, else the value of the named environment variable."""
    stored = (account.app_password or "").replace(" ", "")
    if stored:
        return stored
    if account.password_env:
        return os.environ.get(account.password_env) or None
    return None


_LIST_LINE = re.compile(rb'^\((?P<flags>[^)]*)\) (?:"[^"]*"|NIL) (?P<name>.+)$')


def find_all_mail_folder(imap) -> str | None:
    """Name (as the server spells it) of the special-use \\All mailbox, if any."""
    return find_special_folder(imap, b"\\all")


def find_sent_folder(imap) -> str | None:
    """Name of the special-use \\Sent mailbox ("[Gmail]/Messages envoyés"), if any."""
    return find_special_folder(imap, b"\\sent")


def find_special_folder(imap, flag: bytes) -> str | None:
    """Quoted name of the mailbox carrying a special-use ``flag`` (lowercase)."""
    try:
        status, data = imap.list()
    except Exception:  # noqa: BLE001 - optional discovery
        return None
    if status != "OK" or not data:
        return None
    for line in data:
        if not isinstance(line, bytes):
            continue
        match = _LIST_LINE.match(line.strip())
        if match and flag in match.group("flags").lower().split():
            name = match.group("name").strip()
            return name.decode("ascii", "replace") if name.startswith(b'"') else f'"{name.decode("ascii", "replace")}"'
    return None


def open_mailbox(account: MailAccount, timeout: int, imap_factory=None):
    """Connect, log in and SELECT the folder read-only. Returns the IMAP object."""
    from app.services import demo

    if demo.active():
        raise MailError(demo.OFFLINE)
    password = account_password(account)
    if not password:
        if account.password_env:
            raise MailError(
                f"La variable d’environnement « {account.password_env} » est absente ou vide."
            )
        raise MailError("Aucun mot de passe d’application n’est enregistré pour ce compte.")
    factory = imap_factory or imaplib.IMAP4_SSL
    if imap_factory is None:
        imap = factory(
            account.imap_host, 993, ssl_context=ssl.create_default_context(), timeout=timeout
        )
    else:
        imap = factory(account.imap_host, timeout)
    try:
        imap.login(account.username, password)
        status, _ = imap.select(encode_folder(account.folder), readonly=True)
        if status != "OK":
            # The name depends on the Gmail language ("[Gmail]/Tous les messages"
            # in French): use the mailbox flagged \All by the server instead.
            all_mail = find_all_mail_folder(imap)
            if all_mail is None:
                raise MailError(
                    f"Dossier IMAP « {account.folder} » introuvable. Pour Gmail, indiquez "
                    "« [Gmail]/Tous les messages » (ou « [Gmail]/All Mail » en anglais)."
                )
            status, _ = imap.select(all_mail, readonly=True)
            if status != "OK":
                raise MailError("Impossible d’ouvrir le dossier « Tous les messages » de Gmail.")
    except BaseException:
        close_mailbox(imap)
        raise
    return imap


def close_mailbox(imap) -> None:
    try:
        imap.logout()
    except Exception:
        pass


def check_connection(account: MailAccount, timeout: int, imap_factory=None) -> tuple[bool, str]:
    """Login + select + logout, nothing else."""
    try:
        imap = open_mailbox(account, timeout, imap_factory)
    except BaseException as exc:
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return False, friendly_error(exc)
    close_mailbox(imap)
    return True, "Connexion réussie."


def search_uids(imap, addresses: list[str], since: datetime) -> list[bytes]:
    query = build_gmail_query(addresses)
    status, data = imap.uid("SEARCH", "X-GM-RAW", f'"{query}"', "SINCE", imap_date(since))
    if status != "OK" or not data or not data[0]:
        return []
    return data[0].split()


def fetch_headers(imap, uids: list[bytes]) -> list[dict]:
    status, data = imap.uid("FETCH", b",".join(uids), FETCH_ITEMS)
    if status != "OK" or not data:
        return []
    return parse_fetch_response(data)


# ------------------------------------------------------------------- sync logic


def _single_property(session: Session, contact_id: int) -> int | None:
    rows = session.exec(
        select(ContactProperty.property_id).where(ContactProperty.contact_id == contact_id)
    ).all()
    unique = set(rows)
    return unique.pop() if len(unique) == 1 else None


def sync_contact(
    session: Session,
    imap,
    account: MailAccount,
    contact_id: int,
    user_id: int | None,
    *,
    start_date: datetime | None = None,
    default_start: datetime | None = None,
    sent_only: bool = False,
) -> dict:
    """Store header-only interactions for one contact. Returns counters.

    ``sent_only``: the selected mailbox is the Sent folder, so the incremental
    start is the newest message *sent* to the contact."""
    summary = {"found": 0, "new": 0, "duplicates": 0, "unmatched": 0}
    contact_emails = [
        row for row in session.exec(
            select(ContactEmail.email_norm).where(ContactEmail.contact_id == contact_id)
        ).all()
    ]
    if not contact_emails:
        return summary
    wanted = set(contact_emails)
    last = session.exec(
        select(Interaction.occurred_at)
        .where(
            Interaction.contact_id == contact_id,
            Interaction.source == InteractionSource.GMAIL.value,
            *([Interaction.direction == "outgoing"] if sent_only else []),
        )
        .order_by(Interaction.occurred_at.desc())
        .limit(1)
    ).first()
    since = compute_since(last, start_date, default_start)
    property_id = _single_property(session, contact_id)
    uids = search_uids(imap, contact_emails, since)
    summary["found"] = len(uids)
    for start in range(0, len(uids), BATCH):
        fetched = fetch_headers(imap, uids[start : start + BATCH])
        parsed = []
        for item in fetched:
            headers = parse_message_headers(item["headers"], account.username, item["internal_date"])
            if headers["occurred_at"] is None or not (headers["addresses"] & wanted):
                summary["unmatched"] += 1
                continue
            external_id = headers["message_id"] or f"uid:{account.id}:{item['uid']}"
            parsed.append((external_id, headers, item))
        if not parsed:
            continue
        existing = set(
            session.exec(
                select(Interaction.external_id).where(
                    Interaction.contact_id == contact_id,
                    Interaction.source == InteractionSource.GMAIL.value,
                    Interaction.external_id.in_([external for external, _, _ in parsed]),
                )
            ).all()
        )
        for external_id, headers, item in parsed:
            if external_id in existing:
                summary["duplicates"] += 1
                continue
            existing.add(external_id)
            summary["new"] += 1
            session.add(
                Interaction(
                    contact_id=contact_id,
                    property_id=property_id,
                    kind="email",
                    direction=headers["direction"],
                    occurred_at=headers["occurred_at"],
                    subject=headers["subject"],
                    source=InteractionSource.GMAIL.value,
                    external_id=external_id,
                    thread_ref=item["thread"],
                    has_attachments=item["attachments"],
                    mail_account_id=account.id,
                    created_by=user_id,
                )
            )
        session.commit()
    return summary


def _record_error(session: Session, account: MailAccount, exc: BaseException) -> None:
    """Keep a user-safe message on the account (no address, no password)."""
    try:
        account.last_error = friendly_error(exc)[:500]
        account.last_error_at = datetime.now(timezone.utc).replace(tzinfo=None)
        session.add(account)
        session.commit()
    except Exception:  # never hide the original error
        session.rollback()


def contacts_to_sync(session: Session, user_id: int) -> list[int]:
    """The account owner's contacts that have at least one e-mail address."""
    return list(
        session.exec(
            select(Contact.id)
            .join(ContactEmail, ContactEmail.contact_id == Contact.id)
            .where(Contact.user_id == user_id)
            .distinct()
            .order_by(Contact.id)
        ).all()
    )


def sync_all_accounts(session: Session, *, timeout: int, imap_factory=None) -> dict:
    """Synchronize every auto-sync account in turn. A failing account (wrong
    password, network...) is recorded and skipped; the others still run."""
    report = {"accounts": 0, "ok": 0, "failed": 0, "new": 0}
    accounts = session.exec(
        select(MailAccount).where(MailAccount.auto_sync.is_(True)).order_by(MailAccount.id)
    ).all()
    for account in accounts:
        account_id, user_id = account.id, account.user_id
        contact_ids = contacts_to_sync(session, user_id)
        if not contact_ids:
            continue
        report["accounts"] += 1
        try:
            result = run_sync(
                session, account_id, contact_ids, user_id,
                timeout=timeout, imap_factory=imap_factory,
            )
        except Exception as exc:
            report["failed"] += 1
            logger.warning("mail auto-sync: account %s failed (%s)", account_id, type(exc).__name__)
            continue
        report["ok"] += 1
        report["new"] += result["new"]
    return report


_state_lock = threading.Lock()
_run_lock = threading.Lock()
_state: dict = {"running": False, "done": 0, "total": 0, "error": None, "summary": None}


def sync_status() -> dict:
    with _state_lock:
        return dict(_state)


def _update(**values) -> None:
    with _state_lock:
        _state.update(values)


def run_sync(
    session: Session,
    account_id: int,
    contact_ids: list[int],
    user_id: int | None,
    *,
    timeout: int,
    start_date: datetime | None = None,
    imap_factory=None,
) -> dict:
    """Synchronous core (the thread and the tests both call this)."""
    account = session.get(MailAccount, account_id)
    if account is None:
        raise MailError("Compte de messagerie introuvable.")
    total = {"found": 0, "new": 0, "duplicates": 0, "unmatched": 0, "contacts": 0}
    try:
        imap = open_mailbox(account, timeout, imap_factory)
    except BaseException as exc:
        if not isinstance(exc, (KeyboardInterrupt, SystemExit)):
            _record_error(session, account, exc)
        raise
    try:
        # Main folder (All Mail), then the Sent folder: some accounts hide
        # All Mail from IMAP or point to the inbox, which lacks sent mail.
        # Messages seen in both are stored once (Message-ID).
        sent_folder = find_sent_folder(imap)
        passes = [False, True] if sent_folder else [False]
        _update(total=len(contact_ids) * len(passes))
        starts = {}
        for contact_id in contact_ids:
            first = session.exec(
                select(ContactProperty.start_date)
                .where(ContactProperty.contact_id == contact_id, ContactProperty.start_date.is_not(None))
                .order_by(ContactProperty.start_date)
                .limit(1)
            ).first()
            starts[contact_id] = datetime(first.year, first.month, first.day) if first else None
        done = 0
        for sent_only in passes:
            if sent_only:
                status, _ = imap.select(sent_folder, readonly=True)
                if status != "OK":
                    logger.warning("mail sync: sent folder %s could not be opened", sent_folder)
                    break
            for contact_id in contact_ids:
                result = sync_contact(
                    session, imap, account, contact_id, user_id,
                    start_date=start_date, default_start=starts[contact_id], sent_only=sent_only,
                )
                for key in ("found", "new", "duplicates", "unmatched"):
                    total[key] += result[key]
                done += 1
                _update(done=done)
        total["contacts"] = len(contact_ids)
        total["sent_folder"] = bool(sent_folder)
    except BaseException as exc:
        if not isinstance(exc, (KeyboardInterrupt, SystemExit)):
            session.rollback()
            _record_error(session, account, exc)
        raise
    finally:
        close_mailbox(imap)
    account.last_sync_at = datetime.now(timezone.utc).replace(tzinfo=None)
    account.last_error = None
    account.last_error_at = None
    session.add(account)
    session.commit()
    logger.info(
        "mail sync: contacts=%d found=%d new=%d duplicates=%d unmatched=%d",
        total["contacts"], total["found"], total["new"], total["duplicates"], total["unmatched"],
    )
    return total


def start_sync(
    engine,
    account_id: int,
    contact_ids: list[int],
    user_id: int | None,
    *,
    timeout: int,
    start_date: datetime | None = None,
    imap_factory=None,
    wait: bool = False,
) -> bool:
    """Start a background sync; False when one is already running (one at a time)."""
    if not _run_lock.acquire(blocking=False):
        return False
    _update(running=True, done=0, total=len(contact_ids), error=None, summary=None)

    def work() -> None:
        try:
            with Session(engine) as session:
                summary = run_sync(
                    session, account_id, contact_ids, user_id,
                    timeout=timeout, start_date=start_date, imap_factory=imap_factory,
                )
            _update(summary=summary)
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            logger.warning("mail sync failed: %s", type(exc).__name__)
            _update(error=friendly_error(exc))
        finally:
            _update(running=False)
            _run_lock.release()

    thread = threading.Thread(target=work, name="mail-sync", daemon=True)
    thread.start()
    if wait:
        thread.join()
    return True


# ------------------------------------------------------------- auto-sync thread

_auto_stop: threading.Event | None = None
_auto_thread: threading.Thread | None = None


def start_mail_scheduler(engine, config) -> None:
    """Periodic synchronization of every account (off when the interval is 0).
    The first run waits one interval so that startup stays light on the Pi."""
    global _auto_stop, _auto_thread
    interval = int(getattr(config, "mail_sync_interval_min", 0) or 0)
    if interval <= 0:
        return
    if _auto_thread is not None and _auto_thread.is_alive():
        return
    _auto_stop = threading.Event()
    stop = _auto_stop

    def run() -> None:
        while not stop.wait(interval * 60):
            if not _run_lock.acquire(blocking=False):
                continue  # a manual sync is running: try again next time
            try:
                with Session(engine) as session:
                    report = sync_all_accounts(session, timeout=config.mail_timeout_sec)
                logger.info(
                    "mail auto-sync: accounts=%d ok=%d failed=%d new=%d",
                    report["accounts"], report["ok"], report["failed"], report["new"],
                )
            except Exception:  # never crash the thread
                logger.exception("mail auto-sync failed")
            finally:
                _run_lock.release()

    _auto_thread = threading.Thread(target=run, name="mail-auto-sync", daemon=True)
    _auto_thread.start()


def stop_mail_scheduler() -> None:
    global _auto_stop, _auto_thread
    if _auto_stop is not None:
        _auto_stop.set()
    if _auto_thread is not None:
        _auto_thread.join(timeout=2)
    _auto_stop = None
    _auto_thread = None


# ------------------------------------------------------------------ attachments


def _find_message(imap, message_id: str) -> bytes | None:
    quoted = message_id.replace("\\", "\\\\").replace('"', '\\"')
    status, data = imap.uid("SEARCH", "HEADER", "Message-ID", f'"{quoted}"')
    if status != "OK" or not data or not data[0]:
        return None
    return data[0].split()[0]


def _fetch_message(imap, uid: bytes, max_bytes: int) -> email.message.EmailMessage:
    status, data = imap.uid("FETCH", uid, "(RFC822.SIZE)")
    size = re.search(rb"RFC822.SIZE (\d+)", b" ".join(x for x in data if isinstance(x, bytes)))
    if size and int(size.group(1)) > int(max_bytes * 1.4) + 200_000:
        raise MailError("Ce message est trop volumineux pour être importé ici.")
    status, data = imap.uid("FETCH", uid, "(BODY.PEEK[])")
    if status != "OK" or not data or not isinstance(data[0], tuple):
        raise MailError("Message introuvable dans la boîte.")
    return email.message_from_bytes(bytes(data[0][1]), policy=email.policy.default)


def list_attachments(
    imap, message_id: str, max_bytes: int
) -> list[dict]:
    """Names and sizes of a single message's attachments (nothing is stored)."""
    uid = _find_message(imap, message_id)
    if uid is None:
        raise MailError("Message introuvable dans la boîte.")
    message = _fetch_message(imap, uid, max_bytes)
    items = []
    for index, part in enumerate(message.iter_attachments()):
        payload = part.get_content() if part.get_content_maintype() != "message" else b""
        data = payload if isinstance(payload, (bytes, bytearray)) else str(payload).encode()
        items.append(
            {
                "index": index,
                "filename": part.get_filename() or f"piece-jointe-{index + 1}",
                "size": len(data),
                "too_big": len(data) > max_bytes,
            }
        )
    return items


def import_attachments(
    session: Session,
    imap,
    interaction: Interaction,
    message_id: str,
    selection: dict[int, dict],
    *,
    property_id: int,
    user_id: int,
    data_dir: Path,
    library_root: Path,
    max_bytes: int,
    max_upload_bytes: int,
) -> dict:
    """Save the selected attachments (index -> {folder_id, sensitive}) as Documents
    through the library, link them to the interaction, report duplicates."""
    from app.services.documents import upload_document

    uid = _find_message(imap, message_id)
    if uid is None:
        raise MailError("Message introuvable dans la boîte.")
    message = _fetch_message(imap, uid, max_bytes)
    report = {"imported": [], "duplicates": [], "skipped": []}
    for index, part in enumerate(message.iter_attachments()):
        if index not in selection:
            continue
        options = selection[index]
        filename = part.get_filename() or f"piece-jointe-{index + 1}"
        payload = part.get_content() if part.get_content_maintype() != "message" else b""
        data = payload if isinstance(payload, (bytes, bytearray)) else str(payload).encode()
        if len(data) > max_bytes:
            report["skipped"].append(filename)
            continue
        document, status = upload_document(
            session,
            property_id,
            user_id,
            filename,
            io.BytesIO(bytes(data)),
            data_dir,
            max_upload_bytes,
            options.get("folder_id"),
            library_root=library_root,
        )
        if document is None:
            report["duplicates"].append(f"{filename} ({status})")
            continue
        if options.get("sensitive"):
            document.is_sensitive = True
            session.add(document)
        session.add(InteractionDocument(interaction_id=interaction.id, document_id=document.id))
        session.commit()
        report["imported"].append(filename)
    return report
