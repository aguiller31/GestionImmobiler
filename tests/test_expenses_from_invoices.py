"""Turning the invoices of a property into expenses from the finances page."""

from datetime import date, datetime

import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import select

from app.db import get_session
from app.models import Document, DocumentCategory, DocumentTag, Expense, ExpenseCategory, Tag
from app.routes import landlord, web
from app.services import finances
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user


def _property(session, user, name):
    return create_property(session, user.id, parse_property_form(
        {"kind": "apartment", "name": name, "address": f"{name}, Toulouse"}, user, session))


def _invoice(session, property_, user, name, doc_date=None, amount=None, supplier=None, tags=(),
             category=DocumentCategory.INVOICES_WORKS, trashed=False):
    document = Document(property_id=property_.id, display_name=name, original_name=name, mime="application/pdf",
                        size_bytes=1, sha256=f"{abs(hash(name)):064d}"[:64], category=category,
                        uploaded_by=user.id, doc_date=doc_date, amount_cents=amount, supplier=supplier,
                        trashed_at=datetime(2026, 1, 1) if trashed else None)
    session.add(document)
    session.commit()
    for tag_name in tags:
        tag = session.exec(select(Tag).where(Tag.name == tag_name)).first() or Tag(name=tag_name)
        session.add(tag)
        session.commit()
        session.add(DocumentTag(document_id=document.id, tag_id=tag.id))
        session.commit()
    return document


@pytest.fixture
def setup(session):
    user = create_user(session, "Alice")
    home = _property(session, user, "Appart")
    docs = {
        "boiler": _invoice(session, home, user, "Facture chaudière.pdf", date(2026, 3, 2), 123450, "Chauffage Pro"),
        "tax": _invoice(session, home, user, "Taxe foncière 2026.pdf", date(2026, 10, 15), 98000),
        "undated": _invoice(session, home, user, "Devis peinture.pdf"),
        "purchase": _invoice(session, home, user, "Notaire.pdf", date(2026, 1, 5), 500000, tags=["Avant Achat"]),
        "old": _invoice(session, home, user, "Plombier 2025.pdf", date(2025, 6, 1), 15000),
        "trashed": _invoice(session, home, user, "Jetée.pdf", date(2026, 2, 1), 1000, trashed=True),
        "lease": _invoice(session, home, user, "Bail.pdf", date(2026, 2, 1), category=DocumentCategory.OTHER),
    }
    return user, home, docs


def test_candidates_hide_purchase_invoices_and_already_added_ones(session, setup):
    user, home, docs = setup
    other = _property(session, user, "Autre")
    _invoice(session, other, user, "Autre bien.pdf", date(2026, 3, 1), 100)
    candidates = finances.invoice_candidates(session, home.id, 2026)
    names = [item["document"].display_name for item in candidates]
    assert names == ["Facture chaudière.pdf", "Taxe foncière 2026.pdf", "Devis peinture.pdf"]
    by_name = {item["document"].display_name: item for item in candidates}
    assert by_name["Facture chaudière.pdf"]["label"] == "Facture chaudière"
    assert by_name["Facture chaudière.pdf"]["company"] == "Chauffage Pro"
    assert by_name["Facture chaudière.pdf"]["category"] == ExpenseCategory.WORKS
    assert by_name["Taxe foncière 2026.pdf"]["category"] == ExpenseCategory.PROPERTY_TAX
    assert [item["document"].display_name for item in finances.invoice_candidates(session, home.id, 2025)] == [
        "Plombier 2025.pdf", "Devis peinture.pdf"]

    # Once added for 2026, the invoice leaves the 2026 list.
    session.add(Expense(property_id=home.id, spent_on=date(2026, 3, 2), category=ExpenseCategory.WORKS,
                        label="Chaudière", amount_cents=123450, document_id=docs["boiler"].id))
    session.add(Expense(property_id=home.id, spent_on=date(2025, 12, 31), category=ExpenseCategory.WORKS,
                        label="Peinture", amount_cents=100, document_id=docs["undated"].id))
    session.commit()
    names = [item["document"].display_name for item in finances.invoice_candidates(session, home.id, 2026)]
    assert names == ["Taxe foncière 2026.pdf"]  # undated one already used (in 2025)


def test_candidates_cost_three_queries(session, setup, database_engine):
    engine = database_engine
    _user, home, _docs = setup
    property_id = home.id
    statements = []
    listener = lambda *args: statements.append(args[2])
    event.listen(engine, "before_cursor_execute", listener)
    try:
        finances.invoice_candidates(session, property_id, 2026)
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    assert len(statements) == 3  # tags, documents, contracts (to flag bills paid by a contract)


