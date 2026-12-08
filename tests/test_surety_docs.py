"""Information sheets and guarantor's deed, prefilled, to fill in and sign before the lease."""

from dataclasses import replace
from datetime import date

import pytest

from app.models import Candidate, CandidateGuarantor, LeaseGuarantee, Tenant
from app.routes import landlord
from app.services import lease_doc, lease_entry, surety_docs
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user
from tests.test_lease_from_candidate import _bold, _text


@pytest.fixture
def retained(client_for, session, tmp_path, monkeypatch):
    """A flat let to a retained candidate with a guarantor given in the candidate's file."""
    monkeypatch.setattr(landlord, "settings", replace(landlord.settings, data_dir=tmp_path, library_dir=tmp_path / "library"))
    owner = create_user(session, "Claire Martin")
    values = parse_property_form({"kind": "apartment", "name": "T2", "address": "3 rue des Lilas, Toulouse"}, owner, session)
    property_ = create_property(session, owner.id, values)
    candidate = Candidate(property_id=property_.id, name="Tom Durand", email="tom@example.org", phone="0601020304",
                          occupation="student", income_cents=90000, guarantee="person")
    session.add(candidate)
    session.commit()
    session.add(CandidateGuarantor(candidate_id=candidate.id, name="Anne Durand", relation="mère",
                                   email="anne@example.org", phone="0611223344", income_cents=320000))
    session.commit()
    client = client_for(owner)
    client.post(f"/properties/{property_.id}/candidates/{candidate.id}/retain",
                data={"lease_start": "2026-10-01", "rent": "600", "charges": "40", "deposit": "600"})
    session.refresh(candidate)
    return client, owner, property_, session.get(Tenant, candidate.tenant_id)


def test_guarantor_is_prefilled_from_the_lease_and_the_candidate_file(session, retained):
    _, _, _, tenant = retained
    guarantee = session.exec(__import__("sqlmodel").select(LeaseGuarantee).where(LeaseGuarantee.kind == "person")).one()
    guarantee.address = "8 avenue des Pins, Albi"
    session.add(guarantee)
    session.commit()
    (surety,) = surety_docs.sureties(session, tenant)
    assert (surety.name, surety.address, surety.phone) == ("Anne Durand", "8 avenue des Pins, Albi", "0611223344")
    assert (surety.income_cents, surety.relation) == (320000, "mère")
    # A guarantor of the candidate's file not (yet) on the lease is listed too.
    candidate = session.exec(__import__("sqlmodel").select(Candidate)).one()
    session.add(CandidateGuarantor(candidate_id=candidate.id, name="Paul Durand"))
    session.commit()
    assert [s.name for s in surety_docs.sureties(session, tenant)] == ["Anne Durand", "Paul Durand"]


def test_info_sheets_hold_what_is_known_and_blanks_for_the_rest(session, retained):
    _, owner, property_, tenant = retained
    options = lease_doc.load_options(property_, tenant)
    text = _text(surety_docs.info_sheets_pdf(session, owner, property_, tenant, options))
    assert "Fiche de renseignements du locataire" in text and "Fiche de renseignements de la caution" in text
    assert "Tom Durand" in text and "tom@example.org" in text and "900,00 €" in text and "Étudiant" in text
    assert "Anne Durand" in text and "3 200,00 €" in text and "lien : mère" in text
    assert "Lu et approuvé, je certifie la pleine exactitude" in text and surety_docs.BLANK in text
    assert "Sécurité sociale" not in text


def test_surety_act_restates_rent_and_revision_and_must_be_signed_by_hand(session, retained):
    _, owner, property_, tenant = retained
    options = lease_doc.load_options(property_, tenant)
    (surety,) = surety_docs.sureties(session, tenant)
    pdf = surety_docs.surety_act_pdf(owner, property_, tenant, options, surety)
    text, bold = _text(pdf), _bold(pdf)
    assert "caution solidaire de Tom Durand pour les obligations résultant du bail" in text
    assert "3 rue des Lilas, Toulouse" in text and "Claire Martin" in text
    assert "loyer de six cents euros, soit 600,00 € par mois (hors charges ; provision pour charges de 40,00 €" in text
    assert "révisé annuellement tous les 1er octobre" in text and "publié par l’INSEE au 3e trimestre 2025" in text
    # No amount set on the guarantee: rent and charges over the first term (3 years).
    assert surety_docs.default_limit(tenant, options) == 64000 * 36
    assert "dans la limite de vingt-trois mille quarante euros, soit 23 040,00 €, en principal et accessoires" in text
    assert "durée indéterminée" in text and "avant-dernier alinéa de l’article 22-1" in text
    assert "résilier unilatéralement" in text and "article 2297 du code civil" in text
    assert "bénéfices de discussion ou de division" in text and surety_docs.OFFICIAL_MODEL in text
    assert "signé à la main par la caution" in bold and "Signature de la caution, à la main" in bold
    guarantee = session.exec(__import__("sqlmodel").select(LeaseGuarantee).where(LeaseGuarantee.kind == "person")).one()
    guarantee.limit_cents, guarantee.ends_on = 1000000, date(2029, 9, 30)
    session.add(guarantee)
    session.commit()
    (surety,) = surety_docs.sureties(session, tenant)
    text = _text(surety_docs.surety_act_pdf(owner, property_, tenant, options, surety))
    assert "soit 10 000,00 €" in text and "durée déterminée, jusqu’au 30/09/2029" in text


