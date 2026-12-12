"""Expenses and yearly financial summary of the properties.

Income comes from the rent checklist (months checked as paid, with the amounts
recorded at that time); expenses are entered by hand, optionally linked to the
invoice document. Each summary costs two queries whatever the number of
properties, tenants, months or expenses.
"""

import csv
import re
import io
from datetime import date

from sqlmodel import Session, select

from pathlib import PurePath

from app.models import (
    INVOICE_CATEGORIES,
    PropertyContract,
    Contact,
    ContactKind,
    Document,
    DocumentCategory,
    DocumentTag,
    Expense,
    ExpenseCategory,
    Property,
    PropertyMember,
    RentPayment,
    Tag,
    Tenant,
)
from app.services import deductibility
from app.services.properties import acquisition_cost
from app.services.rent import paid_amounts
from app.services.tenancy import _parse_money
from app.services.text import normalize

CATEGORY_LABELS = {
    ExpenseCategory.WORKS: "Travaux et entretien",
    ExpenseCategory.CONDO_FEES: "Charges de copropriété",
    ExpenseCategory.PROPERTY_TAX: "Taxe foncière",
    ExpenseCategory.INSURANCE: "Assurance (PNO, loyers impayés…)",
    ExpenseCategory.UTILITIES: "Factures courantes (électricité, eau, internet…)",
    ExpenseCategory.LOAN_INTEREST: "Intérêts d’emprunt",
    ExpenseCategory.MANAGEMENT: "Frais de gestion / agence",
    ExpenseCategory.OTHER: "Autre",
}

MAX_LABEL = 200
MAX_COMPANY = 200
MAX_COMPANY_ADDRESS = 300
MAX_NOTES = 5000


def parse_expense_form(form, session: Session, property_id: int) -> dict:
    """Validate an expense form; ValueError with a French message otherwise."""
    label = str(form.get("label", "")).strip()
    if not label or len(label) > MAX_LABEL:
        raise ValueError("Le libellé de la dépense est obligatoire (200 caractères maximum).")
    try:
        spent_on = date.fromisoformat(str(form.get("spent_on", "")).strip())
    except ValueError as exc:
        raise ValueError("La date de la dépense est invalide.") from exc
    try:
        category = ExpenseCategory(str(form.get("category", "")).strip())
    except ValueError as exc:
        raise ValueError("La catégorie de la dépense est invalide.") from exc
    raw_amount = str(form.get("amount", "")).replace(" ", "").replace(" ", "").replace(" ", "").replace("€", "")
    amount_cents = _parse_money(raw_amount, "montant")
    if amount_cents == 0:
        raise ValueError("Le montant de la dépense doit être supérieur à zéro.")
    document_id = None
    raw_document = str(form.get("document_id", "")).strip()
    if raw_document:
        if not raw_document.isdigit():
            raise ValueError("Le justificatif choisi est invalide.")
        document = session.get(Document, int(raw_document))
        if document is None or document.property_id != property_id or document.trashed_at is not None:
            raise ValueError("Le justificatif choisi n’appartient pas à ce bien.")
        document_id = document.id
    company = " ".join(str(form.get("company", "")).split())
    company_address = " ".join(str(form.get("company_address", "")).split())
    notes = str(form.get("notes", "")).replace("\r\n", "\n").strip()
    if len(company) > MAX_COMPANY:
        raise ValueError(f"Le nom de l’entreprise ne peut pas dépasser {MAX_COMPANY} caractères.")
    if len(company_address) > MAX_COMPANY_ADDRESS:
        raise ValueError(f"L’adresse de l’entreprise ne peut pas dépasser {MAX_COMPANY_ADDRESS} caractères.")
    if len(notes) > MAX_NOTES:
        raise ValueError(f"La note ne peut pas dépasser {MAX_NOTES} caractères.")
    return {
        "company": company or None,
        "company_address": company_address or None,
        "notes": notes or None,
        "label": label,
        "spent_on": spent_on,
        "category": category,
        "amount_cents": amount_cents,
        "recoverable": str(form.get("recoverable", "")) in {"1", "true", "on"},
        **({"deductible_bp": deductibility.parse_rate(form.get("deductible"))} if "deductible" in form else {}),
        "document_id": document_id,
    }


def add_expense(session: Session, property_id: int, user_id: int | None, values: dict) -> Expense:
    expense = Expense(property_id=property_id, created_by=user_id, **values)
    session.add(expense)
    session.commit()
    session.refresh(expense)
    return expense


