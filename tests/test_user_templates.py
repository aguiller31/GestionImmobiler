"""« Mes modèles »: each user's lease suggestions and clauses, letter options and phrases, and
conditional lines of the documents asked of candidates (fictitious people)."""

import json
from datetime import date
from urllib.parse import unquote

import pytest

from app.models import Candidate
from app.services import candidate_docs, candidates, lease_doc, user_templates
from app.services import letters as letters_svc
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user


@pytest.fixture
def owner(session):
    user = create_user(session, "Bailleur Fictif")
    user.first_name, user.last_name = "Paul", "Fictif"
    session.add(user)
    session.commit()
    return user


@pytest.fixture
def home(session, owner):
    form = {"kind": "apartment", "name": "Studio test", "address": "1 rue Imaginaire, 31000 Toulouse"}
    property_ = create_property(session, owner.id, parse_property_form(form, owner, session))
    tenant = save_tenant(session, property_.id, {"name": "Locataire Fictif", "rent_cents": 50000, "charges_cents": 3000,
                                                   "deposit_cents": 50000, "lease_start": date(2026, 9, 1)})
    return property_, tenant


def test_lease_suggestions_and_clauses_follow_the_users_choices(session, owner, home, client_for):
    property_, tenant = home
    client = client_for(owner)
    heating = list(lease_doc.SUGGESTIONS["heating"][1])
    form = {"show_heating": [value for value in heating if value != "fioul"], "add_heating": "poêle à pellets\n\n",
            "add_clauses": "Le locataire entretient le jardinet de devant.",
            **{f"show_{key}": list(values) for key, (_, values) in lease_doc.SUGGESTIONS.items() if key != "heating"},
            **{f"flag_show_{key}": "1" for key in lease_doc.CLAUSE_FLAGS if key != "pool"},
            **{f"flag_on_{key}": "1" for key, (_, on) in lease_doc.CLAUSE_FLAGS.items() if on and key != "no_drilling"},
            "flag_on_boiler": "1"}
    response = client.post("/settings/templates/lease", data=form, follow_redirects=False)
    assert response.headers["location"].endswith("saved=lease#bail")
    session.refresh(owner)
    stored = json.loads(owner.template_prefs)["lease"]
    assert stored["suggest"]["heating"] == {"hide": ["fioul"], "add": ["poêle à pellets"]}
    assert stored["flags"] == {"pool": {"hide": True}, "no_drilling": {"on": False}, "boiler": {"on": True}}

    mine = user_templates.suggestions(owner)
    assert "fioul" not in mine["heating"][1] and mine["heating"][1][-1] == "poêle à pellets"
    assert "Le locataire entretient le jardinet de devant." in mine["clauses"][1]
    # A value ticked on an older lease stays offered and valid.
    assert "fioul" in user_templates.suggestions(owner, {"heating": ["fioul"]})["heating"][1]
    flags = user_templates.clause_flags(owner)
    assert "pool" not in flags and flags["boiler"][1] and not flags["no_drilling"][1]

    page = client.get(f"/properties/{property_.id}/tenants/{tenant.id}/lease").text
    assert 'value="poêle à pellets"' in page and 'value="fioul"' not in page and 'name="pool"' not in page
    prefs = user_templates.lease_prefs(owner)
    options = lease_doc.load_options(property_, tenant, prefs)
    assert options["boiler"] and not options["no_drilling"] and not options["pool"]
    options = lease_doc.parse_form({"picks_sent": "1", "heating__pick": ["poêle à pellets", "gaz", "inconnu"],
                                    "clauses__pick": ["Le locataire entretient le jardinet de devant."]},
                                   property_, tenant, prefs)
    assert options["picks"]["heating"] == ["gaz", "poêle à pellets"]
    assert lease_doc.field(options, "clauses") == "Le locataire entretient le jardinet de devant."
    # Without the user's lists, an own suggestion is not accepted.
    assert "heating" not in lease_doc.parse_form({"picks_sent": "1", "heating__pick": ["poêle à pellets"]},
                                                 property_, tenant)["picks"]

    response = client.post("/settings/templates/lease", data={"reset": "1"}, follow_redirects=False)
    session.refresh(owner)
    assert owner.template_prefs is None and user_templates.suggestions(owner) == lease_doc.SUGGESTIONS


