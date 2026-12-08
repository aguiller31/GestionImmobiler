"""Clauses taken from the example leases: standard ones always printed, the others as options,
and the bail mobilité."""

from datetime import date

import pytest

from app.models import Property, Tenant, User
from app.services import lease_doc, surety_docs
from tests.test_lease_from_candidate import _bold, _text
from tests.test_surety_docs import retained  # noqa: F401  (fixture)


class _Form(dict):
    """A form with repeated fields, as Starlette gives it."""

    def getlist(self, key):
        value = self.get(key, [])
        return value if isinstance(value, list) else [value]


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
                  "voie électronique", "Complément de loyer : 50 € : terrasse", "délai d’un an à compter de la signature",
                  "Majoration du loyer en cours de bail", "Diminution de loyer en cours de bail", "économies de charges",
                  "gouttières", "piscine", "trottoir", "assainissement individuel", "principe d’une sous-location",
                  "domicilier au logement", "ramoner les conduits", "pompe à chaleur"):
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
    assert "ne peut pas être révisé en cours de bail" in text and "Forfait de charges mensuel" in text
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


def test_cited_rules_checked_against_service_public():
    """Smoke detector of a furnished home kept by the landlord; no rent supplement for a DPE F or G
    home; no solidarity clause between co-tenants of a bail mobilité (service-public.gouv.fr)."""
    landlord, property_, tenant, options = _lease()
    furnished = _text(lease_doc.lease_pdf(landlord, property_, tenant, options))
    assert "il assure aussi l’entretien et le remplacement du détecteur de fumée" in furnished
    assert "entretient le détecteur de fumée installé par le bailleur" not in furnished
    landlord, property_, tenant, options = _lease(furnished=False, deposit=60000)
    bare = _text(lease_doc.lease_pdf(landlord, property_, tenant, options))
    assert "entretient le détecteur de fumée installé par le bailleur" in bare
    with pytest.raises(ValueError, match="F ou G"):
        lease_doc.parse_form({"dpe_class": "g", "rent_complement": "50 €"}, property_, tenant)
    with pytest.raises(ValueError, match="F ou G"):
        lease_doc.parse_form(_Form({"picks_sent": "1", "dpe_class__pick": ["F"], "rent_complement": "50 €"}),
                             property_, tenant)
    landlord, property_, tenant, options = _lease(deposit=0)
    options.update(duration="mob")
    text = _text(lease_doc.lease_pdf(landlord, property_, tenant, options, cotenants=["Léa Petit"]))
    assert "ne comporte pas de clause de solidarité" in text and "au plus tard six mois" not in text


def test_suggestions_ticked_are_printed_with_what_is_typed():
    landlord, property_, tenant, _ = _lease()
    form = _Form({"picks_sent": "1", "heating__pick": ["individuel", "électrique"], "heating": "radiateurs à inertie",
                  "private_annexes__pick": ["cave", "inconnu"], "works__pick": ["peintures refaites"], "works": "Néant",
                  "payment_method__pick": ["prélèvement"], "clauses__pick": [lease_doc.SUGGESTIONS["clauses"][1][0]],
                  "marital__pick": ["pacsé(e)"], "lot": "12", "tantiemes": "120", "tantiemes_total__pick": ["10 000"]})
    options = lease_doc.parse_form(form, property_, tenant)
    assert options["picks"]["private_annexes"] == ["cave"]  # only known suggestions are kept
    assert lease_doc.field(options, "heating") == "individuel, électrique, radiateurs à inertie"
    assert lease_doc.field(options, "works") == "peintures refaites"
    text = _text(lease_doc.lease_pdf(landlord, property_, tenant, options))
    assert "Chauffage : individuel, électrique, radiateurs à inertie" in text
    assert "par prélèvement" in text and "situation de famille : pacsé(e)" in text
    assert "120/10 000es (cent vingt dix-millièmes)" in text
    assert "Les vélos et poussettes sont rangés" in text and "peintures refaites" in text
    # One choice only: what is typed replaces the ticked suggestion.
    options = lease_doc.parse_form(_Form({"picks_sent": "1", "payment_method__pick": ["chèque"],
                                          "payment_method": "mandat cash"}), property_, tenant)
    assert lease_doc.field(options, "payment_method") == "mandat cash"
    assert lease_doc.share_text("35", "1000") == "35/1 000es (trente-cinq millièmes)"
    assert lease_doc.share_text("35", "") == "35 tantièmes (trente-cinq)"
    with pytest.raises(ValueError, match="nombre entier"):
        lease_doc.parse_form({"tantiemes": "cent"}, property_, tenant)
    with pytest.raises(ValueError, match="dépasse"):
        lease_doc.parse_form({"tantiemes": "2000", "tantiemes_total": "1000"}, property_, tenant)


