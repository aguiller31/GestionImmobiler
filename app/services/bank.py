"""Bank reconciliation: read a bank statement (CSV or OFX exported from the bank's website),
suggest which tenant and month each credit pays, and record the confirmed ones as rent received.

Nothing is stored but the credits that were recorded (``bank_transactions``), so importing the
same statement again never records a payment twice.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from dataclasses import dataclass, field
from datetime import date

from sqlmodel import Session, select

from app.models import BankTransaction, MemberRole, Property, PropertyMember, Tenant
from app.services import rent as rent_svc
from app.services.properties import list_user_properties
from app.services.tenancy import is_tenant_current
from app.services.text import normalize

MAX_LINES = 5000


@dataclass
class Credit:
    booked_on: date
    amount_cents: int
    label: str
    fingerprint: str = ""
    recorded: bool = False
    tenant_id: int | None = None
    month: str = ""
    reasons: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ parsing


def _amount(raw: str) -> int | None:
    text = (raw or "").strip().replace(" ", "").replace(" ", "").replace("€", "").replace("EUR", "")
    if not text:
        return None
    negative = text.startswith("-") or (text.startswith("(") and text.endswith(")"))
    text = text.strip("-+()")
    if "," in text and "." in text:  # 1.234,56 or 1,234.56
        text = text.replace(".", "").replace(",", ".") if text.rfind(",") > text.rfind(".") else text.replace(",", "")
    else:
        text = text.replace(",", ".")
    try:
        cents = round(float(text) * 100)  # parsing only; amounts are kept in cents
    except ValueError:
        return None
    return -cents if negative else cents


def _date(raw: str) -> date | None:
    text = (raw or "").strip()[:10]
    for pattern, order in ((r"(\d{2})[/.-](\d{2})[/.-](\d{4})", "dmy"), (r"(\d{4})-(\d{2})-(\d{2})", "ymd"),
                           (r"(\d{4})(\d{2})(\d{2})", "ymd"), (r"(\d{2})[/.-](\d{2})[/.-](\d{2})\b", "dmy2")):
        match = re.match(pattern, text)
        if match:
            a, b, c = (int(part) for part in match.groups())
            try:
                if order == "ymd":
                    return date(a, b, c)
                return date(c + 2000 if order == "dmy2" else c, b, a)
            except ValueError:
                return None
    return None


def _fingerprint(booked_on: date, amount: int, label: str, occurrence: int) -> str:
    raw = f"{booked_on.isoformat()}|{amount}|{normalize(label)}|{occurrence}"
    return hashlib.sha256(raw.encode()).hexdigest()


def _column(headers: list[str], *names: str) -> int | None:
    folded = [normalize(header) for header in headers]
    for name in names:
        for index, header in enumerate(folded):
            if header == name or header.startswith(name):
                return index
    return None


def parse_csv(text: str) -> list[Credit]:
    sample = text[:4096]
    delimiter = ";" if sample.count(";") >= sample.count(",") else ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    header_index = next(
        (i for i, row in enumerate(rows[:30]) if any("date" in normalize(cell) for cell in row)
         and any(key in normalize(" ".join(row)) for key in ("montant", "credit", "amount"))),
        None,
    )
    if header_index is None:
        raise ValueError("Colonnes introuvables : le fichier doit avoir une ligne d’en-tête avec Date, Libellé et Montant (ou Crédit).")
    headers = rows[header_index]
    date_col = _column(headers, "date operation", "date de l'operation", "date comptable", "date")
    label_col = _column(headers, "libelle", "label", "description", "intitule", "detail")
    amount_col = _column(headers, "montant", "amount")
    credit_col = _column(headers, "credit")
    if date_col is None or (amount_col is None and credit_col is None):
        raise ValueError("Colonnes introuvables : Date et Montant (ou Crédit) sont nécessaires.")
    lines = []
    for row in rows[header_index + 1:header_index + 1 + MAX_LINES]:
        if len(row) <= date_col:
            continue
        booked_on = _date(row[date_col])
        column = credit_col if credit_col is not None and credit_col < len(row) and row[credit_col].strip() else amount_col
        amount = _amount(row[column]) if column is not None and column < len(row) else None
        label = row[label_col].strip() if label_col is not None and label_col < len(row) else ""
        if booked_on and amount:
            lines.append((booked_on, amount, label))
    return _credits(lines)


def parse_ofx(text: str) -> list[Credit]:
    lines = []
    for block in re.findall(r"<STMTTRN>(.*?)(?:</STMTTRN>|(?=<STMTTRN>)|</BANKTRANLIST>)", text, re.S | re.I)[:MAX_LINES]:
        def tag(name):
            match = re.search(rf"<{name}>([^<\r\n]*)", block, re.I)
            return match.group(1).strip() if match else ""
        booked_on, amount = _date(tag("DTPOSTED")), _amount(tag("TRNAMT"))
        label = " ".join(part for part in (tag("NAME"), tag("MEMO")) if part)
        if booked_on and amount:
            lines.append((booked_on, amount, label))
    if not lines and "<OFX>" not in text.upper():
        raise ValueError("Fichier OFX illisible.")
    return _credits(lines)


def _credits(lines: list[tuple[date, int, str]]) -> list[Credit]:
    seen: dict[tuple, int] = {}
    credits = []
    for booked_on, amount, label in lines:
        key = (booked_on, amount, normalize(label))
        seen[key] = seen.get(key, 0) + 1  # same day, amount and label twice: two credits
        if amount > 0:
            credits.append(Credit(booked_on, amount, label[:300], _fingerprint(booked_on, amount, label, seen[key])))
    return credits


def parse(filename: str, data: bytes) -> list[Credit]:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if filename.lower().endswith((".ofx", ".qfx")) or "<OFX>" in text[:2000].upper() or "OFXHEADER" in text[:200]:
        return parse_ofx(text)
    return parse_csv(text)


# ----------------------------------------------------------------- matching


def tenants_for(session: Session, user_id: int) -> list[tuple[Tenant, Property]]:
    """Tracked leases of the properties the user may change (not « Lecture seule »)."""
    editable = set(session.exec(select(PropertyMember.property_id).where(
        PropertyMember.user_id == user_id, PropertyMember.role != MemberRole.VIEWER
    )).all())
    properties = {item.id: item for item in list_user_properties(session, user_id) if item.id in editable}
    if not properties:
        return []
    tenants = session.exec(
        select(Tenant).where(Tenant.property_id.in_(list(properties)), Tenant.rent_due_day.is_not(None))
    ).all()
    return [(tenant, properties[tenant.property_id]) for tenant in tenants]


def _month_for(booked_on: date) -> str:
    """Rent paid at the end of a month is usually next month's."""
    if booked_on.day >= 25:
        year, month = (booked_on.year + 1, 1) if booked_on.month == 12 else (booked_on.year, booked_on.month + 1)
        return f"{year:04d}-{month:02d}"
    return f"{booked_on.year:04d}-{booked_on.month:02d}"