def update_expense(session: Session, expense: Expense, values: dict) -> Expense:
    for key, value in values.items():
        setattr(expense, key, value)
    session.add(expense)
    session.commit()
    session.refresh(expense)
    return expense


def company_directory(session: Session, user_id: int) -> dict[str, str]:
    """Known companies -> address, for suggestions: the organizations among the
    user's contacts, then the companies of the expenses of the user's
    properties (the most recent address wins). Two queries."""
    directory: dict[str, str] = {}
    for name, organization, address in session.exec(
        select(Contact.display_name, Contact.organization_name, Contact.address).where(
            Contact.user_id == user_id, Contact.kind == ContactKind.ORGANIZATION
        )
    ).all():
        label = (organization or name or "").strip()
        if label:
            directory[label] = (address or "").strip()
    for company, address in session.exec(
        select(Expense.company, Expense.company_address)
        .join(PropertyMember, PropertyMember.property_id == Expense.property_id)
        .where(PropertyMember.user_id == user_id, Expense.company.is_not(None))
        .order_by(Expense.spent_on, Expense.id)
    ).all():
        if address or company not in directory:
            directory[company] = address or directory.get(company, "")
    return dict(sorted(directory.items(), key=lambda item: normalize(item[0])))


def fill_company_address(values: dict, directory: dict[str, str]) -> dict:
    """Reuse the known address of a company when none was typed."""
    if values.get("company") and not values.get("company_address"):
        wanted = normalize(values["company"])
        for company, address in directory.items():
            if address and normalize(company) == wanted:
                values["company_address"] = address
                break
    return values


def get_expense(session: Session, property_id: int, expense_id: int) -> Expense:
    expense = session.get(Expense, expense_id)
    if expense is None or expense.property_id != property_id:
        raise LookupError("Dépense introuvable")
    return expense


def delete_expense(session: Session, expense: Expense) -> None:
    session.delete(expense)
    session.commit()


# ------------------------------------------------ expenses from invoices

# Invoices with this tag are part of the purchase, not of the yearly expenses.
EXCLUDED_INVOICE_TAG = "avant achat"
MAX_INVOICE_CANDIDATES = 300

# First matching keywords (normalized) give the suggested category.
_CATEGORY_KEYWORDS = [
    (ExpenseCategory.PROPERTY_TAX, ("taxe fonciere", "impots fonciers", "avis d imposition")),
    (ExpenseCategory.CONDO_FEES, ("copropriete", "syndic", "appel de fonds", "charges de copro")),
    (ExpenseCategory.INSURANCE, ("assurance", "pno ", "loyers impayes")),
    (ExpenseCategory.UTILITIES, ("electricite", "edf ", "engie", "gaz ", "eau ", "internet", "box ",
                                 "energie", "d'eau", "veolia")),
    (ExpenseCategory.LOAN_INTEREST, ("interets", "emprunt", "echeancier", "pret immobilier")),
    (ExpenseCategory.MANAGEMENT, ("agence", "gestion locative", "honoraires", "frais de gestion")),
]


def suggest_category(*texts: str | None, default: ExpenseCategory = ExpenseCategory.WORKS) -> ExpenseCategory:
    words = " " + " ".join(normalize(text or "") for text in texts) + " "
    for category, keywords in _CATEGORY_KEYWORDS:
        if any(f" {keyword}" in words for keyword in keywords):  # word start
            return category
    return default


def _invoice_label(document: Document) -> str:
    name = document.display_name or document.original_name
    suffix = PurePath(name).suffix
    if suffix and len(suffix) <= 6 and suffix[1:].isalnum():
        name = name[: -len(suffix)]
    name = name.replace("_", " ").strip() or document.original_name
    return name[:MAX_LABEL]


