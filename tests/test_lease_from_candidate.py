"""Lease of a retained candidate: draft and lease to sign, IRL of the 3rd quarter, TEOM, entry steps."""

from dataclasses import replace
from datetime import date

import pytest
from sqlmodel import select

from app.models import Candidate, CandidateGuarantor, LeaseGuarantee, Task, Tenant
from app.routes import landlord
from app.services import lease_doc, lease_entry
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user


@pytest.fixture
def flat(session, tmp_path, monkeypatch):
    monkeypatch.setattr(landlord, "settings", replace(landlord.settings, data_dir=tmp_path, library_dir=tmp_path / "library"))
    owner = create_user(session, "Claire Martin")
    values = parse_property_form({"kind": "apartment", "name": "T2", "address": "3 rue des Lilas, Toulouse"}, owner, session)
    property_ = create_property(session, owner.id, values)
    property_.surface_m2, property_.is_furnished = 41.0, True
    session.add(property_)
    session.commit()
    return owner, property_


def _text(pdf: bytes) -> str:
    """The text of a PDF of simple_pdf, lines joined with spaces."""
    import re

    text = " ".join(part.decode("cp1252") for part in re.findall(rb"\((.*?)\) Tj", pdf, re.S))
    return text.replace("\\(", "(").replace("\\)", ")").replace("'", "’")


def _bold(pdf: bytes) -> str:
    """The text printed in bold (font F2)."""
    import re

    text = " ".join(part.decode("cp1252") for part in re.findall(rb"/F2 [0-9.]+ Tf [0-9. ]+Td \((.*?)\) Tj", pdf, re.S))
    return text.replace("\\(", "(").replace("\\)", ")").replace("'", "’")


def _tenant(session, property_, start=date(2026, 9, 15)):
    return save_tenant(session, property_.id, {
        "name": "Léa Petit", "email": "lea@example.org", "rent_cents": 44070, "charges_cents": 3000,
        "deposit_cents": 88140, "lease_start": start,
    })


def test_amounts_are_written_in_french_words():
    assert lease_doc.euros_in_words(44070) == "quatre cent quarante euros et soixante-dix centimes"
    assert lease_doc.euros_in_words(128000) == "mille deux cent quatre-vingts euros"
    assert lease_doc.euros_in_words(7100) == "soixante et onze euros"
    assert lease_doc.euros_in_words(20000) == "deux cents euros"
    assert lease_doc.euros_in_words(8008000) == "quatre-vingt mille quatre-vingts euros"
    assert lease_doc.euros_in_words(100) == "un euro"


def test_irl_quarter_defaults_to_the_latest_third_quarter():
    assert lease_doc.default_irl_quarter(date(2026, 9, 1)) == "3e trimestre 2025"
    assert lease_doc.default_irl_quarter(date(2026, 10, 15)) == "3e trimestre 2026"
    assert lease_doc.default_irl_quarter(date(2027, 1, 1)) == "3e trimestre 2026"


def test_first_rent_is_prorated_and_paid_with_the_deposit(session, flat):
    _, property_ = flat
    first = lease_doc.first_period(_tenant(session, property_))
    # 16 days of 30: 440,70 × 16 / 30 = 235,04 ; 30 × 16 / 30 = 16,00
    assert (first["days"], first["rent"], first["charges"]) == (16, 23504, 1600)
    assert first["at_signing"] == 23504 + 1600 + 88140


def test_draft_and_final_lease_differ(session, flat):
    owner, property_ = flat
    tenant = _tenant(session, property_)
    options = lease_doc.parse_form({"occupation": "Infirmière"}, property_, tenant)
    assert options["teom"] and options["charges_mode"] == "provision" and options["irl_quarter"] == "3e trimestre 2025"
    draft = _text(lease_doc.lease_pdf(owner, property_, tenant, options, final=False))
    final = _text(lease_doc.lease_pdf(owner, property_, tenant, options))
    for text in ("quatre cent quarante euros et soixante-dix centimes", "IRL du 3e trimestre 2025",
                 "Taxe d’enlèvement des ordures ménagères", "Régularisation annuelle en fonction des dépenses",
                 "Infirmière", "deux heures par jour pendant les jours ouvrables", "entre 17 h et 19 h",
                 "décret n° 2015-981"):
        assert text in draft and text in final
    assert "PROJET DE BAIL" in draft and "À prévoir pour la signature" in draft
    assert "Virement à faire au moment de la signature : 1 132,44 €" in draft
    assert "PROJET DE BAIL" not in final and "Paraphes" in final and "Lu et approuvé" in final
    without = lease_doc.parse_form({"teom": "0"}, property_, tenant)
    assert "ordures" not in _text(lease_doc.lease_pdf(owner, property_, tenant, without))