def test_letters_take_the_users_defaults_hidden_choices_and_phrases(session, owner, home, client_for):
    property_, _ = home
    client = client_for(owner)
    lea = candidates.add(session, property_.id, {"name": "Léa Petit", "status": "visited"})
    builtin = {opt.key: opt for opt in letters_svc.builtin_opts("refuse", letters_svc.Context(landlord=owner))}
    form = {"d_tone": "sober", "d_closing": "Bien cordialement", "d_reason": "other", "d_thanks": ["file"],
            "show_thanks": ["visit", "file"], "d_after": ["wish", "keep"], "show_after": ["wish", "keep", "data"],
            "d_personal": "", "phrase_text": ["Bonne continuation, [prénom].", "", "Bonne continuation, [prénom]."],
            "phrase_on": ["0"]}
    response = client.post("/settings/templates/letters/refuse", data=form, follow_redirects=False)
    assert response.headers["location"].endswith("saved=refuse#courrier-refuse")
    session.refresh(owner)
    changes = user_templates.letter_changes(owner, "refuse")
    assert changes["hide"] == {"after": ["visale"]} and changes["defaults"]["tone"] == "sober"
    assert changes["defaults"]["after"] == ["wish", "keep"] and "reason" not in changes["defaults"]
    assert [item["text"] for item in changes["phrases"]] == ["Bonne continuation, [prénom]."]

    letter = letters_svc.create(session, owner, "refuse", f"c{lea.id}")
    ctx = letters_svc.context(session, owner, letter, date(2026, 3, 2))
    options = {opt.key: opt for opt in letters_svc.opts("refuse", ctx)}
    assert "visale" not in [key for key, _ in options["after"].choices]
    assert options["phrases"].default == [changes["phrases"][0]["key"]]
    values = letters_svc.values(letter, ctx)
    assert values["tone"] == "sober" and values["closing"] == "Bien cordialement" and values["after"] == ["wish", "keep"]
    output = letters_svc.generate(letter, ctx)
    assert "Bonne continuation, Léa." in output.body
    assert output.body.index("Bonne continuation, Léa.") < output.body.index("Bien cordialement")
    letter.options = json.dumps({**letters_svc.stored(letter), "phrases": []})
    assert "Bonne continuation" not in letters_svc.generate(letter, ctx).body
    page = client.get("/settings/templates").text
    assert 'id="courrier-refuse"' in page and "personnalisé" in page and "Bonne continuation, [prénom]." in page

    # An unknown choice and too long a phrase are refused; « reset » goes back to the application's options.
    assert "error=" in client.post("/settings/templates/letters/refuse", data={**form, "d_tone": "fâché"},
                                   follow_redirects=False).headers["location"]
    assert "error=" in client.post("/settings/templates/letters/refuse", data={**form, "phrase_text": ["x" * 601]},
                                   follow_redirects=False).headers["location"]
    assert client.post("/settings/templates/letters/nope", data={}).status_code == 404
    client.post("/settings/templates/letters/refuse", data={"reset": "1"})
    session.refresh(owner)
    assert user_templates.letter_changes(owner, "refuse") == {}
    fresh = letters_svc.create(session, owner, "refuse", f"c{lea.id}")
    assert letters_svc.values(fresh, letters_svc.context(session, owner, fresh))["tone"] == builtin["tone"].default