def invoice_candidates(session: Session, property_id: int, year: int) -> list[dict]:
    """Invoices of the property that can become expenses of ``year``: dated
    that year (or undated), not in the trash, without the « Avant achat » tag
    and not already linked to an expense of that year (any expense for an
    undated invoice). One query for the tags, one for the documents."""
    excluded_tags = [
        tag_id
        for tag_id, name in session.exec(select(Tag.id, Tag.name)).all()
        if normalize(name) == EXCLUDED_INVOICE_TAG
    ]
    start, end = _year_bounds(year)
    added_this_year = select(Expense.document_id).where(
        Expense.property_id == property_id,
        Expense.document_id.is_not(None),
        Expense.spent_on >= start,
        Expense.spent_on <= end,
    )
    added_ever = select(Expense.document_id).where(
        Expense.property_id == property_id, Expense.document_id.is_not(None)
    )
    # A bill linked to the payment of a contract is already counted, whatever the year.
    paid_by_contract = select(Expense.document_id).where(
        Expense.property_id == property_id, Expense.document_id.is_not(None), Expense.contract_id.is_not(None)
    )
    query = select(Document).where(
        Document.property_id == property_id,
        Document.trashed_at.is_(None),
        Document.category.in_(INVOICE_CATEGORIES),
        (
            (Document.doc_date >= start) & (Document.doc_date <= end)
            & Document.date_is_default.is_(False)
            & Document.id.not_in(added_this_year)
        )
        # Undated (or only dated by their import day): proposed until added once.
        | ((Document.doc_date.is_(None) | Document.date_is_default.is_(True))
           & Document.id.not_in(added_ever)),
        Document.id.not_in(paid_by_contract),
    )
    if excluded_tags:
        query = query.where(
            Document.id.not_in(
                select(DocumentTag.document_id).where(DocumentTag.tag_id.in_(excluded_tags))
            )
        )
    documents = session.exec(
        query.order_by(Document.date_is_default, Document.doc_date, Document.id)
        .limit(MAX_INVOICE_CANDIDATES)
    ).all()
    contracts = session.exec(select(PropertyContract).where(
        PropertyContract.property_id == property_id, PropertyContract.paid_by == "landlord")).all() if documents else []
    return [
        {
            "document": document,
            "label": _invoice_label(document),
            "company": (document.supplier or "").strip(),
            "category": suggest_category(
                document.display_name, document.supplier, document.notes,
                default=(ExpenseCategory.UTILITIES if document.category == DocumentCategory.UTILITY_BILLS
                         else ExpenseCategory.WORKS),
            ),
            "contract": _matching_contract(document, contracts),
        }
        for document in documents
    ]


def _matching_contract(document: Document, contracts) -> "PropertyContract | None":
    """The contract whose provider the bill names (« EDF » in « Facture EDF mars »): its payments
    are recorded on the contract, so the bill should be linked there, not added again."""
    text = normalize(" ".join(filter(None, (document.display_name, document.supplier))))
    for contract in contracts:
        provider = normalize(contract.provider or "")
        if len(provider) >= 3 and re.search(rf"\b{re.escape(provider)}\b", text):
            return contract
    return None


def add_expenses_from_invoices(
    session: Session, property_id: int, user_id: int | None, year: int, form,
    directory: dict[str, str] | None = None,
) -> list[Expense]:
    """Create one expense per selected invoice; all or nothing.

    The form carries ``document_ids`` (the ticked invoices) and, per invoice,
    ``label_<id>``, ``amount_<id>``, ``spent_on_<id>``, ``category_<id>`` and
    ``recoverable_<id>``. ValueError (in French, naming the invoice) otherwise.
    """
    raw_ids = form.getlist("document_ids") if hasattr(form, "getlist") else form.get("document_ids", [])
    ids: list[int] = []
    for raw in raw_ids:
        if not str(raw).isdigit():
            raise ValueError("Sélection de factures invalide.")
        if int(raw) not in ids:
            ids.append(int(raw))
    if not ids:
        raise ValueError("Cochez au moins une facture à ajouter.")
    candidates = {item["document"].id: item["document"] for item in invoice_candidates(session, property_id, year)}
    expenses = []
    for document_id in ids:
        document = candidates.get(document_id)
        if document is None:
            raise ValueError(
                "Une des factures choisies n’est plus disponible (déjà ajoutée, supprimée ou d’un autre bien). "
                "Rechargez la page."
            )
        values_form = {
            "label": form.get(f"label_{document_id}", ""),
            "amount": form.get(f"amount_{document_id}", ""),
            "spent_on": form.get(f"spent_on_{document_id}", ""),
            "category": form.get(f"category_{document_id}", ""),
            "recoverable": form.get(f"recoverable_{document_id}", ""),
            "company": form.get(f"company_{document_id}", ""),
            "document_id": str(document_id),
        }
        try:
            values = parse_expense_form(values_form, session, property_id)
        except ValueError as exc:
            raise ValueError(f"Facture « {document.display_name} » : {exc}") from exc
        if values["spent_on"].year != year:
            raise ValueError(
                f"Facture « {document.display_name} » : la date doit être en {year} "
                "(changez d’année en haut de la page pour une autre année)."
            )
        fill_company_address(values, directory or {})
        expenses.append(Expense(property_id=property_id, created_by=user_id, **values))
    session.add_all(expenses)
    session.commit()
    for expense in expenses:
        session.refresh(expense)
    return expenses


