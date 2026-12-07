"""Sending e-mails (SMTP) with the user's own mail account: the same address and app password
as the mail import, so nothing else to configure. Gmail: smtp.gmail.com, port 465.

Each user sends from their own address; replies arrive in their mailbox as usual.
"""

from __future__ import annotations

import mimetypes
import smtplib
import ssl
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


def send(account: MailAccount, message: EmailMessage, timeout: int = 30, smtp_factory=None) -> None:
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