def test_lease_options_are_kept_between_draft_and_final(client_for, session, flat):
    owner, property_ = flat
    tenant = _tenant(session, property_)
    client = client_for(owner)
    base = f"/properties/{property_.id}/tenants/{tenant.id}/lease"
    response = client.post(base, data={"action": "draft", "nationality": "française", "irl_value": "145,77"})
    assert response.headers["content-type"] == "application/pdf" and b"PROJET DE BAIL" in response.content
    assert "projet-bail-2026-09-15" in response.headers["content-disposition"]
    session.refresh(tenant)
    assert lease_doc.load_options(property_, tenant)["nationality"] == "française"
    page = client.get(base)
    assert 'value="française"' in page.text and "Signature et entrée dans les lieux" in page.text
    final = client.post(base, data={"action": "download"})
    assert "française".encode("cp1252") in final.content and b"145,77" in final.content


def test_draft_e_mail_attaches_the_draft(client_for, session, flat, monkeypatch):
    from app.services import mailer

    owner, property_ = flat
    tenant = _tenant(session, property_)
    sent = {}

    def fake(session_, user, to, subject, body, attachments=(), **_):
        sent.update(to=to, subject=subject, body=body, attachments=attachments)
        return "https://mail.google.com/mail/u/0/#drafts"

    monkeypatch.setattr(mailer, "save_draft_as_user", fake)
    client = client_for(owner)
    base = f"/properties/{property_.id}/tenants/{tenant.id}/lease"
    response = client.post(base, data={"action": "mail"}, follow_redirects=False)
    assert response.status_code == 303 and "mailed=" in response.headers["location"]
    assert sent["to"] == ["lea@example.org"] and "1 132,44 €" in sent["body"]
    name, pdf = sent["attachments"][0]
    assert name.startswith("projet-bail") and b"PROJET DE BAIL" in pdf
    assert "Ouvrir le brouillon dans Gmail" in client.get(response.headers["location"]).text


def test_entry_tasks_are_created_once(session, flat):
    owner, property_ = flat
    tenant = _tenant(session, property_)
    assert lease_entry.create_entry_tasks(session, property_, tenant, owner.id) == 6
    assert lease_entry.create_entry_tasks(session, property_, tenant, owner.id) == 0
    titles = [task.title for task in session.exec(select(Task)).all()]
    assert any("virement de 1 132,44 €" in title for title in titles)
    assert any("attestation d’assurance" in title for title in titles)
    assert any("contrat d’électricité" in title for title in titles)
    teom = session.exec(select(Task).where(Task.title.contains("taxe d’ordures"))).one()
    assert teom.due_date == date(2026, 11, 1)


