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


def test_home_description_is_kept_on_the_property_and_fills_every_lease(client_for, lease, session):
    owner, property_, tenant = lease
    client = client_for(owner)
    base = f"/properties/{property_.id}/tenants/{tenant.id}"
    # Typed in a lease: saved on the property too.
    client.post(f"{base}/lease", data={"action": "keep", "picks_sent": "1", "heating__pick": ["individuel", "électrique"],
                                       "hot_water": "ballon de 150 L", "period": "de 1975 à 1989", "lot": "B12"})
    session.refresh(property_)
    details = lease_doc.property_details(property_)
    assert details["picks"]["heating"] == ["individuel", "électrique"] and details["hot_water"] == "ballon de 150 L"
    assert property_.lot == "B12"
    # A later lease of the same property starts from it.
    other = save_tenant(session, property_.id, {"name": "Tom Roux", "rent_cents": 53000, "charges_cents": 4000,
                                               "deposit_cents": 0, "lease_start": date(2027, 9, 1)})
    options = lease_doc.load_options(property_, other)
    assert lease_doc.field(options, "heating") == "individuel, électrique" and options["period"] == "de 1975 à 1989"
    assert options["lot"] == "B12"
    # Edited on the property's own page: every lease follows, the lease's other choices stay.
    page = client.get(f"/properties/{property_.id}/lease-details")
    assert page.status_code == 200 and "Descriptif pour le bail" in page.text and "ballon de 150 L" in page.text
    assert "Descriptif pour le bail" in client.get(f"/properties/{property_.id}").text
    response = client.post(f"/properties/{property_.id}/lease-details",
                           data={"heating__pick": "collectif", "hot_water": "", "rooms": "2", "habitat": "collectif",
                                 "regime": "copropriété", "tantiemes": "120", "tantiemes_total": "1000"},
                           follow_redirects=False)
    assert response.headers["location"].endswith("saved=1")
    session.refresh(property_)
    options = lease_doc.load_options(property_, tenant)
    assert lease_doc.field(options, "heating") == "collectif" and options["rooms"] == "2" and options["tantiemes"] == "120"
    assert options["furnished"] and options["duration"] == "1y"
    response = client.post(f"/properties/{property_.id}/lease-details", data={"tantiemes": "douze"}, follow_redirects=False)
    assert "error=" in response.headers["location"]


def test_migration_moves_the_latest_lease_description_to_the_property(lease, session):
    from app.db import _migration_property_lease_details

    _, property_, tenant = lease
    tenant.lease_options = '{"heating": "gaz", "picks": {"internet": ["fibre optique"]}, "clauses": "Pas de fête."}'
    session.add(tenant)
    session.commit()
    connection = session.connection()
    _migration_property_lease_details(connection)
    session.commit()
    session.expire_all()
    details = lease_doc.property_details(session.get(type(property_), property_.id))
    assert details["heating"] == "gaz" and details["picks"] == {"internet": ["fibre optique"]} and "clauses" not in details
