from dataclasses import replace
from datetime import date

import pytest

from app.models import Document
from app.routes import landlord
from app.services import lease_doc
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user
from sqlmodel import select


@pytest.fixture
def lease(session, tmp_path, monkeypatch):
    monkeypatch.setattr(landlord, "settings", replace(landlord.settings, data_dir=tmp_path, library_dir=tmp_path / "library"))
    owner = create_user(session, "Claire Martin")
    values = parse_property_form({"kind": "apartment", "name": "Studio", "address": "12 rue du Capitole, Toulouse"}, owner, session)
    property_ = create_property(session, owner.id, values)
    property_.surface_m2 = 28.5
    property_.is_furnished = True
    session.add(property_)
    session.commit()
    tenant = save_tenant(session, property_.id, {
        "name": "Léa Petit", "rent_cents": 52000, "charges_cents": 4000, "deposit_cents": 104000,
        "lease_start": date(2026, 9, 1),
    })
    return owner, property_, tenant


def test_parse_form_defaults_follow_the_property(lease):
    _, property_, tenant = lease
    options = lease_doc.parse_form({}, property_, tenant)
    assert options["furnished"] and options["duration"] == "1y" and options["surface"] == 28.5
    with pytest.raises(ValueError):
        lease_doc.parse_form({"duration": "99y"}, property_, tenant)
    with pytest.raises(ValueError):
        lease_doc.parse_form({"surface": "abc"}, property_, tenant)


def test_lease_pdf_contains_the_lease_terms(lease):
    owner, property_, tenant = lease
    options = lease_doc.parse_form({"annex_dpe": "on", "clauses": "Animaux acceptés."}, property_, tenant)
    pdf = lease_doc.lease_pdf(owner, property_, tenant, options)
    assert pdf.startswith(b"%PDF")
    for text in ("Logement meublé", "520,00 €", "28,5 m²", "01/09/2026", "Animaux acceptés.", "Diagnostic de performance"):
        assert text.encode("cp1252") in pdf


def test_lease_page_download_and_save(client_for, lease, session):
    owner, property_, tenant = lease
    client = client_for(owner)
    base = f"/properties/{property_.id}/tenants/{tenant.id}"
    page = client.get(f"{base}/lease")
    assert page.status_code == 200 and "Bail et avenants" in page.text
    response = client.post(f"{base}/lease", data={"action": "download", "furnished": "1", "duration": "1y"})
    assert response.headers["content-type"] == "application/pdf"
    response = client.post(f"{base}/lease", data={"action": "save", "furnished": "1", "duration": "1y"}, follow_redirects=False)
    assert response.status_code == 303 and "folder=" in response.headers["location"]
    document = session.exec(select(Document)).one()
    assert document.display_name.startswith("bail-2026-09-01") and document.mime == "application/pdf"
    response = client.post(f"{base}/amendment", data={"action": "download", "subject": "Parking", "text": "Ajout du parking n° 4."})
    assert response.headers["content-type"] == "application/pdf"
    response = client.post(f"{base}/amendment", data={"subject": "", "text": ""}, follow_redirects=False)
    assert "error=" in response.headers["location"]


def test_parking_gets_a_civil_code_contract(client_for, session):
    from app.models import PropertyKind

    owner = create_user(session, "Paul")
    values = parse_property_form({"kind": "parking", "name": "Box", "address": "5 rue Bayard, Toulouse"}, owner, session)
    property_ = create_property(session, owner.id, values)
    assert property_.kind == PropertyKind.PARKING and lease_doc.is_standalone(property_)
    tenant = save_tenant(session, property_.id, {
        "name": "Marc Roy", "rent_cents": 8000, "charges_cents": 0, "deposit_cents": 8000,
        "lease_start": date(2026, 10, 1),
    })
    with pytest.raises(ValueError):
        lease_doc.parse_parking_form({"notice": "9"})
    options = lease_doc.parse_parking_form({"spot": "42", "vehicle": "Clio", "index": "ilc", "notice": "2"})
    pdf = lease_doc.parking_lease_pdf(owner, property_, tenant, options)
    for text in ("emplacement de stationnement", "Code civil", "place n° 42", "Clio", "deux mois", "ILC", "80,00"):
        assert text.encode("cp1252") in pdf
    assert b"6 juillet 1989 modifi" not in pdf and b"habitable" not in pdf

    client = client_for(owner)
    base = f"/properties/{property_.id}/tenants/{tenant.id}"
    page = client.get(f"{base}/lease")
    assert "Code civil" in page.text and "Surface habitable" not in page.text
    response = client.post(f"{base}/lease", data={"action": "download", "duration": "1y", "notice": "1", "index": "none"})
    assert response.status_code == 200 and b"Code civil" in response.content
    response = client.post(f"{base}/amendment", data={"action": "download", "subject": "Changement de place", "text": "Place 43."})
    assert b"Location du 01/10/2026" in response.content