def test_retaining_a_candidate_creates_the_lease(client_for, session, flat):
    owner, property_ = flat
    candidate = Candidate(property_id=property_.id, name="Tom Durand", email="tom@example.org", phone="0601020304",
                          guarantee="visale", occupation="cdi")
    session.add(candidate)
    session.commit()
    session.add(CandidateGuarantor(candidate_id=candidate.id, name="Anne Durand", email="anne@example.org"))
    session.commit()
    client = client_for(owner)
    url = f"/properties/{property_.id}/candidates/{candidate.id}/retain"
    assert client.post(url, data={"lease_start": "", "rent": "600"}).status_code == 400
    response = client.post(url, data={"lease_start": "2026-10-01", "rent": "600", "charges": "40", "deposit": "1200",
                                      "rent_due_day": "5"}, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"].endswith("/lease?retained=1")
    session.refresh(candidate)
    tenant = session.get(Tenant, candidate.tenant_id)
    assert candidate.status == "accepted" and tenant.name == "Tom Durand" and tenant.rent_cents == 60000
    assert tenant.rent_due_day == 5 and tenant.contact_id is not None
    kinds = sorted((row.kind, row.name) for row in session.exec(select(LeaseGuarantee)).all())
    assert kinds == [("person", "Anne Durand"), ("visale", "Action Logement")]
    assert lease_doc.load_options(property_, tenant)["occupation"] == "CDI / fonctionnaire"
    assert len(session.exec(select(Task)).all()) == 7
    assert "Bail créé pour Tom Durand" in client.get(response.headers["location"]).text
    assert client.post(url, data={"lease_start": "2026-10-01", "rent": "600"}).status_code == 400
    assert "préparer le bail" in client.get(f"/properties/{property_.id}/candidates").text


def test_key_clauses_are_in_bold(session, flat):
    owner, property_ = flat
    tenant = _tenant(session, property_)
    bold = _bold(lease_doc.lease_pdf(owner, property_, tenant, lease_doc.parse_form({}, property_, tenant)))
    for text in ("Trimestre de référence pour la révision : IRL du 3e trimestre 2025",
                 "Taxe d’enlèvement des ordures ménagères (TEOM) à payer en plus",
                 "au 1er novembre", "Régularisation annuelle en fonction des dépenses réelles",
                 "défaut de paiement : six semaines", "dépôt de garantie non versé", "défaut d’assurance",
                 "à la signature du bail, puis chaque année", "troubles de voisinage"):
        assert text in bold, text


def test_termination_clause_carries_the_legal_mentions(session, flat):
    owner, property_ = flat
    tenant = _tenant(session, property_)
    text = _text(lease_doc.lease_pdf(owner, property_, tenant, lease_doc.parse_form({}, property_, tenant)))
    for mention in ("article 24 de la loi du 6 juillet 1989", "commissaire de justice", "fonds de solidarité pour le logement",
                    "CCAPEX", "délais de paiement", "décision de justice passée en force de chose jugée", "(article 7 de la loi)"):
        assert mention in text, mention


def test_first_letting_and_furnished_but_not_meuble(session, flat):
    owner, property_ = flat
    tenant = _tenant(session, property_)
    options = lease_doc.parse_form({"furnished": "2", "first_letting": "1", "previous_rent": "600 €",
                                    "furniture_list": "un lit, une armoire"}, property_, tenant)
    assert options["equipped"] and not options["furnished"] and options["duration"] == "3y"
    text = _text(lease_doc.lease_pdf(owner, property_, tenant, options))
    assert "Logement nu (non meublé)" in text and "titre Ier —" in text
    assert "un lit, une armoire" in text and "n’est pas une location meublée" in text
    assert "première location du logement depuis son acquisition" in text and "600 €" not in text
    assert "décret n° 2015-981 du 31 juillet 2015 : literie" not in text and "un mois de loyer" in text
    with pytest.raises(ValueError):
        lease_doc.parse_form({"furnished": "9"}, property_, tenant)


def test_signing_list_names_missing_documents_and_insurance(client_for, session, flat, monkeypatch):
    from app.services import candidates, mailer

    owner, property_ = flat
    candidate = Candidate(property_id=property_.id, name="Tom Durand", email="tom@example.org", occupation="cdi")
    session.add(candidate)
    session.commit()
    client = client_for(owner)
    client.post(f"/properties/{property_.id}/candidates/{candidate.id}/retain",
                data={"lease_start": "2026-10-01", "rent": "600", "charges": "40", "deposit": "600"})
    session.refresh(candidate)
    tenant = session.get(Tenant, candidate.tenant_id)
    signing = lease_entry.signing(session, property_, tenant, owner)
    assert any("Pièce d’identité" in label for label in signing["missing"])
    assert not any("hébergement" in label.lower() for label in signing["missing"])
    assert any("obligatoire le jour de la signature" in item for item in signing["items"])
    assert any("1 240,00 €" in item for item in signing["items"])
    base = f"/properties/{property_.id}/tenants/{tenant.id}/lease"
    draft = _text(client.post(base, data={"action": "draft"}).content)
    assert "pièces encore manquantes de votre dossier" in draft and "Déroulé de la signature" in draft
    assert "obligatoire le jour de la signature du bail" in draft and "Remise des clés" not in draft
    sent = {}
    monkeypatch.setattr(mailer, "save_draft_as_user",
                        lambda session_, user, to, subject, body, attachments=(), **_: sent.update(body=body) or None)
    client.post(base, data={"action": "mail"})
    assert "Déroulé de la signature" in sent["body"] and "Pièce d’identité" in sent["body"]
    assert "obligatoire le jour de la signature" in sent["body"]
    page = client.get(base).text
    assert "Pièces du dossier encore manquantes" in page
    # Once every document is checked, nothing is listed as missing.
    tenant_list, guarantor_list = __import__("app.services.candidate_docs", fromlist=["x"]).lists(owner)
    keys = [item.key for section in tenant_list for item in section.items]
    candidates.set_documents(session, candidate, keys, tenant_list, guarantor_list)
    assert lease_entry.missing_documents(session, property_, tenant, owner) == []
