from datetime import date, datetime, timedelta

import pytest

from app.models import Candidate
from app.services import candidate_docs, candidates
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user


@pytest.fixture
def home(session):
    owner = create_user(session, "Claire Martin")
    values = parse_property_form({"kind": "apartment", "name": "Studio", "address": "12 rue du Capitole, Toulouse"}, owner, session)
    property_ = create_property(session, owner.id, values)
    save_tenant(session, property_.id, {"name": "Ancien", "rent_cents": 50000, "charges_cents": 5000,
                                         "deposit_cents": 50000, "lease_start": date(2024, 1, 1)})
    return owner, property_


def test_add_validates_and_computes_ratio(session, home):
    _, property_ = home
    with pytest.raises(ValueError):
        candidates.add(session, property_.id, {"name": ""})
    with pytest.raises(ValueError):
        candidates.add(session, property_.id, {"name": "A", "dossier_url": "http://x"})
    row = candidates.add(session, property_.id, {"name": "Léa", "income": "2 200"})
    assert row.income_cents == 220000 and candidates.checked(row) == set()
    assert candidates.effort_ratio(row, 55000) == 4.0


def test_closed_candidates_are_purged_after_three_months(session, home):
    _, property_ = home
    old = Candidate(property_id=property_.id, name="Old", status="refused",
                    updated_at=datetime.utcnow() - timedelta(days=100))
    kept = Candidate(property_id=property_.id, name="Kept", status="visit",
                     updated_at=datetime.utcnow() - timedelta(days=100))
    session.add_all([old, kept])
    session.commit()
    assert candidates.purge_closed(session, property_.id) == 1
    assert [row.name for row in session.query(Candidate).all()] == ["Kept"]


def test_pages(client_for, session, home):
    owner, property_ = home
    client = client_for(owner)
    base = f"/properties/{property_.id}/candidates"
    assert "Aucun candidat" in client.get(base).text
    response = client.post(base, data={"name": "Léa Petit", "income": "1800", "status": "visit", "guarantee": "visale"},
                           follow_redirects=False)
    assert response.status_code == 303
    row = session.query(Candidate).one()
    page = client.get(base).text
    assert "Léa Petit" in page and "× 3,3" in page and "550,00" in page
    client.post(f"{base}/{row.id}", data={"status": "accepted"})
    session.refresh(row)
    assert row.status == "accepted"
    assert client.post(base, data={"name": ""}).status_code == 400
    client.post(f"{base}/{row.id}/delete")
    assert session.query(Candidate).count() == 0


def test_list_text_is_cleaned_and_parsed():
    text = "PIECES\n- Pièce d’identité\n\n## Domicile (Selon le cas)\n• Quittances\n2) Attestation d’hébergement\n# Divers\nAutres (facultatif)\n#"
    sections = candidate_docs.parse(text, "t")
    assert [s.title for s in sections] == ["Pièces", "Domicile (Selon le cas)", "Divers"]
    assert sections[1].one_of and [i.label for i in sections[1].items] == ["Quittances", "Attestation d’hébergement"]
    assert sections[2].items[0].optional and sections[0].items[1].key == "t:Pièce d’identité"
    with pytest.raises(ValueError):
        candidate_docs.clean("x\n" * 100)


def test_forbidden_documents_are_flagged():
    assert candidate_docs.forbidden(candidate_docs.DEFAULT_TENANT + candidate_docs.DEFAULT_GUARANTOR) == []
    found = candidate_docs.forbidden("RIB\nJugement de divorce\nAttribution de logement\nPhotos d’identité")
    assert found == ["RIB", "jugement de divorce", "photo d’identité"]


def test_progress_counts_sections_and_guarantor(session, home):
    owner, property_ = home
    tenant, guarantor = candidate_docs.lists(owner)
    row = candidates.add(session, property_.id, {"name": "Léa"})
    empty = candidate_docs.progress(row, set(), tenant, guarantor)
    assert empty["done"] == 0 and empty["total"] == 4 and not empty["complete"]
    keys = [tenant[0].items[0].key, tenant[1].items[1].key, tenant[2].items[3].key, tenant[3].items[0].key, "t:inconnu"]
    candidates.set_documents(session, row, keys, tenant, guarantor)
    assert "t:inconnu" not in candidates.checked(row)
    done = candidate_docs.progress(row, candidates.checked(row), tenant, guarantor)
    assert done["complete"] and done["missing"] == []
    row.guarantee = "person"
    with_guarantor = candidate_docs.progress(row, candidates.checked(row), tenant, guarantor)
    assert with_guarantor["total"] == 8 and with_guarantor["missing"][0].startswith("Garant : ")


def test_save_keeps_default_as_none(home):
    owner, _ = home
    candidate_docs.save(owner, candidate_docs.DEFAULT_TENANT, "")
    assert owner.candidate_docs_tenant is None and owner.candidate_docs_guarantor is None
    candidate_docs.save(owner, "# Identité\nPasseport", candidate_docs.DEFAULT_GUARANTOR)
    assert owner.candidate_docs_tenant == "# Identité\nPasseport" and owner.candidate_docs_guarantor is None
    with pytest.raises(ValueError):
        candidate_docs.save(owner, "  ", "")


def test_documents_pages(client_for, session, home):
    owner, property_ = home
    client = client_for(owner)
    base = f"/properties/{property_.id}/candidates"
    page = client.get(base).text
    assert "Pièces à demander" in page and "Copier la liste" in page and "Pièces à fournir par le candidat" in page
    response = client.post(f"/properties/{property_.id}/candidate-documents",
                           data={"tenant": "# Identité\nPasseport\nRIB", "guarantor": ""}, follow_redirects=False)
    assert response.status_code == 303
    page = client.get(base).text
    assert "Passeport" in page and "interdit" in page and "(personnalisée)" in page
    client.post(base, data={"name": "Léa", "email": "lea@example.org", "guarantee": "person"})
    row = session.query(Candidate).one()
    page = client.get(base).text
    assert "Demander les pièces manquantes" in page and "0/" in page
    client.post(f"{base}/{row.id}/documents", data={"doc": ["t:Passeport", "t:RIB"]})
    session.refresh(row)
    assert candidates.checked(row) == {"t:Passeport", "t:RIB"}
    # editing the candidate keeps the checks
    client.post(f"{base}/{row.id}", data={"name": "Léa P.", "guarantee": "person"})
    session.refresh(row)
    assert row.name == "Léa P." and candidates.checked(row) == {"t:Passeport", "t:RIB"}
    assert client.post(f"/properties/{property_.id}/candidate-documents", data={"tenant": ""}).status_code == 400
    client.post(f"/properties/{property_.id}/candidate-documents", data={"reset": "1"})
    session.refresh(owner)
    assert owner.candidate_docs_tenant is None