def test_category_suggestions():
    assert finances.suggest_category("Appel de fonds T2", None) == ExpenseCategory.CONDO_FEES
    assert finances.suggest_category("facture.pdf", "Syndic Foncia") == ExpenseCategory.CONDO_FEES
    assert finances.suggest_category("Assurance PNO 2026") == ExpenseCategory.INSURANCE
    assert finances.suggest_category("Honoraires agence") == ExpenseCategory.MANAGEMENT
    assert finances.suggest_category("Glissière de douche") == ExpenseCategory.WORKS
    assert finances.suggest_category("Facture EDF novembre") == ExpenseCategory.UTILITIES
    assert finances.suggest_category("Facture d'eau", "Veolia") == ExpenseCategory.UTILITIES
    assert finances.suggest_category("Nouveau robinet") == ExpenseCategory.WORKS
    # A bill filed under « Factures courantes » defaults to that expense category.
    assert finances.suggest_category("facture.pdf", default=ExpenseCategory.UTILITIES) == ExpenseCategory.UTILITIES


def test_utility_bills_are_an_expense_category():
    assert "Factures courantes" in finances.CATEGORY_LABELS[ExpenseCategory.UTILITIES]


@pytest.fixture
def client(session):
    app = FastAPI()
    app.include_router(web.router)
    app.include_router(landlord.router)
    app.mount("/static", StaticFiles(directory=str(web.APP_DIR / "static")), name="static")
    app.dependency_overrides[get_session] = lambda: (yield session)
    return TestClient(app)


def test_add_selected_invoices_from_the_finances_page(session, setup, client):
    user, home, docs = setup
    client.cookies.set("current_user_id", str(user.id))
    page = client.get(f"/properties/{home.id}/finances?year=2026")
    assert "Ajouter depuis les factures du bien" in page.text
    assert 'name="document_ids" value="%d"' % docs["boiler"].id in page.text
    assert 'name="document_ids" value="%d"' % docs["purchase"].id not in page.text
    assert 'value="1 234,50"' in page.text  # amount prefilled

    boiler, tax, undated = docs["boiler"].id, docs["tax"].id, docs["undated"].id
    form = {
        "year": "2026", "document_ids": [str(boiler), str(tax)],
        f"label_{boiler}": "Chaudière", f"amount_{boiler}": "1 234,50", f"spent_on_{boiler}": "2026-03-02",
        f"category_{boiler}": "works", f"recoverable_{boiler}": "1",
        f"label_{tax}": "Taxe foncière", f"amount_{tax}": "980,00", f"spent_on_{tax}": "2026-10-15",
        f"category_{tax}": "property_tax",
        # Not ticked: ignored even if filled.
        f"label_{undated}": "Peinture", f"amount_{undated}": "", f"spent_on_{undated}": "2026-12-05",
        f"category_{undated}": "works",
    }
    response = client.post(f"/properties/{home.id}/expenses/from-invoices", data=form, follow_redirects=False)
    assert response.headers["location"] == f"/properties/{home.id}/finances?year=2026&added=2#expenses"
    expenses = session.exec(select(Expense).order_by(Expense.spent_on)).all()
    assert [(e.label, e.amount_cents, e.category, e.recoverable, e.document_id) for e in expenses] == [
        ("Chaudière", 123450, ExpenseCategory.WORKS, True, boiler),
        ("Taxe foncière", 98000, ExpenseCategory.PROPERTY_TAX, False, tax),
    ]
    page = client.get(f"/properties/{home.id}/finances?year=2026&added=2")
    assert "2 dépenses ajoutées depuis les factures" in page.text
    assert 'name="document_ids" value="%d"' % boiler not in page.text

    # Submitting again (double click) adds nothing.
    response = client.post(f"/properties/{home.id}/expenses/from-invoices", data=form, follow_redirects=False)
    assert "invoice_error=" in response.headers["location"]
    assert len(session.exec(select(Expense)).all()) == 2

    # Errors name the invoice and nothing is added (all or nothing).
    bad = {"year": "2026", "document_ids": [str(undated)], f"label_{undated}": "Peinture",
           f"amount_{undated}": "", f"spent_on_{undated}": "2026-12-05", f"category_{undated}": "works"}
    response = client.post(f"/properties/{home.id}/expenses/from-invoices", data=bad, follow_redirects=False)
    assert "invoice_error=" in response.headers["location"]
    page = client.get(response.headers["location"])
    assert "Facture « Devis peinture.pdf »" in page.text
    bad[f"amount_{undated}"], bad[f"spent_on_{undated}"] = "120", "2025-12-05"
    page = client.post(f"/properties/{home.id}/expenses/from-invoices", data=bad)
    assert "la date doit être en 2026" in page.text
    assert client.post(f"/properties/{home.id}/expenses/from-invoices", data={"year": "2026"},
                       follow_redirects=True).text.count("Cochez au moins une facture") == 1
    assert len(session.exec(select(Expense)).all()) == 2

    # Another user cannot use this property's invoices.
    other = create_user(session, "Bob")
    client.cookies.set("current_user_id", str(other.id))
    assert client.post(f"/properties/{home.id}/expenses/from-invoices", data=form).status_code == 404


