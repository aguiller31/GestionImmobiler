"""« Mes modèles »: each user's lease suggestions and clauses, letter options and phrases, and
conditional lines of the documents asked of candidates (fictitious people)."""

import json
from datetime import date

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
