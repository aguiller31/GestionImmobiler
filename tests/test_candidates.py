from datetime import date, datetime, timedelta

from app.timeutil import utcnow

import pytest

from app.models import Candidate
from app.services import candidate_docs, candidates
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user
from sqlmodel import select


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
                    updated_at=utcnow() - timedelta(days=100))
    kept = Candidate(property_id=property_.id, name="Kept", status="visit",
                     updated_at=utcnow() - timedelta(days=100))
    session.add_all([old, kept])
    session.commit()
    assert candidates.purge_closed(session, property_.id) == 1
    assert [row.name for row in session.exec(select(Candidate)).all()] == ["Kept"]


def test_pages(client_for, session, home):
    owner, property_ = home
    client = client_for(owner)
    base = f"/properties/{property_.id}/candidates"
    assert "Aucun candidat" in client.get(base).text
    response = client.post(base, data={"name": "Léa Petit", "income": "1800", "status": "visit", "guarantee": "visale"},
                           follow_redirects=False)
    assert response.status_code == 303
    row = session.exec(select(Candidate)).one()
    page = client.get(base).text
    assert "Léa Petit" in page and "× 3,3" in page and "550,00" in page
    # One panel per candidate, opened from its row: documents, guarantors, letters and edit form together.
    assert f'data-dialog-open="docs-{row.id}"' in page
    panel = page.split(f'<dialog class="side-panel" id="docs-{row.id}"')[1].split("</dialog>")[0]
    for part in ("Pièces", "Courriers", "Garants", f"Modifier Léa Petit", f'action="{base}/{row.id}/documents"'):
        assert part in panel
    assert page.count("Modifier Léa Petit") == 1  # no more separate edit block below the table
    client.post(f"{base}/{row.id}", data={"status": "accepted"})
    session.refresh(row)
    assert row.status == "accepted"
    assert client.post(base, data={"name": ""}).status_code == 400
    client.post(f"{base}/{row.id}/delete")
    assert len(session.exec(select(Candidate)).all()) == 0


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
    # Identity, job, tax notice; the current home is optional (« Domicile actuel, facultatif »).
    assert empty["done"] == 0 and empty["total"] == 3 and not empty["complete"]
    assert all(item.optional for item in tenant[1].items) and not any("Domicile" in label for label in empty["missing"])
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
    row = session.exec(select(Candidate)).one()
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


def test_guarantors_income_ratio_and_their_own_checks(session, client_for, home):
    owner, property_ = home
    client = client_for(owner)
    base = f"/properties/{property_.id}/candidates"
    client.post(base, data={"name": "Tom Étudiant", "email": "tom@example.org"})
    row = session.exec(select(Candidate)).one()
    page = client.get(base).text
    assert "Pas de revenus renseignés" in page and "Demander un garant par e-mail" in page
    assert client.post(f"{base}/{row.id}/guarantors", data={"name": ""}).status_code == 400
    client.post(f"{base}/{row.id}/guarantors", data={"name": "Anne Étudiant", "relation": "mère", "income": "1 400"})
    client.post(f"{base}/{row.id}/guarantors", data={"name": "Paul Étudiant", "income": "1 000"})
    session.refresh(row)
    assert row.guarantee == "person"
    owner_lists = candidate_docs.lists(owner)
    listed = candidates.list_for(session, property_, 55000, *owner_lists)[0]
    assert listed["guarantors_income"] == 240000 and round(listed["ratio_with"], 2) == 4.36
    assert not listed["ask_guarantor"] and listed["docs"]["total"] == 3 + 5 * 2
    anne, paul = listed["guarantors"]
    page = client.get(base).text
    assert "400,00 €" in page and "× 4,4" in page and "Garant : Anne Étudiant" in page
    # each guarantor is checked separately; the candidate on the parents' tax notice counts once
    tenant, guarantor = owner_lists
    keys = [f"g{anne.id}:{guarantor[0].items[0].label}", f"g{paul.id}:{guarantor[0].items[0].label}",
            tenant[3].items[1].key]
    client.post(f"{base}/{row.id}/documents", data={"doc": keys})
    assert candidates.checked(row) == set(keys)
    client.post(f"{base}/{row.id}/guarantors/{paul.id}/delete")
    session.refresh(row)
    assert candidates.checked(row) == {keys[0], keys[2]}