def test_lease_draft_is_saved_and_resumed(session, retained):  # noqa: F811
    client, _, property_, tenant = retained
    base = f"/properties/{property_.id}/tenants/{tenant.id}/lease"
    page = client.get(base).text
    assert "Enregistrer le brouillon" in page and 'hx-trigger="change delay:800ms"' in page
    assert 'name="heating__pick"' in page and "Revenir aux valeurs par défaut" in page
    response = client.post(base, data={"action": "keep", "occupation": "Infirmière", "garden": "1", "picks_sent": "1",
                                       "heating__pick": ["gaz"]}, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"].endswith("?kept=1")
    page = client.get(f"{base}?kept=1").text
    assert "Brouillon du bail enregistré" in page and 'value="Infirmière"' in page
    assert 'value="gaz" checked' in page
    # Saved on each change, from the page (HTMX), without leaving it.
    answer = client.post(base, data={"action": "keep", "occupation": "Médecin"}, headers={"HX-Request": "true"})
    assert answer.status_code == 200 and "Brouillon enregistré à" in answer.text
    assert lease_doc.load_options(property_, tenant)["occupation"] == "Médecin"
    error = client.post(base, data={"action": "keep", "surface": "abc"}, headers={"HX-Request": "true"})
    assert "Non enregistré" in error.text and "Surface" in error.text
    # Back to the defaults; the guarantors' prefill choices are kept.
    options = lease_doc.load_options(property_, tenant)
    options["surety_blank"] = {"anne durand": ["income"]}
    lease_doc.remember(tenant, options)
    session.add(tenant)
    session.commit()
    response = client.post(base, data={"action": "reset"}, follow_redirects=False)
    assert response.headers["location"].endswith("?reset=1")
    session.refresh(tenant)
    options = lease_doc.load_options(property_, tenant)
    assert options["occupation"] == "" and not options["garden"]
    assert options["surety_blank"] == {"anne durand": ["income"]}


def _pages(pdf: bytes) -> list[bytes]:
    """The content streams of the pages, in order."""
    import re

    return [body for body in re.findall(rb"stream\n(.*?)\nendstream", pdf, re.S) if b" Tj" in body or b" re f" in body]


def test_draft_ends_with_the_signing_page_highlighted(session, retained):  # noqa: F811
    client, owner, property_, tenant = retained
    base = f"/properties/{property_.id}/tenants/{tenant.id}/lease"
    draft = client.post(base, data={"action": "draft", "signed_at": "à Toulouse, le 01/10/2026"}).content
    pages = _pages(draft)
    last = pages[-1]
    assert b"(A prevoir" not in last and "À prévoir pour la signature".encode("cp1252") in last
    assert not any("À prévoir pour la signature".encode("cp1252") in page for page in pages[:-1])
    yellow, orange = b"1.00 0.95 0.35 rg", b"1.00 0.78 0.45 rg"
    assert yellow in last and orange in last  # legend, insurance, missing forms; meter readings, keys
    assert orange in pages[0]  # « Surligné en orange » under the title
    text = _text(draft)
    assert "Fait en 3 exemplaires originaux, à Toulouse, le 01/10/2026 (lieu et date de l’acte)" in text
    assert "Surligné en jaune : indispensable" in text
    # The marks are not printed.
    assert "" not in text and "?Surlign" not in text
    # The lease to sign has no highlight.
    final = client.post(base, data={"action": "download"}).content
    assert yellow not in final and orange not in final


def test_inventory_can_stand_in_the_annex_only():
    landlord, property_, tenant, _ = _lease()
    options = lease_doc.parse_form({"inventory_annex": "1", "furniture_list": "un lit", "annexes_sent": "1"},
                                   property_, tenant)
    assert "inventory" in options["annexes"]
    text = _text(lease_doc.lease_pdf(landlord, property_, tenant, options))
    assert "dont il fait partie intégrante" in text and "article 25-5 de la loi" in text
    assert "Mobilier fourni : un lit" not in text and "literie comprenant couette" not in text
    # Some furniture named in the lease, the rest in the inventory, which prevails.
    assert "Il comprend notamment : un lit" in text and "décrits en détail dans l’inventaire" in text
    assert "en cas de différence, il prévaut" in text
    landlord, property_, tenant, _ = _lease(furnished=False, deposit=60000)
    options = lease_doc.parse_form({"furnished": "2", "inventory_annex": "1", "furniture_list": "un lit"}, property_, tenant)
    text = _text(lease_doc.lease_pdf(landlord, property_, tenant, options))
    assert "comprenant notamment : un lit. Le détail complet figure dans l’inventaire annexé" in text
    assert "suivant : un lit" not in text and "cet inventaire prévaut" in text
    options = lease_doc.parse_form({"furnished": "2", "inventory_annex": "1", "furniture_list": ""}, property_, tenant)
    assert "mobilier décrit dans l’inventaire annexé" in _text(lease_doc.lease_pdf(landlord, property_, tenant, options))


def test_teom_is_claimed_when_the_landlord_chooses(session, retained):  # noqa: F811
    from app.services import lease_entry

    landlord, property_, tenant, _ = _lease(furnished=False, deposit=60000)
    bold = lambda options: _bold(lease_doc.lease_pdf(landlord, property_, tenant, options))  # noqa: E731
    assert "avis de taxe foncière) au 1er novembre" in bold(lease_doc.parse_form({}, property_, tenant))
    options = lease_doc.parse_form(_Form({"picks_sent": "1", "teom_date": "15 octobre"}), property_, tenant)
    assert "au 15 octobre" in bold(options) and lease_doc.teom_day(options) == (15, 10)
    assert "dès sa réception" in bold(lease_doc.parse_form({"teom_mode": "notice"}, property_, tenant))
    assert "avec la régularisation des charges" in bold(lease_doc.parse_form({"teom_mode": "regularisation"},
                                                                              property_, tenant))
    provisions = lease_doc.parse_form({"teom_mode": "provisions"}, property_, tenant)
    assert "comprise dans la provision mensuelle" in bold(provisions) and "à payer en plus" not in bold(provisions)
    with pytest.raises(ValueError, match="TEOM"):
        lease_doc.parse_form({"teom_mode": "chaque lundi"}, property_, tenant)
    # The entry task and the signing steps follow the choice.
    client, owner, property_, tenant = retained
    base = f"/properties/{property_.id}/tenants/{tenant.id}/lease"
    assert "Quand la réclamer" in client.get(base).text
    client.post(base, data={"action": "keep", "teom_mode": "date", "picks_sent": "1", "teom_date": "1er décembre"})
    (title, due), = [(t, d) for t, d in lease_entry.entry_titles(session, property_, tenant) if "ordures" in t]
    assert "chaque 1er décembre" in title and (due.day, due.month) == (1, 12)
    steps = lease_entry.signing(session, property_, tenant, owner)["steps"]
    assert any("demandée chaque année au 1er décembre" in step for step in steps)
    client.post(base, data={"action": "keep", "teom_mode": "regularisation"})
    (title, _), = [(t, d) for t, d in lease_entry.entry_titles(session, property_, tenant) if "ordures" in t]
    assert "régularisation annuelle des charges" in title
