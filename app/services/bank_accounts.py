"""The user's bank accounts (« Mes comptes bancaires »): several per user, each with its IBAN, BIC,
holder and, if given, the RIB document of the bank (PDF or image).

They are offered wherever an e-mail asks for a payment or prepares one — the proposal to a
candidate, the lease's draft and dossier, the annexes after signing, the rent revision, the
charges regularisation — : the details are written in the e-mail (« Coordonnées bancaires ») and
the RIB document is attached. The account marked « par défaut » is chosen first, and is the one
given in the rent notices and reminders sent by e-mail.
"""

from __future__ import annotations

import re

from sqlmodel import Session, select

from app.models import BankAccount, User

MAX_ACCOUNTS = 10
MAX_DOC = 5 * 1024 * 1024
DOC_TYPES = {b"%PDF": ("application/pdf", ".pdf"), b"\x89PNG": ("image/png", ".png"),
             b"\xff\xd8\xff": ("image/jpeg", ".jpg")}
_BIC = re.compile(r"^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$")


def clean_iban(raw: str) -> str:
    return re.sub(r"[\s\-.]", "", str(raw or "")).upper()


def valid_iban(iban: str) -> bool:
    """ISO 13616: two letters, two check digits, up to 30 characters, modulo 97 equals 1."""
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", iban):
        return False
    moved = iban[4:] + iban[:4]
    digits = "".join(str(int(char, 36)) for char in moved)
    return int(digits) % 97 == 1


def spaced(iban: str) -> str:
    """« FR76 3000 6000 0112 3456 7890 189 »."""
    return " ".join(iban[index:index + 4] for index in range(0, len(iban), 4))


def masked(iban: str) -> str:
    """For lists: « FR76 •••• 0189 »."""
    return f"{iban[:4]} •••• {iban[-4:]}" if len(iban) > 8 else iban


def accounts(session: Session, user_id: int) -> list[BankAccount]:
    return list(session.exec(select(BankAccount).where(BankAccount.user_id == user_id)
                             .order_by(BankAccount.is_default.desc(), BankAccount.label, BankAccount.id)).all())


def default(session: Session, user_id: int) -> BankAccount | None:
    return next((account for account in accounts(session, user_id) if account.is_default), None)


def get(session: Session, user_id: int, account_id) -> BankAccount | None:
    """The user's account ``account_id`` (a form value), or None for « none » or another user's."""
    if not str(account_id or "").isdigit():
        return None
    account = session.get(BankAccount, int(account_id))
    return account if account is not None and account.user_id == user_id else None


def _doc_type(raw: bytes) -> tuple[str, str]:
    for magic, kind in DOC_TYPES.items():
        if raw.startswith(magic):
            return kind
    raise ValueError("Le RIB doit être un PDF, une image PNG ou JPEG.")


def save(session: Session, user: User, form, upload: tuple[str, bytes] | None = None,
         account: BankAccount | None = None) -> BankAccount:
    """Creates or updates an account from the form (``label``, ``holder``, ``iban``, ``bic``,
    ``bank``, ``is_default``) and the RIB document uploaded (file name, bytes), if any."""
    label = " ".join(str(form.get("label", "")).split())[:80]
    holder = " ".join(str(form.get("holder", "")).split())[:150]
    iban = clean_iban(form.get("iban", ""))
    bic = clean_iban(form.get("bic", "")) or None
    bank = " ".join(str(form.get("bank", "")).split())[:120] or None
    if not holder:
        raise ValueError("Indiquez le titulaire du compte.")
    if not valid_iban(iban):
        raise ValueError("IBAN invalide : vérifiez les chiffres (la clé de contrôle ne correspond pas).")
    if bic and not _BIC.match(bic):
        raise ValueError("BIC invalide : 8 ou 11 lettres et chiffres.")
    if account is None:
        if len(accounts(session, user.id)) >= MAX_ACCOUNTS:
            raise ValueError(f"{MAX_ACCOUNTS} comptes au plus.")
        account = BankAccount(user_id=user.id, label="", holder="", iban="")
    if upload and upload[1]:
        if len(upload[1]) > MAX_DOC:
            raise ValueError("Le RIB dépasse 5 Mo.")
        mime, extension = _doc_type(upload[1])
        name = re.sub(r"[^\w.\- ]+", "", upload[0] or "").strip() or f"RIB{extension}"
        account.doc, account.doc_mime = upload[1], mime
        account.doc_name = name if name.lower().endswith(extension) else name.rsplit(".", 1)[0] + extension
    account.label = label or bank or f"Compte {masked(iban)}"
    account.holder, account.iban, account.bic, account.bank = holder, iban, bic, bank
    account.is_default = bool(form.get("is_default"))
    others = [other for other in accounts(session, user.id) if other.id != account.id]
    if account.is_default:
        for other in others:
            if other.is_default:
                other.is_default = False
                session.add(other)
    elif not any(other.is_default for other in others):
        account.is_default = True  # one account is always the default
    session.add(account)
    session.commit()
    session.refresh(account)
    return account


def remove_doc(session: Session, account: BankAccount) -> None:
    account.doc = account.doc_name = account.doc_mime = None
    session.add(account)
    session.commit()


def delete(session: Session, account: BankAccount) -> None:
    user_id, was_default = account.user_id, account.is_default
    session.delete(account)
    session.commit()
    if was_default:
        rest = accounts(session, user_id)
        if rest:
            rest[0].is_default = True
            session.add(rest[0])
            session.commit()


def details(account: BankAccount) -> str:
    """The lines written in an e-mail."""
    lines = ["Coordonnées bancaires pour vos règlements :", f"Titulaire : {account.holder}",
             f"IBAN : {spaced(account.iban)}"]
    if account.bic:
        lines.append(f"BIC : {account.bic}")
    if account.bank:
        lines.append(f"Banque : {account.bank}")
    if account.doc:
        lines.append("Le RIB de la banque est joint à ce message.")
    return "\n".join(lines)


def attachment(account: BankAccount | None) -> list[tuple[str, bytes]]:
    if account is None or not account.doc:
        return []
    return [(account.doc_name or "RIB.pdf", account.doc)]


def add_to_mail(body: str, attachments: list, account: BankAccount | None, before: str | None = None) -> tuple[str, list]:
    """The e-mail with the account's details (before the closing ``before``, if found in the
    body, else at the end) and its RIB document attached."""
    if account is None:
        return body, list(attachments)
    block = details(account)
    if before and before in body:
        index = body.rindex(before)
        body = body[:index].rstrip() + "\n\n" + block + "\n\n" + body[index:]
    else:
        body = body.rstrip() + "\n\n" + block
    return body, [*attachments, *attachment(account)]
