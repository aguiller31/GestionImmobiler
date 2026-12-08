"""« Dossier du bail »: the lease and the files of its ticked annexes in one PDF (LEASE-BUNDLE)."""

import io
from dataclasses import replace
from datetime import date

import pytest
from PIL import Image
from pypdf import PdfReader
from sqlmodel import select

from app.inventory_enums import InventoryCategory, InventoryCondition
from app.models import Diagnostic, Document, InventoryItem, InventoryRoom
from app.routes import landlord
from app.services import lease_bundle, lease_doc
from app.services.documents import upload_document
from app.services.properties import create_property, parse_property_form
from app.services.simple_pdf import Line, render
from app.services.tenancy import save_tenant
from app.services.users import create_user


@pytest.fixture
def home(session, tmp_path, monkeypatch):
    settings = replace(landlord.settings, data_dir=tmp_path, library_dir=tmp_path / "library")
    monkeypatch.setattr(landlord, "settings", settings)
    owner = create_user(session, "Bailleur Fictif")
    values = parse_property_form({"kind": "apartment", "name": "Studio test", "address": "1 rue Imaginaire"}, owner, session)
    property_ = create_property(session, owner.id, values)
    property_.is_furnished = True
    session.add(property_)
    session.commit()
    tenant = save_tenant(session, property_.id, {
        "name": "Locataire Fictif", "rent_cents": 50000, "charges_cents": 3000, "deposit_cents": 100000,
        "lease_start": date(2026, 9, 1),
    })
    room = InventoryRoom(property_id=property_.id, name="Séjour", name_norm="sejour")
    session.add(room)
    session.flush()
    session.add(InventoryItem(property_id=property_.id, room_id=room.id, label="Canapé", label_norm="canape",
                              category=InventoryCategory.FURNITURE, quantity=1, condition=InventoryCondition.GOOD))
    session.commit()

    def add(name: str, raw: bytes) -> Document:
        document, message = upload_document(session, property_.id, owner.id, name, io.BytesIO(raw), tmp_path,
                                            10_000_000, library_root=settings.library_path)
        assert document is not None, message
        return document

    return owner, property_, tenant, add, settings


def _pdf(text: str, pages: int = 1) -> bytes:
    return render([Line(text, new_page=index > 0) for index in range(pages)], title=text)


def _jpeg() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (400, 560), "white").save(out, "JPEG")
    return out.getvalue()


def test_bundle_finds_each_annex_file_and_joins_them_after_the_lease(client_for, home, session):
    owner, property_, tenant, add, settings = home
    dpe = add("rapport-diag-2026.pdf", _pdf("DPE fictif", pages=2))
    session.add(Diagnostic(property_id=property_.id, kind="dpe", done_on=date(2026, 1, 5), document_id=dpe.id))
    notice = add("Notice d'information.jpg", _jpeg())
    other = add("Facture peinture.pdf", _pdf("Facture"))
    session.commit()

    pieces = {piece.key: piece for piece in lease_bundle.plan(session, property_, tenant)}
    # Default annexes of a furnished lease: dpe, erp, notice, inspection, surface, repairs, charges, inventory.
    assert list(pieces)[0] == "lease" and pieces["lease"].generated
    assert pieces["dpe"].document.id == dpe.id and pieces["dpe"].guess == "diagnostic"
    assert pieces["notice"].document.id == notice.id and pieces["notice"].guess == "name"
    assert pieces["inventory"].generated and pieces["erp"].missing and pieces["inspection"].missing

    client = client_for(owner)
    base = f"/properties/{property_.id}/tenants/{tenant.id}/lease"
    page = client.get(base).text
    assert 'id="dossier"' in page and 'name="doc_dpe"' in page and "Document lié au diagnostic." in page
    response = client.post(f"{base}/bundle", data={"action": "download"})
    assert response.headers["content-type"] == "application/pdf"
    reader = PdfReader(io.BytesIO(response.content))
    lease_pages = len(PdfReader(io.BytesIO(lease_doc.lease_pdf(
        owner, property_, tenant, lease_doc.load_options(property_, tenant)))).pages)
    # Contents + lease + DPE (2 pages) + the notice scan (1 page) + the printed inventory (1 page).
    assert len(reader.pages) == 1 + lease_pages + 2 + 1 + 1
    contents = reader.pages[0].extract_text()
    assert "1. Bail — pages 2 à" in contents and "Diagnostic de performance" in contents
    assert "remises à part" in contents and "État des risques (ERP)" in contents
    assert "Canapé" in reader.pages[-1].extract_text()
    assert [item.title for item in reader.outline][:2] == ["Bail", "Diagnostic de performance énergétique (DPE)"]

    # Another document in place of a guess, the inventory left out: kept for next time.
    response = client.post(f"{base}/bundle", data={"action": "keep", "doc_erp": str(other.id), "doc_inventory": ""},
                           follow_redirects=False)
    assert response.status_code == 303 and "bundle=kept" in response.headers["location"]
    session.refresh(tenant)
    again = {piece.key: piece for piece in lease_bundle.plan(session, property_, tenant)}
    assert again["erp"].document.id == other.id and again["inventory"].missing and again["erp"].guess == "saved"
    # Guesses are not stored: only what differs from them, and the lease form's autosave keeps it.
    assert set(lease_doc.stored(tenant)["bundle"]) == {"erp", "inventory"}
    client.post(base, data={"action": "keep", "furnished": "1", "duration": "1y"})
    session.refresh(tenant)
    assert lease_doc.stored(tenant)["bundle"] == {"erp": str(other.id), "inventory": ""}
    # A document of another property, or « generated » for an annex the app cannot print, is refused.
    response = client.post(f"{base}/bundle", data={"action": "download", "doc_erp": "999999"}, follow_redirects=False)
    assert "error=" in response.headers["location"]
    assert lease_bundle.remember_choices(tenant, {"doc_erp": "generated"},
                                         lease_bundle.plan(session, property_, tenant),
                                         lease_bundle.usable_documents(session, property_.id))[1].choice != "generated"

    # Saved among the documents, in « Locataires et baux ».
    before = len(session.exec(select(Document)).all())
    response = client.post(f"{base}/bundle", data={"action": "save"}, follow_redirects=False)
    assert response.status_code == 303 and "folder=" in response.headers["location"]
    names = [document.display_name for document in session.exec(select(Document)).all()]
    assert len(names) == before + 1 and any(name.startswith("dossier-bail-2026-09-01") for name in names)
