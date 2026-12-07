from datetime import date

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from sqlmodel import select

from app.config import Settings
from app.db import get_session
from app.models import Document, DocumentCategory
from app.routes import web
from app.services import doc_suggest
from app.services.simple_pdf import Line, render
from tests.test_documents import create_property_for
from app.services.users import create_user

TODAY = date(2026, 12, 7)


def test_bill_read_from_its_text_and_scan_name():
    found = doc_suggest.suggest(
        "scan_0012.pdf", "EDF\nFacture du 28/11/2026\nConsommation 120 kWh\nTotal TTC\n38,52 €", today=TODAY)
    assert found == {
        "category": DocumentCategory.UTILITY_BILLS, "doc_date": date(2026, 11, 28), "supplier": "EDF",
        "amount_cents": 3852, "display_name": "Facture EDF novembre 2026.pdf",
    }


def test_name_alone_and_long_dates():
    assert doc_suggest.suggest("DPE T3.pdf", "", today=TODAY) == {"category": DocumentCategory.DIAGNOSTICS}
    found = doc_suggest.suggest("IMG_2041.pdf", "MAIF\nAvis d'échéance\nAssurance propriétaire non occupant\n"
                                "Prime annuelle : 145 euros\nÉmis le 20 février 2026", today=TODAY)
    assert found["category"] == DocumentCategory.INSURANCE
    assert found["doc_date"] == date(2026, 2, 20) and found["amount_cents"] == 14500
    assert doc_suggest.suggest("Attestation 2026-01-05.pdf", "", today=TODAY)["doc_date"] == date(2026, 1, 5)
    # A readable name is kept; a bare number is not an amount; no amount on a lease.
    assert "display_name" not in doc_suggest.suggest("Bail Léa Martin.pdf", "Loyer 2026 : 520", today=TODAY)
    assert doc_suggest.suggest("Notes.pdf", "rien à voir", today=TODAY) == {}


def test_supplier_already_typed_brings_its_category():
    known = {"plomberie dupont": ("Plomberie Dupont", DocumentCategory.INVOICES_WORKS)}
    found = doc_suggest.suggest("doc.pdf", "PLOMBERIE DUPONT\nNet à payer : 1 250,00 €", known=known, today=TODAY)
    assert found["supplier"] == "Plomberie Dupont"
    assert found["category"] == DocumentCategory.INVOICES_WORKS
    assert found["amount_cents"] == 125_000


def _client(session, tmp_path, monkeypatch):
    monkeypatch.setattr(web, "settings", Settings(data_dir=tmp_path / "data", host="127.0.0.1", port=8000,
                                                  max_upload_size_bytes=10 * 1024 * 1024))
    app = FastAPI()
    app.include_router(web.router)
    app.mount("/static", StaticFiles(directory=str(web.APP_DIR / "static")), name="static")
    app.dependency_overrides[get_session] = lambda: (yield session)
    return TestClient(app)


def test_upload_offers_suggestions_and_applies_them(session, tmp_path, monkeypatch):
    user = create_user(session, "Alice")
    property_ = create_property_for(session, user, "Bien")
    pdf = render([Line("Veolia Eau"), Line("Facture du 03/10/2026"), Line("Montant TTC : 42,10 €")], title="Facture")
    with _client(session, tmp_path, monkeypatch) as client:
        client.cookies.set("current_user_id", str(user.id))
        response = client.post(f"/properties/{property_.id}/documents/upload", headers={"HX-Request": "true"},
                               files=[("files", ("scan 001.pdf", pdf, "application/pdf"))])
        assert response.status_code == 200
        assert "Classement suggéré" in response.text
        assert "Factures courantes" in response.text and "42,10 €" in response.text
        document = session.exec(select(Document)).one()
        assert document.category == DocumentCategory.OTHER  # nothing changed yet

        form = client.get(f"/properties/{property_.id}/documents/{document.id}/suggestions")
        assert 'data-fill="amount"' in form.text and 'data-value="42.10"' in form.text

        applied = client.post(f"/properties/{property_.id}/documents/{document.id}/suggestions/apply",
                              headers={"HX-Request": "true"})
        assert applied.status_code == 204
        session.refresh(document)
        assert document.category == DocumentCategory.UTILITY_BILLS
        assert (document.supplier, document.amount_cents, document.doc_date) == ("Veolia", 4210, date(2026, 10, 3))
        assert document.display_name == "Facture Veolia octobre 2026.pdf"
        # Once applied there is nothing left to suggest.
        assert "Suggestions" not in client.get(f"/properties/{property_.id}/documents/{document.id}/suggestions").text


def test_sensitive_document_text_is_not_read(session, tmp_path, monkeypatch):
    user = create_user(session, "Alice")
    property_ = create_property_for(session, user, "Bien")
    pdf = render([Line("EDF"), Line("Total TTC : 10,00 €")], title="x")
    with _client(session, tmp_path, monkeypatch) as client:
        client.cookies.set("current_user_id", str(user.id))
        client.post(f"/properties/{property_.id}/documents/upload",
                    files=[("files", ("piece.pdf", pdf, "application/pdf"))])
        document = session.exec(select(Document)).one()
        document.is_sensitive = True
        session.add(document)
        session.commit()
        assert "EDF" not in client.get(f"/properties/{property_.id}/documents/{document.id}/suggestions").text