def test_documents_asked_only_in_the_cases_written_in_brackets(session, owner, home, client_for):
    property_, _ = home
    client = client_for(owner)
    text = ("# Identité\nPièce d’identité\n# Études [si étudiant, alternant]\nCertificat de scolarité\n"
            "# Ressources\nTrois derniers bulletins de salaire [si salarié, CDD]\nVisa Visale [si Visale]\n"
            "RIB [si sans garant]")
    response = client.post("/settings/templates/documents", data={"tenant": text, "guarantor": ""},
                           follow_redirects=False)
    assert response.headers["location"].endswith("saved=documents#pieces")
    session.refresh(owner)
    tenant, _ = candidate_docs.lists(owner, date(2026, 3, 2))

    def labels(candidate):
        return [item.label for section in candidate_docs.for_candidate(tenant, candidate) for item in section.items]

    student = Candidate(property_id=property_.id, name="Étudiant Fictif", occupation="student", guarantee="person")
    assert labels(student) == ["Pièce d’identité", "Certificat de scolarité"]
    worker = Candidate(property_id=property_.id, name="Salarié Fictif", occupation="cdi", guarantee="visale")
    assert labels(worker)[0] == "Pièce d’identité" and labels(worker)[2] == "Visa Visale"
    assert labels(worker)[1].startswith("bulletins de salaire de février") and "[si" not in labels(worker)[1]
    alone = Candidate(property_id=property_.id, name="Autre Fictif", occupation="retired", guarantee="")
    assert labels(alone) == ["Pièce d’identité", "RIB"]

    response = client.post("/settings/templates/documents", data={"tenant": "Pièce d’identité [si chômeur]"})
    assert response.status_code == 400 and "n’est pas compris" in response.text
    assert "chômeur" in response.text  # the draft is kept


def test_text_template_variables_conditions_and_errors():
    from app.services.text_template import Choice, Raw, TemplateError, check, render

    source = ("{salutation}\n\n"
              "{si situation contient étudiant}Pensez à votre certificat de scolarité.\n"
              "{sinon si garantie = Visale}Merci d’ajouter votre visa Visale.\n"
              "{sinon}Merci pour votre dossier.\n{fin}\n"
              "{si loyer > 500 et non meublé}Le loyer de {loyer} est hors charges.{fin}\n"
              "Accolades : {{ok}}. Ancien : [prénom].")
    values = {"salutation": "Bonjour Léa,", "situation": [Choice("student", "Étudiant")], "garantie": Choice("visale", "Visale"),
              "loyer": Raw("528,17 €", 528.17), "Meublé": False, "prénom": "Léa"}
    assert render(source, values) == ("Bonjour Léa,\n\nPensez à votre certificat de scolarité.\n"
                                      "Le loyer de 528,17 € est hors charges.\nAccolades : {ok}. Ancien : Léa.")
    values.update(situation=[Choice("cdi", "CDI")], loyer=Raw("400,00 €", 400.0))
    assert render(source, values) == "Bonjour Léa,\n\nMerci d’ajouter votre visa Visale.\nAccolades : {ok}. Ancien : Léa."
    for broken, message in (("{si x}sans fin", "Ligne 1"), ("{fin}", "Ligne 1"), ("a\n{si x = }b{fin}", "Ligne 2"),
                            ("{sinon}", "Ligne 1")):
        with pytest.raises(TemplateError, match=message):
            render(broken, {})
    with pytest.raises(TemplateError, match="inconnue : {inconnu}"):
        check("{prénom} {inconnu}", ["prénom"])


