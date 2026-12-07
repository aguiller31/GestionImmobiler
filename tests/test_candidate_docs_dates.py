"""Documents dated from today: one box per month of payslip, earliest dates, tax notice years."""

from datetime import date

import pytest

from app.models import Candidate, CandidateGuarantor
from app.services import candidate_docs, candidates
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user

DECEMBER = date(2026, 12, 7)


def _item(sections, start):
    return next(item for section in sections for item in section.items if item.label.startswith(start))


def test_payslips_are_asked_month_by_month_before_the_current_month():
    tenant, guarantor = candidate_docs.parse(candidate_docs.DEFAULT_TENANT, "t", DECEMBER), \
        candidate_docs.parse(candidate_docs.DEFAULT_GUARANTOR, "g", DECEMBER)
    salaried = _item(tenant, "Salarié")
    assert salaried.label == ("Salarié : contrat de travail ou attestation d’employeur de moins d’un mois (du "
                              "07/11/2026 ou après), et bulletins de salaire de novembre, octobre et septembre 2026")
    assert [part.label for part in salaried.parts] == [
        "Contrat de travail ou attestation d’employeur de moins d’un mois (du 07/11/2026 ou après)",
        "Bulletin de salaire de novembre 2026", "Bulletin de salaire d’octobre 2026",
        "Bulletin de salaire de septembre 2026"]
    # Keys: the line's own key, then the month; the guarantor's list has the same parts.
    assert salaried.parts[1].key == "t:" + salaried.key[2:] + "#2026-11"
    assert [part.label for part in _item(guarantor, "Salarié").parts] == [part.label for part in salaried.parts]
    jobseeker = _item(tenant, "Demandeur d’emploi")
    assert [part.label for part in jobseeker.parts][1:] == [
        "Avis de paiement des allocations de novembre 2026", "Avis de paiement des allocations d’octobre 2026",
        "Avis de paiement des allocations de septembre 2026"]
    assert [part.label for part in _item(tenant, "Indépendant").parts][1:] == ["Bilan 2025", "Bilan 2024"]
    # An alternative stays one document, dated.
    renting = _item(tenant, "Locataire")
    assert not renting.parts and "quittances de loyer de novembre, octobre et septembre 2026 ou attestation" in renting.label


def test_months_cross_the_year_and_other_dates_follow_today():
    january = candidate_docs.parse(candidate_docs.DEFAULT_TENANT, "t", date(2027, 1, 15))
    assert [part.label for part in _item(january, "Salarié").parts][1:] == [
        "Bulletin de salaire de décembre 2026", "Bulletin de salaire de novembre 2026",
        "Bulletin de salaire d’octobre 2026"]
    assert "des 6 derniers mois (juillet à décembre 2026)" in _item(january, "Intérim").label
    assert "de moins de 3 mois (du 15/10/2026 ou après)" in _item(january, "Hébergé").label
    assert "(2026-2027)" in _item(january, "Étudiant").label
    assert candidate_docs.months_phrase([date(2027, 1, 1), date(2026, 12, 1), date(2026, 11, 1)]) == \
        "janvier 2027, décembre et novembre 2026"
    # The tax notice of the year arrives in the summer: the previous one is the latest until September.
    august = candidate_docs.parse(candidate_docs.DEFAULT_TENANT, "t", date(2026, 8, 20))
    assert _item(august, "Avis d’imposition").label == "Avis d’imposition 2025 (revenus 2024) ou 2024 (revenus 2023), complet"
    assert _item(january, "Avis d’imposition").label == "Avis d’imposition 2026 (revenus 2025) ou 2025 (revenus 2024), complet"
    assert "avis d’imposition 2026 (revenus 2025) de ce foyer" in _item(january, "Rattaché").label


def test_progress_lists_the_months_still_missing(session):
    owner = create_user(session, "Claire Martin")
    values = parse_property_form({"kind": "apartment", "name": "Studio", "address": "12 rue du Capitole, Toulouse"},
                                 owner, session)
    property_ = create_property(session, owner.id, values)
    candidate = Candidate(property_id=property_.id, name="Tom Durand", occupation="cdi", guarantee="person")
    session.add(candidate)
    session.commit()
    anne = CandidateGuarantor(candidate_id=candidate.id, name="Anne Durand")
    session.add(anne)
    session.commit()
    tenant, guarantor = candidate_docs.lists(owner, DECEMBER)
    mine = candidate_docs.for_candidate(tenant, candidate)
    salaried = _item(mine, "Salarié")
    hers = _item(candidate_docs.for_guarantor(guarantor, anne.id), "Salarié")
    assert hers.parts[1].key.startswith(f"g{anne.id}:") and hers.parts[1].key.endswith("#2026-11")
    october = date(2026, 11, 3)  # keys of a month no longer asked are dropped when saving
    stale = _item(candidate_docs.for_candidate(candidate_docs.lists(owner, october)[0], candidate), "Salarié").parts[-1]
    keys = [salaried.parts[0].key, salaried.parts[2].key, salaried.parts[3].key, stale.key,
            hers.parts[1].key, hers.parts[2].key, hers.parts[3].key]
    candidates.set_documents(session, candidate, keys, mine, guarantor)
    assert stale.key not in candidates.checked(candidate)
    progress = candidate_docs.progress(candidate, candidates.checked(candidate), mine, guarantor, [anne])
    assert "Bulletin de salaire de novembre 2026" in progress["missing"]
    assert "Bulletin de salaire d’octobre 2026" not in progress["missing"]
    # The guarantor's section is « selon le cas »: the situation begun lists what it lacks.
    assert "Anne Durand : Contrat de travail ou attestation d’employeur de moins d’un mois (du 07/11/2026 ou après)" \
        in progress["missing"]
    # A line checked as a whole before the boxes existed still counts.
    assert salaried.done({salaried.key}) and not salaried.done({salaried.parts[0].key})


def test_candidates_page_shows_one_box_per_month(client_for, session, monkeypatch):
    class Today(date):
        @classmethod
        def today(cls):
            return DECEMBER

    monkeypatch.setattr(candidate_docs, "date", Today)
    owner = create_user(session, "Claire Martin")
    values = parse_property_form({"kind": "apartment", "name": "Studio", "address": "12 rue du Capitole, Toulouse"},
                                 owner, session)
    property_ = create_property(session, owner.id, values)
    candidate = Candidate(property_id=property_.id, name="Tom Durand", occupation="cdi")
    session.add(candidate)
    session.commit()
    client = client_for(owner)
    page = client.get(f"/properties/{property_.id}/candidates").text
    assert "Bulletin de salaire de novembre 2026" in page and 'class="doc-parts"' in page
    key = _item(candidate_docs.lists(owner, DECEMBER)[0], "Salarié").parts[1].key
    client.post(f"/properties/{property_.id}/candidates/{candidate.id}/documents", data={"doc": [key]})
    session.refresh(candidate)
    assert candidates.checked(candidate) == {key}


@pytest.mark.parametrize("words, expected", [("octobre 2026", "d’octobre 2026"), ("mai 2026", "de mai 2026"),
                                              ("août 2026", "d’août 2026"), ("avril 2026", "d’avril 2026")])
def test_month_names_take_the_elision(words, expected):
    assert candidate_docs.of(words) == expected
