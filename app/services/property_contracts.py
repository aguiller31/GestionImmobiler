"""Insurances and utility subscriptions of a property (« Assurances et abonnements »).

Each contract keeps what is needed on the day something happens: insurer or supplier, contract
number, phone, customer area, cover and excess or meter numbers, cost, yearly due date and a
document of the property. Subscriptions taken only while the property is empty (electricity
between two tenants…) are flagged, and a payment can be recorded as an expense of the property.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlmodel import Session, select

from app.models import INVOICE_CATEGORIES, Document, Expense, ExpenseCategory, PropertyContract
from app.services.charges import parse_amount

KINDS = {
    "pno": "Assurance propriétaire non occupant (PNO)",
    "gli": "Assurance loyers impayés (GLI)",
    "home": "Assurance habitation",
    "condo": "Assurance de l’immeuble (copropriété)",
    "electricity": "Électricité",
    "gas": "Gaz",
    "water": "Eau",
    "internet": "Internet / téléphone",
    "boiler": "Contrat chaudière / énergie",
    "other": "Autre",
}
INSURANCES = ("pno", "gli", "home", "condo")
PERIODS = {"month": "par mois", "year": "par an"}
PAYERS = {"landlord": "Moi (bailleur)", "tenant": "Le locataire"}
KEY_INFO_HINTS = {
    "pno": "ex. garanties (dégât des eaux, incendie, responsabilité civile), franchise, n° à appeler en cas de sinistre",
    "gli": "ex. plafond, carence, franchise, pièces exigées du locataire",
    "home": "ex. garanties, franchise, assistance",
    "condo": "ex. assureur de l’immeuble, n° de police, syndic à prévenir",
    "electricity": "ex. PDL (point de livraison), puissance, option tarifaire",
    "gas": "ex. PCE (point de comptage), tarif",
    "water": "ex. n° de compteur, n° client",
    "internet": "ex. identifiant, box, n° de ligne",
}
RENEWAL_NOTICE_DAYS = 60


def _day(form, key: str) -> date | None:
    raw = str(form.get(key, "")).strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError("Date invalide.") from exc


def _text(form, key: str, limit: int) -> str | None:
    return str(form.get(key, "")).strip()[:limit] or None


def parse_form(session: Session, property_id: int, form) -> dict:
    kind = str(form.get("kind", ""))
    if kind not in KINDS:
        raise ValueError("Choisissez le type de contrat.")
    provider = _text(form, "provider", 150)
    if not provider:
        raise ValueError("Indiquez l’assureur ou le fournisseur.")
    period = str(form.get("cost_period", "month"))
    payer = str(form.get("paid_by", "landlord"))
    if period not in PERIODS or payer not in PAYERS:
        raise ValueError("Valeur inconnue.")
    raw_cost = str(form.get("cost", "")).strip()
    website = _text(form, "website", 300)
    if website and not website.startswith(("https://", "http://")):
        website = "https://" + website
    start_on, end_on = _day(form, "start_on"), _day(form, "end_on")
    if start_on and end_on and end_on < start_on:
        raise ValueError("La fin du contrat doit suivre son début.")
    raw_document = str(form.get("document_id", "")).strip()
    document_id = int(raw_document) if raw_document.isdigit() else None
    if document_id is not None:
        document = session.get(Document, document_id)
        if document is None or document.property_id != property_id or document.trashed_at is not None:
            raise ValueError("Document inconnu.")
    return {
        "kind": kind, "provider": provider, "contract_number": _text(form, "contract_number", 100),
        "start_on": start_on, "renewal_on": _day(form, "renewal_on"), "end_on": end_on,
        "cost_cents": parse_amount(raw_cost, "coût") if raw_cost else None, "cost_period": period,
        "paid_by": payer, "vacancy_only": form.get("vacancy_only") == "on",
        "phone": _text(form, "phone", 50), "website": website, "key_info": _text(form, "key_info", 2000),
        "document_id": document_id,
    }


def add(session: Session, property_id: int, values: dict) -> PropertyContract:
    contract = PropertyContract(property_id=property_id, **values)
    session.add(contract)
    session.commit()
    session.refresh(contract)
    return contract


def update(session: Session, contract: PropertyContract, values: dict) -> PropertyContract:
    for key, value in values.items():
        setattr(contract, key, value)
    session.add(contract)
    session.commit()
    return contract


def get(session: Session, property_id: int, contract_id: int) -> PropertyContract:
    contract = session.get(PropertyContract, contract_id)
    if contract is None or contract.property_id != property_id:
        raise LookupError("Contrat introuvable.")
    return contract


def delete(session: Session, contract: PropertyContract) -> None:
    session.delete(contract)
    session.commit()


def is_active(contract: PropertyContract, today: date | None = None) -> bool:
    today = today or date.today()
    return contract.end_on is None or contract.end_on >= today


def yearly_cost(contract: PropertyContract) -> int:
    if not contract.cost_cents or contract.paid_by != "landlord":
        return 0
    return contract.cost_cents * (12 if contract.cost_period == "month" else 1)


def next_renewal(contract: PropertyContract, today: date | None = None) -> date | None:
    """The coming yearly due date (the stored one, moved to this year or the next)."""
    if contract.renewal_on is None or not is_active(contract, today):
        return None
    today = today or date.today()
    day = contract.renewal_on
    while day < today:
        try:
            day = day.replace(year=day.year + 1)
        except ValueError:  # 29 February
            day = day.replace(year=day.year + 1, day=28)
    return day


def list_for(session: Session, property_id: int, today: date | None = None) -> list[PropertyContract]:
    rows = session.exec(select(PropertyContract).where(PropertyContract.property_id == property_id)).all()
    order = list(KINDS)
    return sorted(rows, key=lambda row: (not is_active(row, today), order.index(row.kind) if row.kind in order else 99, row.id))


def summary(contracts: list[PropertyContract], vacant: bool, today: date | None = None) -> dict:
    active = [row for row in contracts if is_active(row, today)]
    kinds = {row.kind for row in active}
    return {
        "yearly_cost_cents": sum(yearly_cost(row) for row in active),
        "no_pno": "pno" not in kinds,
        # Empty property: subscriptions in the landlord's name to keep power and water on.
        "vacancy": [row for row in active if row.vacancy_only] if vacant else [],
        # Let property: subscriptions taken for the vacancy, to close or transfer.
        "to_close": [row for row in active if row.vacancy_only] if not vacant else [],
    }


def record_payment(session: Session, contract: PropertyContract, form, user_id: int | None) -> Expense:
    """A payment of this contract, as an expense of the property (for the yearly summary)."""
    raw = str(form.get("amount", "")).strip()
    amount = parse_amount(raw, "montant") if raw else contract.cost_cents
    if not amount:
        raise ValueError("Indiquez le montant payé.")
    paid_on = _day(form, "paid_on") or date.today()
    raw_invoice = str(form.get("invoice_id", "")).strip()
    invoice_id = check_invoice(session, contract.property_id, int(raw_invoice)) if raw_invoice.isdigit() else None
    category = ExpenseCategory.INSURANCE if contract.kind in INSURANCES else ExpenseCategory.OTHER
    expense = Expense(
        property_id=contract.property_id, spent_on=paid_on, category=category,
        label=f"{KINDS[contract.kind]} — {contract.provider}"[:200], amount_cents=amount,
        company=contract.provider[:200], document_id=invoice_id, contract_id=contract.id, created_by=user_id,
        notes=(f"Contrat n° {contract.contract_number}" if contract.contract_number else None),
    )
    session.add(expense)
    session.commit()
    session.refresh(expense)
    return expense


def check_invoice(session: Session, property_id: int, document_id: int, expense_id: int | None = None) -> int:
    """A bill of this property not already counted in another expense (no double count)."""
    document = session.get(Document, document_id)
    if document is None or document.property_id != property_id or document.trashed_at is not None:
        raise ValueError("Cette facture n’appartient pas à ce bien.")
    other = session.exec(select(Expense).where(
        Expense.document_id == document_id, Expense.id != (expense_id or 0))).first()
    if other is not None:
        raise ValueError(f"Cette facture est déjà comptée dans la dépense « {other.label} » du "
                         f"{other.spent_on.strftime('%d/%m/%Y')}.")
    return document_id


def free_invoices(session: Session, property_id: int) -> list[Document]:
    """Bills of the property not yet counted in an expense, newest first."""
    used = select(Expense.document_id).where(Expense.property_id == property_id, Expense.document_id.is_not(None))
    return list(session.exec(select(Document).where(
        Document.property_id == property_id, Document.trashed_at.is_(None),
        Document.category.in_(INVOICE_CATEGORIES), Document.id.not_in(used),
    ).order_by(Document.doc_date.desc().nullslast(), Document.id.desc()).limit(200)).all())


def payments_by_contract(session: Session, property_id: int) -> dict[int, list[Expense]]:
    """Payments recorded from each contract, newest first (one query)."""
    result: dict[int, list[Expense]] = {}
    for expense in session.exec(select(Expense).where(
            Expense.property_id == property_id, Expense.contract_id.is_not(None),
    ).order_by(Expense.spent_on.desc(), Expense.id.desc())).all():
        result.setdefault(expense.contract_id, []).append(expense)
    return result


def link_invoice(session: Session, contract: PropertyContract, expense_id: int, raw_document: str) -> Expense:
    """Attach a bill to a payment of the contract (or detach it with an empty value)."""
    expense = session.get(Expense, expense_id)
    if expense is None or expense.contract_id != contract.id:
        raise LookupError("Paiement introuvable.")
    raw_document = (raw_document or "").strip()
    expense.document_id = (check_invoice(session, contract.property_id, int(raw_document), expense.id)
                           if raw_document.isdigit() else None)
    session.add(expense)
    session.commit()
    return expense


def agenda_items(session: Session, property_ids: list[int], today: date, limit: date) -> list[tuple]:
    """(day, title, property_id, url, uid, detail) of yearly due dates and contract ends."""
    rows = session.exec(select(PropertyContract).where(PropertyContract.property_id.in_(property_ids))).all()
    out = []
    for row in rows:
        url = f"/properties/{row.property_id}/contracts#contract-{row.id}"
        label = f"{KINDS.get(row.kind, row.kind)} — {row.provider}"
        renewal = next_renewal(row, today)
        if renewal is not None and renewal <= limit:
            out.append((renewal, f"Échéance : {label}", row.property_id, url, f"contract-{row.id}-{renewal.isoformat()}",
                        "Pour résilier ou changer d’offre, vérifiez le préavis "
                        f"(souvent 1 à 2 mois avant, soit vers le {(renewal - timedelta(days=RENEWAL_NOTICE_DAYS)).strftime('%d/%m/%Y')})."))
        if row.end_on is not None and today <= row.end_on <= limit:
            out.append((row.end_on, f"Fin du contrat : {label}", row.property_id, url, f"contract-end-{row.id}", None))
    return out