def test_own_choices_options_and_message_with_variables(session, owner, home, client_for):
    property_, _ = home
    client = client_for(owner)
    lea = candidates.add(session, property_.id, {"name": "Léa Petit", "status": "visited", "occupation": "student",
                                                 "guarantee": "visale", "income_cents": 90000})
    form = {"d_tone": "warm", "d_closing": "auto", "d_reason": "other", "d_thanks": ["visit"],
            "show_thanks": ["visit", "file"], "d_after": [], "show_after": ["wish", "keep", "data", "visale"],
            "shown_tone": "1", "show_tone": ["warm", "sober"],
            "label_tone__sober": "Neutre",
            "extra_tone_key": [""], "extra_tone_label": ["Amical"], "extra_tone_like": ["warm"],
            "extra_closing_key": [""], "extra_closing_label": ["À très vite"], "extra_closing_like": [""],
            "custom_key": ["", ""], "custom_label": ["Relancer plus tard", "Délai"],
            "custom_type": ["flag", "choice"], "custom_choices": ["", "un mois\ntrois mois"],
            "custom_default": ["on", "trois mois"],
            "text_on": "1", "text_subject": "{bien} : votre candidature",
            "text_body": ("{salutation}\n\nMerci pour votre visite du bien {bien}.\n"
                          "{si situation contient étudiant}Votre statut d’étudiant n’est pas en cause.{fin}\n"
                          "{si relancer_plus_tard}Je vous recontacterai dans {delai}.{fin}\n"
                          "{si ton = amical}À bientôt !{fin}\n\n{phrases}\n\n{signature}"),
            "phrase_text": ["Bonne continuation {prénom}."], "phrase_on": ["0"]}
    response = client.post("/settings/templates/letters/refuse", data=form, follow_redirects=False)
    assert response.headers["location"].endswith("saved=refuse#courrier-refuse"), response.headers["location"]
    session.refresh(owner)
    changes = user_templates.letter_changes(owner, "refuse")
    assert changes["labels"] == {"tone": {"sober": "Neutre"}}
    assert changes["extra"]["tone"][0]["label"] == "Amical" and changes["extra"]["closing"][0]["like"] == "À très vite"
    assert [item["type"] for item in changes["custom"]] == ["flag", "choice"]

    letter = letters_svc.create(session, owner, "refuse", f"c{lea.id}")
    ctx = letters_svc.context(session, owner, letter, date(2026, 3, 2))
    options = {opt.key: opt for opt in letters_svc.opts("refuse", ctx)}
    amical = changes["extra"]["tone"][0]["key"]
    assert (amical, "Amical") in options["tone"].choices and ("sober", "Neutre") in options["tone"].choices
    letter.options = json.dumps({**letters_svc.stored(letter), "tone": amical,
                                 "closing": changes["extra"]["closing"][0]["key"]})
    output = letters_svc.generate(letter, ctx)
    assert output.subject == "Studio test : votre candidature"
    assert output.body.startswith("Bonjour Léa,\n\nMerci pour votre visite du bien Studio test.")
    assert "Votre statut d’étudiant n’est pas en cause." in output.body
    assert "Je vous recontacterai dans trois mois." in output.body and "À bientôt !" in output.body
    assert "Bonne continuation Léa." in output.body and "À très vite,\n\nPaul Fictif" in output.body

    # The own message switched off: the application's text, with the phrase before the signature.
    prefs = json.loads(owner.template_prefs)
    prefs["letters"]["refuse"]["text"]["on"] = False
    owner.template_prefs = json.dumps(prefs)
    output = letters_svc.generate(letter, ctx)
    assert "Merci pour votre visite du bien" not in output.body and "Bonne continuation Léa." in output.body

    # A text retouched in the letter uses the same variables; braces typed for themselves stay.
    letter.body = "{si garantie = Visale}Visale noté, {prénom}.{fin} {{rien}}"
    assert letters_svc.generate(letter, ctx).body == "Visale noté, Léa. {rien}"
    letter.body = "Un texte avec { une accolade"
    assert letters_svc.generate(letter, ctx).body == "Un texte avec { une accolade"

    # Mistakes are explained: unknown variable, missing {fin}, own choice without model.
    for change, message in (({"text_body": "{prenon}"}, "Variable inconnue"), ({"text_body": "{si garant}oui"}, "fin"),
                            ({"extra_tone_like": ["fâché"]}, "ressemble")):
        location = client.post("/settings/templates/letters/refuse", data={**form, **change},
                               follow_redirects=False).headers["location"]
        assert "error=" in location
    page = client.get("/settings/templates").text
    assert "Amical" in page and "Relancer plus tard" in page and "{situation}" in page


def test_lease_clauses_with_variables_and_conditions(session, owner, home, client_for):
    from app.services import template_vars

    property_, tenant = home
    client = client_for(owner)
    clause = "{si meuble}Le locataire entretient le mobilier.{sinon}Logement loué vide.{fin} Loyer : {loyer}."
    form = {**{f"show_{key}": list(values) for key, (_, values) in lease_doc.SUGGESTIONS.items()},
            **{f"flag_show_{key}": "1" for key in lease_doc.CLAUSE_FLAGS}, "add_clauses": clause}
    assert client.post("/settings/templates/lease", data=form, follow_redirects=False).headers["location"].endswith("saved=lease#bail")
    bad = client.post("/settings/templates/lease", data={**form, "add_clauses": "{si meublé}sans fin"},
                      follow_redirects=False).headers["location"]
    assert "error=" in bad
    assert template_vars.lease_text(clause, tenant, {"furnished": True}, property_) == \
        "Le locataire entretient le mobilier. Loyer : 500,00 €."
    assert template_vars.lease_text(clause, tenant, {"furnished": False}, property_).startswith("Logement loué vide.")
    assert template_vars.lease_text("Prix {libre", tenant, {}, property_) == "Prix {libre"
    assert "{meuble}" in client.get("/settings/templates").text