def test_expense_company_address_notes_and_editing(session, setup, client):
    from app.models import Contact, ContactKind

    user, home, docs = setup
    session.add(Contact(kind=ContactKind.ORGANIZATION, display_name="Syndic Foncia", organization_name="Foncia",
                        address="1 place du Capitole, 31000 Toulouse", user_id=user.id))
    session.commit()
    client.cookies.set("current_user_id", str(user.id))
    assert finances.company_directory(session, user.id) == {"Foncia": "1 place du Capitole, 31000 Toulouse"}

    page = client.get(f"/properties/{home.id}/finances?year=2026").text
    assert 'name="company"' in page and 'name="notes"' in page and '<option value="Foncia">' in page

    # Known company: its address is filled in; notes are kept with line breaks.
    response = client.post(f"/properties/{home.id}/expenses", data={
        "label": "Appel de fonds T1", "amount": "450", "spent_on": "2026-01-15", "category": "condo_fees",
        "company": "  foncia ", "company_address": "", "notes": "Payé par virement\r\nRéf. 1234",
    }, follow_redirects=False)
    assert response.status_code == 303
    expense = session.exec(select(Expense)).one()
    assert (expense.company, expense.company_address, expense.notes) == (
        "foncia", "1 place du Capitole, 31000 Toulouse", "Payé par virement\nRéf. 1234")
    page = client.get(f"/properties/{home.id}/finances?year=2026").text
    assert "1 place du Capitole" in page and "Réf. 1234" in page

    # Edit form, then save new values.
    page = client.get(f"/properties/{home.id}/finances?year=2026&edit={expense.id}").text
    assert f'action="/properties/{home.id}/expenses/{expense.id}/edit"' in page and 'value="Appel de fonds T1"' in page
    response = client.post(f"/properties/{home.id}/expenses/{expense.id}/edit", data={
        "label": "Appel de fonds T1", "amount": "460,50", "spent_on": "2026-01-15", "category": "condo_fees",
        "company": "Plomberie Martin", "company_address": "4 rue des Artisans", "notes": "",
    }, follow_redirects=False)
    assert response.headers["location"] == f"/properties/{home.id}/finances?year=2026#expense-{expense.id}"
    session.refresh(expense)
    assert (expense.amount_cents, expense.company, expense.company_address, expense.notes) == (
        46050, "Plomberie Martin", "4 rue des Artisans", None)
    # The new company is suggested next time, with its address.
    assert finances.company_directory(session, user.id)["Plomberie Martin"] == "4 rue des Artisans"

    # Invalid edit: explained next to the expense, nothing changed.
    response = client.post(f"/properties/{home.id}/expenses/{expense.id}/edit", data={
        "label": "", "amount": "1", "spent_on": "2026-01-15", "category": "works"}, follow_redirects=False)
    assert "edit_error=" in response.headers["location"] and f"edit={expense.id}" in response.headers["location"]
    session.refresh(expense)
    assert expense.label == "Appel de fonds T1"

    # From invoices: the supplier becomes the company.
    boiler = docs["boiler"].id
    client.post(f"/properties/{home.id}/expenses/from-invoices", data={
        "year": "2026", "document_ids": [str(boiler)], f"label_{boiler}": "Chaudière", f"amount_{boiler}": "1234,50",
        f"spent_on_{boiler}": "2026-03-02", f"category_{boiler}": "works", f"company_{boiler}": "Chauffage Pro"})
    assert session.exec(select(Expense).where(Expense.document_id == boiler)).one().company == "Chauffage Pro"

    # CSV export carries the new columns.
    csv_text = client.get("/finances.csv?year=2026").text
    assert "Entreprise;Adresse de l’entreprise" in csv_text and "Plomberie Martin;4 rue des Artisans" in csv_text

    # Another user cannot edit it.
    other = create_user(session, "Bob")
    client.cookies.set("current_user_id", str(other.id))
    assert client.post(f"/properties/{home.id}/expenses/{expense.id}/edit",
                       data={"label": "x", "amount": "1", "spent_on": "2026-01-15", "category": "works"}).status_code == 404
    with pytest.raises(ValueError, match="entreprise"):
        finances.parse_expense_form({"label": "x", "amount": "1", "spent_on": "2026-01-01", "category": "works",
                                     "company": "x" * 201}, session, home.id)