def _year_bounds(year: int) -> tuple[date, date]:
    return date(year, 1, 1), date(year, 12, 31)


def yearly_summary(session: Session, properties: list[Property], year: int) -> dict:
    """Income, expenses and result per property for one calendar year.

    ``{"year", "rows": [{property, rent, charges, income, expenses, by_category,
    recoverable, result, gross_yield, months_paid}], "totals": {...},
    "expenses": [Expense...]}`` — amounts in cents, yield in percent or None.
    """
    property_ids = [item.id for item in properties]
    start, end = _year_bounds(year)
    rows: dict[int, dict] = {
        item.id: {
            "property": item,
            "rent": 0,
            "charges": 0,
            "stays": 0,
            "stays_fees": 0,
            "months_paid": 0,
            "expenses": 0,
            "recoverable": 0,
            "by_category": {},
        }
        for item in properties
    }
    expenses: list[Expense] = []
    # Month by month (rents by the month they pay, expenses by their date), for the chart.
    months = [{"income": 0, "expenses": 0} for _ in range(12)]
    if property_ids:
        paid = session.exec(
            select(RentPayment, Tenant)
            .join(Tenant, Tenant.id == RentPayment.tenant_id)
            .where(
                Tenant.property_id.in_(property_ids),
                (RentPayment.is_paid.is_(True)) | (RentPayment.received_cents > 0),
                RentPayment.month >= f"{year:04d}-01",
                RentPayment.month <= f"{year:04d}-12",
            )
        ).all()
        for payment, tenant in paid:
            rent, charges = paid_amounts(payment, tenant)
            row = rows[tenant.property_id]
            row["rent"] += rent
            row["charges"] += charges
            months[int(payment.month[5:7]) - 1]["income"] += rent + charges
            if payment.is_paid:
                row["months_paid"] += 1
        expenses = list(
            session.exec(
                select(Expense)
                .where(
                    Expense.property_id.in_(property_ids),
                    Expense.spent_on >= start,
                    Expense.spent_on <= end,
                )
                .order_by(Expense.spent_on.desc(), Expense.id.desc())
            ).all()
        )
        for expense in expenses:
            row = rows[expense.property_id]
            row["expenses"] += expense.amount_cents
            months[expense.spent_on.month - 1]["expenses"] += expense.amount_cents
            if expense.recoverable:
                row["recoverable"] += expense.amount_cents
            row["by_category"][expense.category] = (
                row["by_category"].get(expense.category, 0) + expense.amount_cents
            )
        from app.services.bookings import net_by_property

        for property_id, (net, fees) in net_by_property(session, property_ids, year).items():
            rows[property_id]["stays"] = net
            rows[property_id]["stays_fees"] = fees
    totals = {"rent": 0, "charges": 0, "stays": 0, "income": 0, "expenses": 0, "result": 0, "by_category": {}}
    for row in rows.values():
        row["income"] = row["rent"] + row["charges"] + row["stays"]
        row["result"] = row["income"] - row["expenses"]
        price = acquisition_cost(row["property"])
        row["gross_yield"] = round(row["rent"] * 100 / price, 2) if price else None
        for key in ("rent", "charges", "stays", "income", "expenses", "result"):
            totals[key] += row[key]
        for category, amount in row["by_category"].items():
            totals["by_category"][category] = totals["by_category"].get(category, 0) + amount
    return {
        "year": year,
        "rows": list(rows.values()),
        "totals": totals,
        "collection": collection(session, property_ids, year),
        "months": months,
        "expenses": expenses,
        "category_labels": CATEGORY_LABELS,
    }


def collection(session: Session, property_ids: list[int], year: int, today: date | None = None) -> dict:
    """Collection rate of a year: what was received for the months already due (rent and
    charges, not the deposit) over what was due for them. Two queries.

    ``{"due", "received", "rate"}`` — cents, and percent (one decimal) or None when nothing was due.
    """
    from app.services import rent as rent_svc

    today = today or date.today()
    due = received = 0
    if property_ids:
        tenants = session.exec(select(Tenant).where(Tenant.property_id.in_(property_ids),
                                                    Tenant.rent_due_day.is_not(None))).all()
        payments = rent_svc._payments_by_tenant(session, [tenant.id for tenant in tenants])
        for tenant in tenants:
            rows = payments.get(tenant.id, {})
            for month in rent_svc.tracked_months(tenant, today):
                if month.year != year or rent_svc.month_due_date(tenant, month) >= today:
                    continue  # another year, or not due yet
                key = rent_svc.month_key(month)
                row = rows.get(key)
                due += sum(rent_svc.due_amounts(row, tenant, key))
                if row is not None:
                    received += sum(paid_amounts(row, tenant))
    rate = round(min(received, due) * 100 / due, 1) if due else None
    return {"due": due, "received": received, "rate": rate}