def test_default_lists_ask_for_school_certificate_rib_and_validity():
    assert "certificat de scolarité" in candidate_docs.DEFAULT_TENANT
    assert "RIB" in candidate_docs.DEFAULT_TENANT and "moins de 3 mois" in candidate_docs.DEFAULT_TENANT
    assert "Attestation sur l’honneur de se porter garant" in candidate_docs.DEFAULT_GUARANTOR
    assert "Étudiant" not in candidate_docs.DEFAULT_GUARANTOR
    assert candidate_docs.forbidden("RIB (facultatif)") == [] and candidate_docs.forbidden("RIB") == ["RIB"]


def test_guarantor_request_explains_why(home):
    owner, _ = home
    _, guarantor = candidate_docs.lists(owner)
    poor = Candidate(property_id=1, name="Léa Petit", income_cents=110000)
    text = candidate_docs.guarantor_request(poor, "Studio", 55000, guarantor)
    assert text.startswith("Bonjour Léa,") and "2,0 fois le loyer" in text and "au moins 3 fois" in text
    assert "Visale" in text and "Attestation sur l’honneur" in text and "Pièce d’identité" in text
    student = Candidate(property_id=1, name="Tom")
    assert "pas apparaître de revenus" in candidate_docs.guarantor_request(student, "Studio", 55000, guarantor)


def test_emails_follow_occupation_visit_documents_and_are_signed(home):
    from datetime import datetime

    owner, _ = home
    tenant, guarantor = candidate_docs.lists(owner)
    sign = candidate_docs.signature("Claire Martin", "06 12 34 56 78", "claire@example.org")
    now = datetime(2026, 12, 7, 10, 0)
    apprentice = Candidate(property_id=1, name="Léo Roux", occupation="apprentice", income_cents=90000,
                           status="visited", visit_at=datetime(2026, 12, 5, 18, 30))
    text = candidate_docs.guarantor_request(apprentice, "Studio", 55000, guarantor, tenant, set(), sign, now)
    assert "En alternance" in text and "1,6 fois le loyer" in text
    assert "Merci d’avoir visité le logement « Studio » le 05/12/2026" in text
    assert "pas encore reçu les pièces de votre propre dossier" in text
    assert text.endswith("Bien cordialement,\n\nClaire Martin\nTél. 06 12 34 56 78\nclaire@example.org")
    some = {tenant[0].items[0].key}
    text = candidate_docs.guarantor_request(apprentice, "Studio", 55000, guarantor, tenant, some, sign, now)
    assert "J’ai bien reçu une partie de votre dossier" in text and "pas encore reçu" not in text
    coming = Candidate(property_id=1, name="Ana", occupation="cdd", income_cents=120000, status="visit",
                       visit_at=datetime(2026, 12, 9, 17, 0))
    text = candidate_docs.guarantor_request(coming, "Studio", 55000, guarantor, sign=sign, now=now)
    assert "visite du 09/12/2026 à 17h00" in text and "CDD, intérim ou missions" in text
    student = Candidate(property_id=1, name="Tom", occupation="student")
    assert "fréquent pendant les études" in candidate_docs.guarantor_request(student, "Studio", 55000, guarantor)
    missing = candidate_docs.missing_request(coming, "Studio", ["RIB"], sign, now)
    assert "- RIB" in missing and missing.endswith("claire@example.org")


def test_occupation_is_saved_and_shown(session, client_for, home):
    owner, home_ = home
    client = client_for(owner)
    client.post(f"/properties/{home_.id}/candidates",
                data={"name": "Inès Garcia", "email": "ines@example.org", "occupation": "student"})
    row = session.exec(select(Candidate)).one()
    assert row.occupation == "student"
    page = client.get(f"/properties/{home_.id}/candidates").text
    assert "Étudiant</small>" in page and "un garant peut être exigé" in page
    assert client.post(f"/properties/{home_.id}/candidates", data={"name": "X", "occupation": "pirate"}).status_code == 400


