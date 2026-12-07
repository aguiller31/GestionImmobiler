"""FEC export (fichier des écritures comptables, article A47 A-1 du livre des procédures
fiscales) of one year: every rent received and every expense as a balanced entry, for an
accountant or an accounting program (LMNP au réel, SCI à l'IS…).

Format: one line per debit or credit, 18 tab-separated columns, dates as YYYYMMDD, amounts with a
decimal comma. Rents go to journal VE (512000 Banque / 706000 Loyers and 708300 charges
refacturées), short stays the same way, expenses to journal AC (expense account / 512000).
"""

from __future__ import annotations

from datetime import date

from sqlmodel import Session, select

from app.models import Booking, Expense, ExpenseCategory, Property, RentPayment, Tenant
from app.services.rent import paid_amounts, parse_month

COLUMNS = ["JournalCode", "JournalLib", "EcritureNum", "EcritureDate", "CompteNum", "CompteLib", "CompAuxNum",
           "CompAuxLib", "PieceRef", "PieceDate", "EcritureLib", "Debit", "Credit", "EcritureLet", "DateLet",
           "ValidDate", "Montantdevise", "Idevise"]
BANK = ("512000", "Banque")
RENT = ("706000", "Loyers")
CHARGES = ("708300", "Charges locatives refacturées")
EXPENSE_ACCOUNTS = {
    ExpenseCategory.WORKS: ("615000", "Entretien et réparations"),
    ExpenseCategory.CONDO_FEES: ("614000", "Charges de copropriété"),
    ExpenseCategory.PROPERTY_TAX: ("635120", "Taxes foncières"),
    ExpenseCategory.INSURANCE: ("616000", "Primes d’assurance"),
    ExpenseCategory.UTILITIES: ("606100", "Fournitures non stockables (eau, énergie)"),
    ExpenseCategory.LOAN_INTEREST: ("661100", "Intérêts des emprunts"),
    ExpenseCategory.MANAGEMENT: ("622600", "Honoraires de gestion"),
    ExpenseCategory.OTHER: ("628000", "Charges diverses"),
}


def _amount(cents: int) -> str:
    return f"{cents // 100},{cents % 100:02d}" if cents else "0,00"


def _clean(text: str) -> str:
    return " ".join(str(text).replace("\t", " ").split())[:200]


def entries(session: Session, properties: list[Property], year: int) -> list[dict]:
    """Balanced entries of the year, by date: {journal, date, ref, label, lines: [(account, debit, credit)]}."""
    ids = [item.id for item in properties]
    names = {item.id: item.name for item in properties}
    if not ids:
        return []
    found: list[dict] = []
    rows = session.exec(
        select(RentPayment, Tenant).join(Tenant, Tenant.id == RentPayment.tenant_id).where(
            Tenant.property_id.in_(ids), (RentPayment.is_paid.is_(True)) | (RentPayment.received_cents > 0),
            RentPayment.month >= f"{year:04d}-01", RentPayment.month <= f"{year:04d}-12")
    ).all()
    for payment, tenant in rows:
        rent, charges = paid_amounts(payment, tenant)
        if not rent and not charges:
            continue
        first = parse_month(payment.month)
        day = payment.paid_at.date() if payment.paid_at and payment.paid_at.year == year else first.replace(
            day=min(tenant.rent_due_day or 1, 28))
        lines = [(BANK, rent + charges, 0), (RENT, 0, rent)]
        if charges:
            lines.append((CHARGES, 0, charges))
        found.append({"journal": ("VE", "Loyers"), "date": day, "ref": f"Q{payment.month}-{tenant.id}",
                      "label": f"Loyer {payment.month} {tenant.name} — {names[tenant.property_id]}", "lines": lines,
                      "aux": (f"L{tenant.id}", tenant.name)})
    for booking in session.exec(select(Booking).where(
            Booking.property_id.in_(ids), Booking.check_in >= date(year, 1, 1), Booking.check_in < date(year + 1, 1, 1))).all():
        fees = booking.fees_cents or 0
        lines = [(BANK, booking.amount_cents - fees, 0), (RENT, 0, booking.amount_cents)]
        if fees:
            lines.insert(1, (("622000", "Commissions des plateformes"), fees, 0))
        found.append({"journal": ("VE", "Loyers"), "date": booking.check_in, "ref": f"S{booking.id}",
                      "label": f"Séjour {booking.guest} ({booking.platform}) — {names[booking.property_id]}",
                      "lines": lines, "aux": None})
    for expense in session.exec(select(Expense).where(
            Expense.property_id.in_(ids), Expense.spent_on >= date(year, 1, 1), Expense.spent_on <= date(year, 12, 31))).all():
        account = EXPENSE_ACCOUNTS.get(expense.category, EXPENSE_ACCOUNTS[ExpenseCategory.OTHER])
        found.append({"journal": ("AC", "Achats"), "date": expense.spent_on, "ref": f"D{expense.id}",
                      "label": f"{expense.label} — {names[expense.property_id]}",
                      "lines": [(account, expense.amount_cents, 0), (BANK, 0, expense.amount_cents)],
                      "aux": (f"F{expense.id}", expense.company) if expense.company else None})
    found.sort(key=lambda entry: (entry["date"], entry["journal"][0], entry["ref"]))
    return found


def export(session: Session, properties: list[Property], year: int) -> str:
    out = ["\t".join(COLUMNS)]
    valid = date.today().strftime("%Y%m%d")
    for number, entry in enumerate(entries(session, properties, year), start=1):
        day = entry["date"].strftime("%Y%m%d")
        for (account, label), debit, credit in entry["lines"]:
            aux_num, aux_label = entry["aux"] if entry["aux"] and account in ("706000", "708300", "615000", "614000",
                                                                              "616000", "622600", "628000") else ("", "")
            out.append("\t".join([
                entry["journal"][0], entry["journal"][1], f"{entry['journal'][0]}{number:06d}", day, account,
                _clean(label), aux_num, _clean(aux_label or ""), entry["ref"], day, _clean(entry["label"]),
                _amount(debit), _amount(credit), "", "", valid, "", "",
            ]))
    return "\r\n".join(out) + "\r\n"