def compare(current: dict, previous: dict) -> dict:
    """Change of each total from the previous year: {key: {"previous", "delta", "percent"}}
    (percent None when the previous year is zero)."""
    result = {}
    for key in ("rent", "charges", "stays", "income", "expenses", "result"):
        before, now = previous["totals"][key], current["totals"][key]
        result[key] = {"previous": before, "delta": now - before,
                       # Beyond ±300 % a percentage says little (a nearly empty year): the amount instead.
                       "percent": round((now - before) * 100 / abs(before))
                       if before and abs(now - before) <= 3 * abs(before) else None}
    return result


MONTH_INITIALS = ("janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc.")


def _nice_step(top: int) -> int:
    """A round gridline step (in cents) giving three to five lines up to ``top``."""
    raw = max(top / 4, 1)
    magnitude = 10 ** (len(str(int(raw))) - 1)
    for factor in (1, 2, 2.5, 5, 10):
        if factor * magnitude >= raw:
            return int(factor * magnitude)
    return int(10 * magnitude)


def month_chart(months: list[dict], width: int = 720, height: int = 220) -> dict | None:
    """Geometry of the monthly bar chart (income and expenses side by side), or None when the
    year is empty. Bars are anchored on the baseline; values in cents for the tooltips."""
    top = max([max(month["income"], month["expenses"]) for month in months] + [0])
    if top <= 0:
        return None
    left, bottom, top_pad = 56, 24, 8
    plot_h = height - bottom - top_pad
    step = _nice_step(top)
    ceiling = step * -(-top // step)
    slot = (width - left) / 12
    bar = min(14.0, (slot - 10) / 2)
    bars, labels = [], []
    for index, month in enumerate(months):
        centre = left + slot * index + slot / 2
        labels.append({"x": round(centre, 1), "text": MONTH_INITIALS[index]})
        for offset, kind in ((-bar - 1, "income"), (1, "expenses")):
            value = month[kind]
            h = round(value * plot_h / ceiling, 1)
            bars.append({"kind": kind, "month": index, "value": value, "x": round(centre + offset, 1),
                         "y": round(top_pad + plot_h - h, 1), "w": round(bar, 1), "h": h})
    grid = [{"y": round(top_pad + plot_h - value * plot_h / ceiling, 1), "value": value,
             "label": f"{value // 100:,}".replace(",", "\u202f") + "\u00a0€"}
            for value in range(0, ceiling + 1, step)]
    return {"width": width, "height": height, "left": left, "baseline": top_pad + plot_h,
            "bars": bars, "labels": labels, "grid": grid, "months": MONTH_INITIALS}


def _text(value: str) -> str:
    """Neutralise spreadsheet formulas in free text (CSV injection)."""
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def _euros(cents: int) -> str:
    return f"{cents / 100:.2f}".replace(".", ",")


def summary_csv(summary: dict) -> str:
    """Spreadsheet-friendly export (semicolons, comma decimals: opens in French Excel)."""
    names = {row["property"].id: row["property"].name for row in summary["rows"]}
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(["Bien", "Loyers encaissés", "Charges encaissées", "Dépenses", "Résultat", "Rendement brut (%)"])
    for row in summary["rows"]:
        writer.writerow([
            _text(row["property"].name),
            _euros(row["rent"]),
            _euros(row["charges"]),
            _euros(row["expenses"]),
            _euros(row["result"]),
            "" if row["gross_yield"] is None else str(row["gross_yield"]).replace(".", ","),
        ])
    writer.writerow([])
    writer.writerow(["Date", "Bien", "Catégorie", "Libellé", "Entreprise", "Adresse de l’entreprise",
                     "Montant", "Récupérable", "Note"])
    for expense in summary["expenses"]:
        writer.writerow([
            expense.spent_on.strftime("%d/%m/%Y"),
            _text(names.get(expense.property_id, "")),
            CATEGORY_LABELS[expense.category],
            _text(expense.label),
            _text(expense.company or ""),
            _text(expense.company_address or ""),
            _euros(expense.amount_cents),
            "oui" if expense.recoverable else "non",
            _text(expense.notes or ""),
        ])
    return buffer.getvalue()