def test_own_optional_lease_clauses(session, owner, home, client_for):
    from tests.test_lease_from_candidate import _text

    property_, tenant = home
    client = client_for(owner)
    base = {**{f"show_{key}": list(values) for key, (_, values) in lease_doc.SUGGESTIONS.items()},
            **{f"flag_show_{key}": "1" for key in lease_doc.CLAUSE_FLAGS}}
    form = {**base, "own_key": ["", ""], "own_label": ["Entretien de la terrasse", "Animaux"],
            "own_text": ["Le locataire nettoie la terrasse {si meuble}et son salon de jardin{fin} deux fois par an.",
                         "Les animaux sont acceptés."], "own_on": ["0"]}
    response = client.post("/settings/templates/lease", data=form, follow_redirects=False)
    assert response.headers["location"].endswith("saved=lease#bail"), response.headers["location"]
    session.refresh(owner)
    own = user_templates.own_clauses(owner)
    assert [(item["label"], item["on"]) for item in own] == [("Entretien de la terrasse", True), ("Animaux", False)]
    for bad in ({"own_label": ["Sans texte"], "own_text": [""], "own_key": [""]},
                {"own_label": ["X"], "own_text": ["{si meuble}sans fin"], "own_key": [""]}):
        assert "error=" in client.post("/settings/templates/lease", data={**base, **bad},
                                       follow_redirects=False).headers["location"]

    page = client.get(f"/properties/{property_.id}/tenants/{tenant.id}/lease").text
    assert f'name="own__{own[0]["key"]}" value="1" checked' in page and "Animaux" in page
    prefs = user_templates.lease_prefs(owner)
    options = lease_doc.load_options(property_, tenant, prefs)
    assert list(options["own_clauses"]) == [own[0]["key"]]
    options = lease_doc.parse_form({"own_clauses_sent": "1", f"own__{own[1]['key']}": "1", "furnished": "1"},
                                   property_, tenant, prefs)
    assert list(options["own_clauses"]) == [own[1]["key"]]
    options = lease_doc.parse_form({"own_clauses_sent": "1", f"own__{own[0]['key']}": "1", "furnished": "1"},
                                   property_, tenant, prefs)
    text = " ".join(_text(lease_doc.lease_pdf(owner, property_, tenant, options)).split())
    assert "Le locataire nettoie la terrasse et son salon de jardin deux fois par an." in text
    assert "Les animaux sont acceptés" not in text

    # A lease filled before the clause existed does not get it by itself.
    tenant.lease_options = json.dumps({"furnished": True})
    assert lease_doc.load_options(property_, tenant, prefs)["own_clauses"] == {}

    # Removed from « Mes modèles », a clause ticked on a lease stays there and on its form.
    lease_doc.remember(tenant, options)
    session.add(tenant)
    session.commit()
    client.post("/settings/templates/lease", data=base)
    session.refresh(owner)
    assert user_templates.own_clauses(owner) == []
    page = client.get(f"/properties/{property_.id}/tenants/{tenant.id}/lease").text
    assert "Entretien de la terrasse" in page


def test_conditions_on_dates_and_amounts():
    from datetime import date as day_

    from app.services.template_vars import day, money
    from app.services.text_template import render

    values = {"debut": day(day_(2026, 9, 1)), "loyer": money(52817), "nb": 2}
    for source, expected in (("{si debut = 01/09/2026}A{sinon}B{fin}", "A"), ("{si debut < 01/01/2027}A{sinon}B{fin}", "A"),
                             ("{si debut > 01/01/2027}A{sinon}B{fin}", "B"), ("{si debut > 5}A{sinon}B{fin}", "B"),
                             ("{si loyer = 528,17 €}A{sinon}B{fin}", "A"), ("{si loyer >= 528.17}A{sinon}B{fin}", "A"),
                             ("{si loyer < 500}A{sinon}B{fin}", "B"), ("{si nb = 2}A{sinon}B{fin}", "A")):
        assert render(source, values) == expected, source