def suggest(session: Session, user_id: int, credits: list[Credit]) -> list[Credit]:
    candidates = [(tenant, prop) for tenant, prop in tenants_for(session, user_id)]
    recorded = set(session.exec(
        select(BankTransaction.fingerprint).where(
            BankTransaction.user_id == user_id,
            BankTransaction.fingerprint.in_([credit.fingerprint for credit in credits]),
        )
    ).all()) if credits else set()
    for credit in credits:
        credit.recorded = credit.fingerprint in recorded
        label = normalize(credit.label)
        best, best_score = None, 0
        for tenant, prop in candidates:
            if not is_tenant_current(tenant, credit.booked_on):
                continue
            score, reasons = 0, []
            if credit.amount_cents == tenant.rent_cents + tenant.charges_cents:
                score, reasons = score + 2, reasons + ["montant du loyer"]
            elif tenant.rent_due_day and credit.amount_cents == rent_svc.total_due(
                    None, tenant, rent_svc.month_key(tenant.lease_start)):
                score, reasons = score + 2, reasons + ["premier loyer et dépôt de garantie"]
            words = [word for word in normalize(tenant.name).split() if len(word) >= 3]
            if words and any(word in label for word in words):
                score, reasons = score + 3, reasons + ["nom du locataire"]
            if score > best_score:
                best, best_score, credit.reasons = tenant, score, reasons
        credit.tenant_id = best.id if best and best_score >= 2 else None
        credit.month = (rent_svc.month_key(best.lease_start)
                        if credit.tenant_id and "premier loyer et dépôt de garantie" in credit.reasons
                        else _month_for(credit.booked_on))
    return credits


def record(session: Session, user_id: int, items: list[dict]) -> tuple[int, list[str]]:
    """Record confirmed credits: ``{fingerprint, booked_on, amount_cents, label, tenant_id, month}``."""
    allowed = {tenant.id: tenant for tenant, _ in tenants_for(session, user_id)}
    done, errors = 0, []
    for item in items:
        tenant = allowed.get(item["tenant_id"])
        if tenant is None:
            errors.append(f"{item['label'] or 'Virement'} : locataire introuvable.")
            continue
        exists = session.exec(select(BankTransaction.id).where(
            BankTransaction.user_id == user_id, BankTransaction.fingerprint == item["fingerprint"]
        )).first()
        if exists:
            continue
        try:
            rent_svc.set_received(session, tenant, item["month"], item["amount_cents"], user_id, add=True)
        except ValueError as exc:
            errors.append(f"{tenant.name} ({item['month']}) : {exc}")
            continue
        session.add(BankTransaction(
            user_id=user_id, fingerprint=item["fingerprint"], booked_on=item["booked_on"],
            amount_cents=item["amount_cents"], label=item["label"][:300], tenant_id=tenant.id, month=item["month"],
        ))
        session.commit()
        done += 1
    return done, errors