def test_signing_list_draft_and_e_mail_ask_for_the_signed_forms(session, retained, monkeypatch):
    from app.services import mailer

    client, owner, property_, tenant = retained
    signing = lease_entry.signing(session, property_, tenant, owner)
    surety_item = next(item for item in signing["items"] if item.startswith("Pour Anne Durand"))
    assert surety_item in signing["strong"] and surety_docs.HAND_SIGNED in surety_item
    assert any("fiche de renseignements de chaque locataire" in item for item in signing["items"])
    base = f"/properties/{property_.id}/tenants/{tenant.id}/lease"
    draft = client.post(base, data={"action": "draft"}).content
    assert "signé à la main par la caution" in _bold(draft)
    final = client.post(base, data={"action": "download"}).content
    assert "L’acte de cautionnement est signé à la main par la caution" in _bold(final)
    sent = {}
    monkeypatch.setattr(mailer, "save_draft_as_user",
                        lambda session_, user, to, subject, body, attachments=(), **_: sent.update(
                            body=body, names=[name for name, _ in attachments]) or None)
    client.post(base, data={"action": "mail"})
    assert sent["names"][0].startswith("projet-bail")
    assert sent["names"][1:] == ["fiches-renseignements-tom-durand.pdf", "acte-cautionnement-anne-durand.pdf"]
    assert "SIGNÉ À LA MAIN" in sent["body"] and "simulateur/calcul/ActeCautionnement" in sent["body"]
    page = client.get(base).text
    assert "Acte de cautionnement de Anne Durand" in page and "à signer à la main par la caution" in page
    assert "simulateur/calcul/ActeCautionnement" in page
    tasks = [title for title, _ in lease_entry.entry_titles(session, property_, tenant)]
    assert any(title.startswith("Caution Anne Durand") for title in tasks)


def test_forms_are_downloaded_by_the_owner_only(client_for, session, retained):
    client, _, property_, tenant = retained
    (surety,) = surety_docs.sureties(session, tenant)
    base = f"/properties/{property_.id}/tenants/{tenant.id}/lease"
    sheets = client.get(f"{base}/info-sheets")
    assert sheets.status_code == 200 and sheets.headers["content-type"] == "application/pdf"
    act = client.get(f"{base}/surety/{surety.key}")
    assert act.status_code == 200 and b"%PDF" in act.content[:8]
    assert client.get(f"{base}/surety/g999").status_code == 404
    stranger = client_for(create_user(session, "Marc Bernard"))
    assert stranger.get(f"{base}/info-sheets").status_code == 404


def test_parts_of_a_guarantor_forms_can_be_left_blank(session, retained, monkeypatch):
    from app.services import mailer

    client, owner, property_, tenant = retained
    (surety,) = surety_docs.sureties(session, tenant)
    base = f"/properties/{property_.id}/tenants/{tenant.id}/lease"
    assert "Pré-remplissage pour Anne Durand" in client.get(base).text
    # Keep only the address and the rent: income, contact, relation, amount and duration left blank.
    response = client.post(f"{base}/surety/{surety.key}/prefill", data={"prefill": ["address", "rent"]},
                           follow_redirects=False)
    assert response.status_code == 303 and "prefill=1" in response.headers["location"]
    options = lease_doc.load_options(property_, tenant)
    (surety,) = surety_docs.sureties(session, tenant, options)
    assert surety.blank == {"contact", "relation", "income", "limit", "duration"}
    sheets = _text(surety_docs.info_sheets_pdf(session, owner, property_, tenant, options))
    assert "3 200,00 €" not in sheets and "0611223344" not in sheets and "lien : mère" not in sheets
    act = _text(client.get(f"{base}/surety/{surety.key}").content)
    assert "six cents euros, soit 600,00 € par mois" in act and "23 040,00 €" not in act
    assert "(en toutes lettres), soit" in act and "indéterminée, ou déterminée : préciser" in act
    # Saving the lease form keeps the choice, and the e-mail attaches the same forms.
    client.post(base, data={"action": "draft"})
    sent = {}
    monkeypatch.setattr(mailer, "save_draft_as_user",
                        lambda session_, user, to, subject, body, attachments=(), **_: sent.update(
                            files=dict(attachments)) or None)
    client.post(base, data={"action": "mail"})
    assert "23 040,00 €" not in _text(sent["files"]["acte-cautionnement-anne-durand.pdf"])
    assert "Pré-remplissage enregistré" in client.get(f"{base}?prefill=1").text
    # Everything checked again: prefilled.
    client.post(f"{base}/surety/{surety.key}/prefill", data={"prefill": list(surety_docs.PREFILL)})
    (surety,) = surety_docs.sureties(session, tenant, lease_doc.load_options(property_, tenant))
    assert surety.blank == set()
    assert client.post(f"{base}/surety/g999/prefill", data={}).status_code == 404