def test_the_page_explains_variables_and_conditions(owner, client_for):
    page = client_for(owner).get("/settings/templates").text
    assert 'id="mode-emploi"' in page and "Variables et conditions : mode d’emploi" in page
    for text in ("{si statut = Visité}", "{si date_debut &lt; 01/01/2027}", "{statut_locataire}", "Exemples complets",
                 "{si meuble}", "Variable inconnue"):
        assert text in page, text


def test_obsolete_elements_are_kept_on_the_lease_but_not_printed(session, owner, home, client_for):
    from tests.test_lease_from_candidate import _text

    property_, tenant = home
    client = client_for(owner)
    stale = lease_doc.SUGGESTIONS["clauses"][1][0]
    kept = lease_doc.SUGGESTIONS["clauses"][1][1]
    base = {**{f"show_{key}": list(values) for key, (_, values) in lease_doc.SUGGESTIONS.items()},
            **{f"flag_show_{key}": "1" for key in lease_doc.CLAUSE_FLAGS},
            "flag_on_no_drilling": "1", "own_key": ["", ""], "own_label": ["Terrasse", "Barbecue"],
            "own_text": ["Le locataire nettoie la terrasse.", "Le barbecue est autorisé."], "own_on": ["0", "1"]}
    client.post("/settings/templates/lease", data=base)
    session.refresh(owner)
    own = {item["label"]: item["key"] for item in user_templates.own_clauses(owner)}
    # A lease made before anything is obsolete: everything ticked.
    options = lease_doc.parse_form({"own_clauses_sent": "1", f"own__{own['Terrasse']}": "1",
                                    f"own__{own['Barbecue']}": "1", "garden": "1", "picks_sent": "1",
                                    "clauses__pick": [stale, kept], "furnished": "1"},
                                   property_, tenant, user_templates.lease_prefs(owner))
    lease_doc.remember(tenant, options)
    session.add(tenant)
    session.commit()

    form = {**base, "flag_on_no_drilling": "1", "flag_obsolete_garden": "1", "flag_obsolete_no_drilling": "1",
            "obs_clauses": [stale], "own_obsolete": ["1"]}
    response = client.post("/settings/templates/lease", data=form, follow_redirects=False)
    assert response.headers["location"].endswith("saved=lease#bail")
    session.refresh(owner)
    marked = user_templates.obsolete(owner)
    assert marked == {"flags": {"garden", "no_drilling"}, "suggest": {"clauses": {stale}}, "own": {own["Barbecue"]}}
    barbecue = next(item for item in user_templates.load(owner)["lease"]["own"] if item["label"] == "Barbecue")
    assert barbecue["obsolete"] and not barbecue["on"]

    # No longer offered nor ticked for a new lease…
    assert "garden" not in user_templates.clause_flags(owner) and "no_drilling" not in user_templates.clause_flags(owner)
    assert stale not in user_templates.suggestions(owner)["clauses"][1]
    assert [item["label"] for item in user_templates.own_clauses(owner)] == ["Terrasse"]
    prefs = user_templates.lease_prefs(owner)
    assert prefs["flag_defaults"]["no_drilling"] is False

    # …still ticked on the older lease, flagged, and left out of the PDF.
    options = lease_doc.load_options(property_, tenant, prefs)
    assert options["garden"] and own["Barbecue"] in options["own_clauses"] and stale in options["picks"]["clauses"]
    assert sorted(user_templates.obsolete_ticked(options, owner)) == sorted(
        [lease_doc.CLAUSE_FLAGS["no_drilling"][0], lease_doc.CLAUSE_FLAGS["garden"][0], "Barbecue", stale])
    page = client.get(f"/properties/{property_.id}/tenants/{tenant.id}/lease").text
    assert "non imprimés" in page and "obsolète, non imprimée" in page and "obsolète, non imprimé<" in page
    printed = user_templates.without_obsolete(options, owner)
    assert options["garden"] and not printed["garden"]
    text = " ".join(_text(lease_doc.lease_pdf(owner, property_, tenant, printed)).split())
    assert "Le locataire nettoie la terrasse." in text and kept in text
    assert "Le barbecue est autorisé" not in text and stale not in text and "tonte" not in text
    response = client.post(f"/properties/{property_.id}/tenants/{tenant.id}/lease",
                           data={"action": "download", "furnished": "1"})
    assert response.status_code == 200
    downloaded = " ".join(_text(response.content).split())
    assert "Le barbecue est autorisé" not in downloaded and stale not in downloaded

    page = client.get("/settings/templates").text
    assert 'name="flag_obsolete_garden" value="1" aria-label="Obsolète : ' in page
    assert f'name="obs_clauses" value="{stale}" checked' in page


