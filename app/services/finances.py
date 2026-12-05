"""Expenses and yearly financial summary of the properties.

Income comes from the rent checklist (months checked as paid, with the amounts
recorded at that time); expenses are entered by hand, optionally linked to the
invoice document. Each summary costs two queries whatever the number of
properties, tenants, months or expenses.
"""

import csv
import io
from datetime import date

from sqlmodel import Session, select

from app.models import Document, Expense, ExpenseCategory, Property, RentPayment, Tenant
from app.services.rent import paid_amounts
from app.services.tenancy import _parse_money

CATEGORY_LABELS = {
    ExpenseCategory.WORKS: "Travaux et entretien",
    ExpenseCategory.CONDO_FEES: "Charges de copropriété",
    ExpenseCategory.PROPERTY_TAX: "Taxe foncière",
    ExpenseCategory.INSURANCE: "Assurance (PNO, loyers impayés…)",
    ExpenseCategory.LOAN_INTEREST: "Intérêts d’emprunt",
    ExpenseCategory.MANAGEMENT: "Frais de gestion / agence",
    ExpenseCategory.OTHER: "Autre",
}

MAX_LABEL = 200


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
    raw_amount = str(form.get("amount", "")).replace(" ", "").replace(" ", "").replace("€", "")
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
    return {
        "label": label,
        "spent_on": spent_on,
        "category": category,
        "amount_cents": amount_cents,
        "recoverable": str(form.get("recoverable", "")) in {"1", "true", "on"},
        "document_id": document_id,
    }


def add_expense(session: Session, property_id: int, user_id: int | None, values: dict) -> Expense:
    expense = Expense(property_id=property_id, created_by=user_id, **values)
    session.add(expense)
    session.commit()
    session.refresh(expense)
    return expense


def get_expense(session: Session, property_id: int, expense_id: int) -> Expense:
    expense = session.get(Expense, expense_id)
    if expense is None or expense.property_id != property_id:
        raise LookupError("Dépense introuvable")
    return expense


def delete_expense(session: Session, expense: Expense) -> None:
    session.delete(expense)
    session.commit()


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
            "months_paid": 0,
            "expenses": 0,
            "recoverable": 0,
            "by_category": {},
        }
        for item in properties
    }
    expenses: list[Expense] = []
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
            if expense.recoverable:
                row["recoverable"] += expense.amount_cents
            row["by_category"][expense.category] = (
                row["by_category"].get(expense.category, 0) + expense.amount_cents
            )
    totals = {"rent": 0, "charges": 0, "income": 0, "expenses": 0, "result": 0, "by_category": {}}
    for row in rows.values():
        row["income"] = row["rent"] + row["charges"]
        row["result"] = row["income"] - row["expenses"]
        price = row["property"].purchase_price_cents
        row["gross_yield"] = round(row["rent"] * 100 / price, 2) if price else None
        for key in ("rent", "charges", "income", "expenses", "result"):
            totals[key] += row[key]
        for category, amount in row["by_category"].items():
            totals["by_category"][category] = totals["by_category"].get(category, 0) + amount
    return {
        "year": year,
        "rows": list(rows.values()),
        "totals": totals,
        "expenses": expenses,
        "category_labels": CATEGORY_LABELS,
    }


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
    writer.writerow(["Date", "Bien", "Catégorie", "Libellé", "Montant", "Récupérable"])
    for expense in summary["expenses"]:
        writer.writerow([
            expense.spent_on.strftime("%d/%m/%Y"),
            _text(names.get(expense.property_id, "")),
            CATEGORY_LABELS[expense.category],
            _text(expense.label),
            _euros(expense.amount_cents),
            "oui" if expense.recoverable else "non",
        ])
    return buffer.getvalue()
