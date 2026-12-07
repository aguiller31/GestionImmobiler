"""Clauses taken from the example leases: standard ones always printed, the others as options,
and the bail mobilité."""

from datetime import date

import pytest

from app.models import Property, Tenant, User
from app.services import lease_doc, surety_docs
from tests.test_lease_from_candidate import _bold, _text
from tests.test_surety_docs import retained  # noqa: F401  (fixture)


def _lease(furnished=True, deposit=120000):
    landlord = User(username="claire", first_name="Claire", last_name="Martin", email="claire@example.org")
    property_ = Property(id=1, owner_id=1, name="T2", address="3 rue des Lilas, Toulouse", kind="apartment",
                         surface_m2=32.0, is_furnished=furnished)
    tenant = Tenant(id=1, property_id=1, name="Tom Durand", rent_cents=60000, charges_cents=4000,
                    deposit_cents=deposit, lease_start=date(2026, 10, 1))
    return landlord, property_, tenant, lease_doc.defaults(property_, tenant)


def test_standard_clauses_are_always_in_the_lease():
    landlord, property_, tenant, options = _lease()
    text = _text(lease_doc.lease_pdf(landlord, property_, tenant, options))
    for words in ("Honoraires de location", "sans intermédiaire rémunéré", "au moins huit mois par an",
                  "détecteur de fumée", "laisse exécuter les travaux urgents", "chien de première catégorie",
                  "dégradations du mobilier", "dossier technique amiante",
                  "Il ne perce ni le carrelage ni la faïence"):  # checked by default
        assert words in text, words
    for words in ("Usage mixte", "jardin privatif", "voie électronique", "Complément de loyer",
                  "Majoration du loyer", "économies de charges", "bail mobilité"):
        assert words not in text, words


def test_optional_clauses_follow_the_form(retained):  # noqa: F811
    client, _, property_, tenant = retained
    base = f"/properties/{property_.id}/tenants/{tenant.id}/lease"
    page = client.get(base).text
    assert "Clauses optionnelles" in page and "Bail mobilité" in page and "mutation professionnelle" in page
    form = {key: "1" for key in lease_doc.CLAUSE_FLAGS} | {
        "action": "download", "no_drilling": "0", "rent_complement": "50 € : terrasse de 20 m²",
        "works_increase": "30 € par mois", "works_decrease": "20 € par mois pendant 6 mois",
        "savings_contribution": "10 € par mois pendant 15 ans"}
    text = _text(client.post(base, data=form).content)
    for words in ("Usage mixte professionnel et d’habitation", "ramoner les conduits", "jardin privatif",
                  "voie électronique", "Complément de loyer : 50 € : terrasse", "article 17-1 II",
                  "article 6 a de la loi", "article 23-1 de la loi"):
        assert words in text, words
    assert "Il ne perce ni le carrelage" not in text
    # Alone, the tenant has no colocation insurance clause.
    assert "pour le compte des colocataires" not in text
    options = lease_doc.load_options(property_, tenant)
    assert options["garden"] and not options["no_drilling"]


def test_colocation_clauses():
    landlord, property_, tenant, options = _lease()
    options["roommate_insurance"] = True
    text = _text(lease_doc.lease_pdf(landlord, property_, tenant, options, cotenants=["Léa Petit"]))
    assert "au plus tard six mois après cette date" in text and "identifie le colocataire" in text
    assert "au départ du dernier colocataire" in text and "pour le compte des colocataires" in text


def test_bail_mobilite():
    landlord, property_, tenant, options = _lease(deposit=0)
    form = {"furnished": "1", "duration": "mob", "mobility_months": "6", "mobility_reason": "stage"}
    options = lease_doc.parse_form(form, property_, tenant)
    pdf = lease_doc.lease_pdf(landlord, property_, tenant, options)
    text, bold = _text(pdf), _bold(pdf)
    assert "Contrat de location — bail mobilité" in text and "titre Ier ter" in text
    assert "Durée : 6 mois" in bold and "ni renouvelable ni reconduit" in bold
    assert "justifie, à la date de prise d’effet, être en stage" in text
    assert "Le bailleur ne peut pas donner congé en cours de bail" in text
    assert "ne peut pas être révisé en cours de bail" in text and "article 25-16" in text
    assert "Aucun dépôt de garantie ne peut être exigé" in text and "dépôt de garantie non versé" not in text
    assert "Taxe d’enlèvement des ordures ménagères" not in text  # included in the flat-rate charges
    assert surety_docs.default_limit(tenant, options) == 64000 * 6
    with pytest.raises(ValueError, match="meublés"):
        lease_doc.parse_form(dict(form, furnished="0"), property_, tenant)
    with pytest.raises(ValueError, match="1 à 10 mois"):
        lease_doc.parse_form(dict(form, mobility_months="12"), property_, tenant)
    tenant.deposit_cents = 120000
    with pytest.raises(ValueError, match="aucun dépôt"):
        lease_doc.parse_form(form, property_, tenant)