def test_obsolete_phrases_are_left_out_of_letters_with_a_notice(session, owner, home, client_for):
    property_, _ = home
    client = client_for(owner)
    lea = candidates.add(session, property_.id, {"name": "Léa Petit", "status": "visited"})
    client.post("/settings/templates/letters/refuse",
                data={"phrase_text": ["Bonne continuation.", "Au plaisir."], "phrase_on": ["0", "1"]})
    session.refresh(owner)
    letter = letters_svc.create(session, owner, "refuse", f"c{lea.id}")
    ctx = letters_svc.context(session, owner, letter, date(2026, 3, 2))
    assert "Bonne continuation." in letters_svc.generate(letter, ctx).body
    letter.options = json.dumps({**letters_svc.stored(letter), "phrases": [item["key"] for item in
                                                                           user_templates.phrases(owner, "refuse")]})
    session.add(letter)
    session.commit()

    client.post("/settings/templates/letters/refuse",
                data={"phrase_text": ["Bonne continuation.", "Au plaisir."], "phrase_on": ["0", "1"],
                      "phrase_obsolete": ["0"]})
    session.refresh(owner)
    first = user_templates.phrases(owner, "refuse")[0]
    assert first["obsolete"] and not first["on"]
    # The letter made before still ticks it: it is not written, and the checks say so.
    ctx = letters_svc.context(session, owner, letter, date(2026, 3, 2))
    values = letters_svc.values(letter, ctx)
    assert first["key"] in values["phrases"]
    body = letters_svc.generate(letter, ctx).body
    assert "Bonne continuation." not in body and "Au plaisir." in body
    notes = [text for _, text in letters_svc.checks(letter, ctx, values)]
    assert any("obsolètes" in text and "Bonne continuation." in text for text in notes)
    # A new letter does not tick it, and its label says it is obsolete.
    fresh = letters_svc.create(session, owner, "refuse", f"c{lea.id}")
    options = {opt.key: opt for opt in letters_svc.opts("refuse", letters_svc.context(session, owner, fresh))}
    assert first["key"] not in options["phrases"].default
    assert dict(options["phrases"].choices)[first["key"]].startswith("(obsolète")
    assert 'name="phrase_obsolete" value="0" checked' in client.get("/settings/templates").text


