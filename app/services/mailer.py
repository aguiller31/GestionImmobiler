"""Sending e-mails (SMTP) with the user's own mail account: the same address and app password
as the mail import, so nothing else to configure. Gmail: smtp.gmail.com, port 465.

Each user sends from their own address; replies arrive in their mailbox as usual. A message can
also be saved as a draft in that mailbox (IMAP APPEND to the drafts folder), to be checked there.
"""

from __future__ import annotations

import imaplib
import mimetypes
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from sqlmodel import Session, select

from app.models import MailAccount, User
from app.services.mail_imap import account_password

MAX_ATTACHMENTS_MB = 20


def smtp_server(account: MailAccount) -> tuple[str, int]:
    """``smtp_host`` ("host" or "host:port"), else the IMAP host with « imap. » → « smtp. »."""
    raw = (account.smtp_host or "").strip()
    if not raw:
        imap = (account.imap_host or "imap.gmail.com").strip()
        raw = "smtp." + imap[5:] if imap.startswith("imap.") else imap
    host, _, port = raw.partition(":")
    return host, int(port) if port.isdigit() else 465


def validate_smtp_host(raw: str) -> str | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    host, _, port = raw.partition(":")
    if not host or " " in host or len(raw) > 255 or (port and not (port.isdigit() and 0 < int(port) < 65536)):
        raise ValueError("Serveur d’envoi invalide (ex. smtp.gmail.com ou smtp.exemple.fr:587).")
    return raw


def user_account(session: Session, user_id: int) -> MailAccount | None:
    """The account a user sends with: their first mail account."""
    return session.exec(select(MailAccount).where(MailAccount.user_id == user_id).order_by(MailAccount.id)).first()


def build_message(
    account: MailAccount,
    sender_name: str | None,
    to: list[str],
    subject: str,
    body: str,
    attachments: list[tuple[str, bytes]] = (),
    cc: list[str] = (),
) -> EmailMessage:
    message = EmailMessage()
    message["From"] = formataddr((sender_name or "", account.username))
    message["To"] = ", ".join(to)
    if cc:
        message["Cc"] = ", ".join(cc)
    message["Subject"] = subject
    message["Message-ID"] = make_msgid(domain=account.username.rpartition("@")[2] or None)
    message.set_content(body)
    total = 0
    for name, data in attachments:
        total += len(data)
        if total > MAX_ATTACHMENTS_MB * 1024 * 1024:
            raise ValueError(f"Pièces jointes trop lourdes (plus de {MAX_ATTACHMENTS_MB} Mo).")
        kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
        maintype, _, subtype = kind.partition("/")
        message.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    return message


def _refuse_in_demo() -> None:
    from app.services import demo

    if demo.active():
        raise ValueError(demo.OFFLINE)


def send(account: MailAccount, message: EmailMessage, timeout: int = 30, smtp_factory=None) -> None:
    _refuse_in_demo()
    password = account_password(account)
    if not password:
        raise ValueError("Mot de passe d’application manquant pour ce compte.")
    host, port = smtp_server(account)
    context = ssl.create_default_context()
    try:
        if smtp_factory is not None:
            smtp = smtp_factory(host, port)
        elif port == 465:
            smtp = smtplib.SMTP_SSL(host, port, timeout=timeout, context=context)
        else:
            smtp = smtplib.SMTP(host, port, timeout=timeout)
            smtp.starttls(context=context)
        with smtp:
            smtp.login(account.username, password)
            smtp.send_message(message)
    except smtplib.SMTPAuthenticationError as exc:
        raise ValueError("Envoi refusé : adresse ou mot de passe d’application incorrect.") from exc
    except smtplib.SMTPRecipientsRefused as exc:
        raise ValueError("Adresse du destinataire refusée.") from exc
    except (smtplib.SMTPException, OSError) as exc:
        raise ValueError(f"Envoi impossible ({host}:{port}) : vérifiez la connexion et le serveur d’envoi.") from exc


def send_as_user(
    session: Session,
    user: User,
    to: list[str],
    subject: str,
    body: str,
    attachments: list[tuple[str, bytes]] = (),
    timeout: int = 30,
    smtp_factory=None,
) -> EmailMessage:
    _refuse_in_demo()
    account = user_account(session, user.id)
    if account is None:
        raise ValueError("Ajoutez d’abord votre compte e-mail dans « Mes réglages » pour envoyer des e-mails.")
    to = [address.strip() for address in to if address and "@" in address]
    if not to:
        raise ValueError("Aucune adresse e-mail pour ce destinataire.")
    from app.services.identity import display_name

    message = build_message(account, display_name(user), to, subject, body, attachments)
    send(account, message, timeout, smtp_factory)
    return message


def save_draft(account: MailAccount, message: EmailMessage, timeout: int = 30, imap_factory=None) -> None:
    """Store the message in the account's drafts (IMAP APPEND), to be checked and sent from the
    mailbox. The only write the application makes over IMAP; the folder is the one flagged
    \\Drafts (« [Gmail]/Brouillons »), else « Drafts »."""
    _refuse_in_demo()
    from app.services.mail_imap import close_mailbox, find_special_folder

    password = account_password(account)
    if not password:
        raise ValueError("Mot de passe d’application manquant pour ce compte.")
    try:
        if imap_factory is not None:
            imap = imap_factory(account.imap_host, timeout)
        else:
            imap = imaplib.IMAP4_SSL(account.imap_host, 993, ssl_context=ssl.create_default_context(), timeout=timeout)
    except OSError as exc:
        raise ValueError(f"Connexion impossible à {account.imap_host} : vérifiez la connexion.") from exc
    try:
        imap.login(account.username, password)
        folder = find_special_folder(imap, b"\\drafts") or "Drafts"
        status, _ = imap.append(folder, "(\\Draft \\Seen)", imaplib.Time2Internaldate(time.time()), message.as_bytes())
        if status != "OK":
            raise ValueError("Le brouillon n’a pas pu être enregistré dans la boîte e-mail.")
    except imaplib.IMAP4.error as exc:
        raise ValueError("Brouillon refusé : adresse ou mot de passe d’application incorrect.") from exc
    except OSError as exc:
        raise ValueError("Brouillon impossible : la connexion à la boîte e-mail a échoué.") from exc
    finally:
        close_mailbox(imap)


def drafts_url(account: MailAccount) -> str | None:
    """Gmail's drafts folder for this account, or None for another provider."""
    host = (account.imap_host or "").lower()
    if "gmail" in host or "googlemail" in host or account.username.lower().endswith(("@gmail.com", "@googlemail.com")):
        from urllib.parse import quote

        return f"https://mail.google.com/mail/?authuser={quote(account.username)}#drafts"
    return None


def save_draft_as_user(
    session: Session, user: User, to: list[str], subject: str, body: str,
    attachments: list[tuple[str, bytes]] = (), timeout: int = 30, imap_factory=None,
) -> str | None:
    """Save a draft in the user's mailbox; returns the link to Gmail's drafts, if Gmail."""
    _refuse_in_demo()
    account = user_account(session, user.id)
    if account is None:
        raise ValueError("Ajoutez d’abord votre compte e-mail dans « Mes réglages » pour préparer un e-mail.")
    from app.services.identity import display_name

    message = build_message(account, display_name(user), [address for address in to if address], subject, body, attachments)
    if not to:
        del message["To"]
    save_draft(account, message, timeout, imap_factory)
    return drafts_url(account)