def test_combined_situations_fit_the_documents_and_the_e_mails(home):
    owner, _ = home
    tenant, guarantor = candidate_docs.lists(owner)
    mixed = Candidate(property_id=1, name="Zoé", occupation="student,apprentice,cdd", income_cents=80000)
    assert candidate_docs.occupations_of(mixed) == ["cdd", "apprentice", "student"]
    assert candidate_docs.occupation_label(mixed) == "CDD + Alternance / apprentissage + Étudiant"
    assert candidate_docs.guarantor_allowed(mixed)
    mine = candidate_docs.for_candidate(tenant, mixed)
    jobs = next(section for section in mine if section.title == "Situation professionnelle")
    assert not jobs.one_of
    assert [item.label.split(" :")[0] for item in jobs.items] == ["Salarié", "Alternant ou apprenti", "Étudiant"]
    # Each situation counts as one document, the job keys are those of the full list.
    progress = candidate_docs.progress(mixed, {jobs.items[0].key}, mine, guarantor)
    assert any(label.startswith("Étudiant : certificat de scolarité ou carte d’étudiant de l’année en cours (")
               for label in progress["missing"])
    # The apprentice's contract and each month's payslip count one by one.
    assert progress["total"] == candidate_docs.progress(mixed, set(), tenant, guarantor)["total"] + 5
    reason = candidate_docs.guarantor_reason(mixed, 55000)
    assert reason.startswith("Vous cumulez un CDD, une alternance et des études")
    # No situation, or « Autre »: the « selon le cas » section stays.
    assert candidate_docs.for_candidate(tenant, Candidate(property_id=1, name="A", occupation="other")) == tenant
    # Visale: optional, asked once the candidate chose it.
    visale = next(item for section in tenant for item in section.items if "Visale" in item.label)
    assert visale.optional
    chosen = candidate_docs.for_candidate(tenant, Candidate(property_id=1, name="B", guarantee="visale"))
    assert not next(item for section in chosen for item in section.items if item.key == visale.key).optional
    text = candidate_docs.missing_request(mixed, "Studio", ["RIB"])
    assert "garantie Visale" in text and "pèse moins dans le dossier qu’un véritable garant" in text
    assert "renforce nettement" not in candidate_docs.missing_request(
        Candidate(property_id=1, name="C", guarantee="person"), "Studio", ["RIB"])
    temp = Candidate(property_id=1, name="D", occupation="temp")
    assert [item.label.split(" :")[0] for section in candidate_docs.for_candidate(tenant, temp)
            if section.title == "Situation professionnelle" for item in section.items] == [
        "Intérim, missions ou petits boulots"]


def test_several_situations_are_saved_from_checkboxes(session, client_for, home):
    owner, home_ = home
    client = client_for(owner)
    client.post(f"/properties/{home_.id}/candidates",
                data={"name": "Zoé", "occupation": ["student", "cdd"]})
    row = session.exec(select(Candidate)).one()
    assert row.occupation == "cdd,student"
    page = client.get(f"/properties/{home_.id}/candidates").text
    assert "CDD + Étudiant</small>" in page and "Pièces adaptées à" in page


def test_e_mails_name_the_property_by_its_kind(session, home):
    from types import SimpleNamespace

    flat = SimpleNamespace(kind="apartment", name="17 av Jean Rieux")
    assert candidate_docs.place(flat) == "mon appartement « 17 av Jean Rieux »"
    assert candidate_docs.place(SimpleNamespace(kind="parking", name="Place 76")) == "ma place de parking « Place 76 »"
    candidate = Candidate(property_id=1, name="Marie Exemple", status="visited")
    text = candidate_docs.guarantor_request(candidate, candidate_docs.place(flat), 69000, [])
    assert "Merci d’avoir visité mon appartement « 17 av Jean Rieux » et pour votre candidature." in text
    assert "également acceptée, mais pèse moins dans le dossier qu’un véritable garant" in text


def test_a_candidate_guarantor_can_be_edited_and_keeps_their_checks(client_for, session, home):
    from app.models import CandidateGuarantor

    owner, property_ = home
    candidate = Candidate(property_id=property_.id, name="Tom Durand", guarantee="person")
    session.add(candidate)
    session.commit()
    person = candidates.add_guarantor(session, candidate, {"name": "Anne Durand", "income": "3 000"})
    candidate.checklist = f'["g{person.id}:Pièce d’identité en cours de validité (recto verso)"]'
    session.add(candidate)
    session.commit()
    client = client_for(owner)
    page = client.get(f"/properties/{property_.id}/candidates").text
    assert f"/guarantors/{person.id}\"" in page
    url = f"/properties/{property_.id}/candidates/{candidate.id}/guarantors/{person.id}"
    response = client.post(url, data={"name": "Anne Durand", "relation": "mère", "income": "5 000,00",
                                      "phone": "0611223344", "email": "anne@example.org"}, follow_redirects=False)
    assert response.status_code == 303
    session.refresh(person)
    assert (person.relation, person.income_cents, person.phone) == ("mère", 500000, "0611223344")
    session.refresh(candidate)
    assert candidates.checked(candidate) == {f"g{person.id}:Pièce d’identité en cours de validité (recto verso)"}
    assert client.post(url, data={"name": ""}).status_code == 400
    assert client.post(url, data={"name": "A", "email": "x"}).status_code == 400
    assert client.post(f"/properties/{property_.id}/candidates/{candidate.id}/guarantors/999",
                       data={"name": "A"}).status_code == 404
    assert session.get(CandidateGuarantor, person.id).name == "Anne Durand"