def test_templates_shared_between_users(session, owner, home, client_for):
    from app.models import TemplateShare
    from app.services import template_sharing

    other = create_user(session, "Collègue Fictive")
    third = create_user(session, "Troisième Fictif")
    client, theirs = client_for(owner), client_for(other)
    base = {**{f"show_{key}": list(values) for key, (_, values) in lease_doc.SUGGESTIONS.items()},
            **{f"flag_show_{key}": "1" for key in lease_doc.CLAUSE_FLAGS}}
    client.post("/settings/templates/lease", data={**base, "add_clauses": "Le locataire arrose les plantes.",
                                                   "own_key": [""], "own_label": ["Terrasse"],
                                                   "own_text": ["Le locataire nettoie la terrasse."], "own_on": ["0"]})
    client.post("/settings/templates/letters/refuse", data={"phrase_text": ["Bonne continuation."], "phrase_on": ["0"]})
    client.post("/settings/templates/documents", data={"tenant": "# Identité\nPièce d’identité\nPermis de conduire",
                                                       "guarantor": "# Garant\nPièce d’identité du garant"})
    # The recipient has their own settings already.
    theirs.post("/settings/templates/lease", data={**base, "own_key": [""], "own_label": ["Jardin"],
                                                   "own_text": ["Le locataire tond la pelouse."], "own_on": ["0"]})
    theirs.post("/settings/templates/letters/refuse", data={"phrase_text": ["Au plaisir."], "phrase_on": ["0"],
                                                            "d_tone": "sober"})
    session.refresh(owner)
    session.refresh(other)
    assert [part for part, _ in template_sharing.available_parts(owner)] == ["lease", "letters:refuse", "documents"]
    page = client.get("/settings/templates").text
    assert 'id="partage"' in page and 'value="letters:refuse"' in page and "Collègue Fictive" in page

    # Nothing chosen, or an unknown recipient, is refused.
    assert "error=" in client.post("/settings/templates/share", data={"to": "all"},
                                   follow_redirects=False).headers["location"]
    assert "error=" in client.post("/settings/templates/share", data={"to": "9999", "part": ["lease"]},
                                   follow_redirects=False).headers["location"]
    response = client.post("/settings/templates/share", data={"to": "all", "part": ["lease", "letters:refuse", "documents"],
                                                              "message": "Mes réglages"}, follow_redirects=False)
    assert response.headers["location"].endswith("shared=sent2#partage")
    # A copy: a later change by the sender is not seen.
    client.post("/settings/templates/letters/refuse", data={"phrase_text": ["Changée après."], "phrase_on": ["0"]})

    page = theirs.get("/settings/templates").text
    assert "Bailleur Fictif" in page and "Mes réglages" in page and "1 phrase(s)" in page
    share = template_sharing.received(session, other)[0]
    # Another user can neither answer nor withdraw it.
    assert client_for(third).post(f"/settings/templates/share/{share.row.id}/merge", data={}).status_code == 404
    assert theirs.post(f"/settings/templates/share/{share.row.id}/withdraw", data={}).status_code == 404

    response = theirs.post(f"/settings/templates/share/{share.row.id}/merge",
                           data={"part": ["lease", "letters:refuse", "documents"]}, follow_redirects=False)
    assert response.headers["location"].endswith("shared=merge#partage")
    session.refresh(other)
    assert [item["label"] for item in user_templates.own_clauses(other)] == ["Jardin", "Terrasse"]
    assert "Le locataire arrose les plantes." in user_templates.suggestions(other)["clauses"][1]
    changes = user_templates.letter_changes(other, "refuse")
    assert [item["text"] for item in changes["phrases"]] == ["Au plaisir.", "Bonne continuation."]
    assert changes["defaults"]["tone"] == "sober"  # their own setting kept
    tenant_docs, guarantor_docs = candidate_docs.texts(other)
    assert "Permis de conduire" in tenant_docs and tenant_docs.count("# Identité") == 1
    assert "Pièce d’identité du garant" in guarantor_docs
    assert session.get(TemplateShare, share.row.id) is None

    # « Remplacer »: the third user takes only the letter, as sent.
    third_user = session.get(type(owner), third.id)
    share = template_sharing.received(session, third_user)[0]
    client_for(third).post(f"/settings/templates/share/{share.row.id}/replace", data={"part": ["letters:refuse"]})
    session.refresh(third_user)
    assert [item["text"] for item in user_templates.phrases(third_user, "refuse")] == ["Bonne continuation."]
    assert user_templates.own_clauses(third_user) == []

    # Withdrawn by the sender before an answer; ignored by the recipient.
    client.post("/settings/templates/share", data={"to": str(other.id), "part": ["lease"]})
    assert len(template_sharing.sent(session, owner)) == 1
    client.post(f"/settings/templates/share/{template_sharing.sent(session, owner)[0].row.id}/withdraw")
    assert template_sharing.received(session, other) == []
    client.post("/settings/templates/share", data={"to": str(other.id), "part": ["lease"]})
    theirs.post(f"/settings/templates/share/{template_sharing.received(session, other)[0].row.id}/ignore")
    assert template_sharing.received(session, other) == []


def test_merging_documents_lists_by_section():
    from app.services import template_sharing

    merged = template_sharing.merge_list("# A\nun\n# B\ndeux", "# B\ndeux\ntrois\n# C\nquatre")
    assert merged == "# A\nun\n# B\ndeux\ntrois\n# C\nquatre"
