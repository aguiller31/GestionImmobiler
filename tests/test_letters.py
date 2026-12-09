"""« Courriers »: acceptances, refusals and notices written from options (fictitious people)."""

import json
from datetime import date, datetime

import pytest
from pypdf import PdfReader
from io import BytesIO
from sqlmodel import select

from app.models import Candidate, Letter, Task
from app.services import candidates, lease_doc
from app.services import letters as svc
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user


def _property(session, owner, kind="apartment", name="Studio Capitole", furnished=None):
    form = {"kind": kind, "name": name, "address": "12 rue du Capitole, 31000 Toulouse"}
    if furnished is not None:
        form["is_furnished"] = "1" if furnished else "0"
    return create_property(session, owner.id, parse_property_form(form, owner, session))


@pytest.fixture
def owner(session):
    user = create_user(session, "claire")
    user.first_name, user.last_name, user.phone = "Claire", "Martin", "06 00 00 00 00"
    user.postal_address = "3 place Wilson\n31000 Toulouse"
    session.add(user)
    session.commit()
    return user


@pytest.fixture
def home(session, owner):
    property_ = _property(session, owner)
    save_tenant(session, property_.id, {"name": "Ancien Locataire", "rent_cents": 52000, "charges_cents": 4817,
                                         "deposit_cents": 52000, "lease_start": date(2023, 1, 1)})
    return property_


def _letter(session, owner, kind, recipient, **options):
    letter = svc.create(session, owner, kind, recipient)
    if options:
        letter.options = json.dumps({**svc.stored(letter), **options}, default=str)
        session.add(letter)
        session.commit()
    return letter


def _text(session, owner, letter, today=date(2026, 3, 2)):
    ctx = svc.context(session, owner, letter, today)
    return svc.generate(letter, ctx), ctx


def test_acceptance_follows_the_options_and_the_kind_of_property(session, owner, home):
    lea = candidates.add(session, home.id, {"name": "Léa Petit", "email": "lea@example.org", "status": "file",
                                            "guarantee": "person"})
    candidates.add_guarantor(session, lea, {"name": "Paul Petit", "relation": "père"})
    letter = _letter(session, owner, "accept", f"c{lea.id}", signing="propose", signing_date="2026-03-10",
                     signing_time="18 h", firm=True)
    output, _ = _text(session, owner, letter)
    body = output.body
    assert body.startswith("Bonjour Léa,") and "votre candidature est retenue pour mon appartement « Studio Capitole »" in body
    assert f"{svc.euros(52000)} € hors charges, plus 48,17 € de charges, soit 568,17 € par mois" in body
    assert "le mardi 10 mars 2026 à 18 h, au logement" in body
    assert "votre attestation d’assurance habitation" in body and "acte de cautionnement signé à la main par votre garant" in body
    assert "d’ici 3 jours" in body and "je proposerai le logement à une autre personne" in body
    assert "ouvrir un contrat d’électricité" in body
    assert "Bien à vous,\n\nClaire Martin\nTél. 06 00 00 00 00" in body
    # Sober tone: full name, « Bien cordialement ».
    letter.options = json.dumps({**svc.stored(letter), "tone": "sober"})
    output, _ = _text(session, owner, letter)
    assert output.body.startswith("Bonjour Léa Petit,") and "Bien cordialement," in output.body
    # A parking: no home insurance, no inventory, keys and badges instead.
    parking = _property(session, owner, kind="parking", name="Place 12")
    tom = candidates.add(session, parking.id, {"name": "Tom Roux"})
    output, ctx = _text(session, owner, _letter(session, owner, "accept", f"c{tom.id}"))
    assert ctx.standalone and "ma place de parking « Place 12 »" in output.body
    assert "assurance habitation" not in output.body and "clés, badges et télécommandes" in output.body
    assert "électricité" not in output.body


def test_refusal_gives_only_a_neutral_reason_and_closes_the_candidate(session, owner, home):
    lea = candidates.add(session, home.id, {"name": "Léa Petit", "status": "visited"})
    letter = _letter(session, owner, "refuse", f"c{lea.id}")
    output, ctx = _text(session, owner, letter)
    assert "pour le temps que vous avez pris pour la visite" in output.body and "retenu un autre dossier" in output.body
    assert "Je le regrette sincèrement" in output.body and "espériez" not in output.body
    assert "Visale" not in output.body and "effacées d’ici trois mois" in output.body
    assert any("discriminatoire" in text for _, text in svc.checks(letter, ctx, svc.values(letter, ctx)))
    letter.options = json.dumps({**svc.stored(letter), "reason": "balance"})
    output, _ = _text(session, owner, letter)
    assert "trop lourd au regard des ressources" in output.body and "garantie Visale" in output.body
    # Every reason ends with a regret of its own in the warm tone, and with the reason alone in the sober one;
    # the words stay neutral about the landlord's gender.
    for reason in ("other", "rented", "incomplete", "balance", "none"):
        letter.options = json.dumps({**svc.stored(letter), "reason": reason, "tone": "warm"})
        warm, _ = _text(session, owner, letter)
        letter.options = json.dumps({**svc.stored(letter), "reason": reason, "tone": "sober"})
        sober, _ = _text(session, owner, letter)
        assert "regrette" in warm.body and "regrette" not in sober.body, reason
        assert not any(word in warm.body for word in ("désolé", "navré", "Je sais que")), reason
    with pytest.raises(ValueError):
        svc.parse("refuse", ctx, {"tone": "warm", "closing": "auto", "reason": "origine"})
    svc.mark_sent(session, owner, letter)
    session.refresh(lea)
    assert lea.status == "refused" and letter.status == "sent" and letter.sent_on == date.today()


def test_notice_of_an_unfurnished_home_is_dated_reasoned_and_checked(session, owner, home):
    tenant = save_tenant(session, home.id, {"name": "Marc Durand", "email": "marc@example.org", "rent_cents": 60000,
                                             "charges_cents": 5000, "deposit_cents": 60000, "lease_start": date(2024, 1, 1)})
    letter = _letter(session, owner, "notice", f"t{tenant.id}")
    output, ctx = _text(session, owner, letter, today=date(2026, 3, 2))
    assert svc.regime(ctx) == "unfurnished" and svc.lease_end(ctx) == date(2026, 12, 31)
    assert svc.deadline(ctx, date(2026, 12, 31)) == date(2026, 6, 30)
    paper = " ".join(output.letter)
    assert "conformément à l’article 15 de la loi n° 89-462 du 6 juillet 1989" in paper
    assert "pour le terme du bail fixé au 31 décembre 2026" in paper and "l’habiter moi-même" in paper
    assert "que pour le temps où vous l’aurez réellement occupé" in paper and "notice d’information" in paper
    assert "Je tenais à vous l’annoncer moi-même, avant le courrier officiel" in output.body and "attestation de bon paiement" in output.body
    # Too late for that term: an error, with the next one.
    ctx.today = date(2026, 8, 1)
    values = svc.values(letter, ctx)
    values["end_date"] = date(2026, 12, 31)
    assert any(level == "error" and "Trop tard" in text and "31/12/2029" in text
               for level, text in svc.checks(letter, ctx, values))
    # Sale: an offer to the tenant, price in figures and words.
    letter.options = json.dumps({"reason": "sale", "price": 18500000, "end_date": "2026-12-31", "protected": "yes",
                                 "bought_occupied": True, "acquired_on": "2025-01-15"})
    output, ctx = _text(session, owner, letter)
    paper = " ".join(output.letter)
    assert "droit de préemption" in paper and f"{svc.euros(18500000)} €" in paper and "cent quatre-vingt-cinq mille euros" in paper
    assert "deux premiers mois du délai de préavis" in paper
    texts = [text for _, text in svc.checks(letter, ctx, svc.values(letter, ctx))]
    assert any("plus de 65 ans" in text for text in texts)
    assert any("congé pour vente n’est possible qu’au terme du premier renouvellement" in text for text in texts)
    # Motif légitime: the grounds, no thanks in the e-mail.
    letter.options = json.dumps({"reason": "legitimate", "grounds": ["late", "insurance"], "end_date": "2026-12-31"})
    output, _ = _text(session, owner, letter)
    assert "motif légitime et sérieux : des retards de paiement du loyer répétés et l’absence d’attestation" in " ".join(output.letter)
    assert "Merci pour le soin" not in output.body
    pdf = svc.letter_pdf(letter, ctx, output)
    text = "".join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages)
    assert "Congé pour motif légitime et sérieux" in text and "Lettre recommandée avec accusé de réception" in text


def test_furnished_parking_and_mobility_leases_end_their_own_way(session, owner):
    furnished = _property(session, owner, name="T2 meublé", furnished=True)
    tenant = save_tenant(session, furnished.id, {"name": "Ana Lopes", "rent_cents": 70000, "charges_cents": 0,
                                                  "deposit_cents": 140000, "lease_start": date(2025, 9, 1)})
    lease_doc.remember(tenant, {"furnished": True, "duration": "1y"})
    session.add(tenant)
    session.commit()
    letter = _letter(session, owner, "notice", f"t{tenant.id}", reason="sale")
    output, ctx = _text(session, owner, letter, today=date(2026, 3, 2))
    assert svc.regime(ctx) == "furnished" and svc.lease_end(ctx) == date(2026, 8, 31)
    assert "article 25-8" in output.letter[0] and "préemption" not in " ".join(output.letter)
    # Bail mobilité: no notice, a reminder of the end.
    lease_doc.remember(tenant, {"furnished": True, "duration": "mob", "mobility_months": "6"})
    session.add(tenant)
    session.commit()
    output, ctx = _text(session, owner, letter)
    assert svc.regime(ctx) == "mobility" and output.letter == []
    assert "prendra fin le 28 février 2026" in output.body
    assert any("ne peut pas être résilié par le bailleur" in text for _, text in svc.checks(letter, ctx, svc.values(letter, ctx)))
    # A parking: Code civil, the notice of the contract, keys and badges.
    parking = _property(session, owner, kind="parking", name="Place 12")
    driver = save_tenant(session, parking.id, {"name": "Tom Roux", "rent_cents": 8000, "charges_cents": 0,
                                                "deposit_cents": 0, "lease_start": date(2025, 1, 1)})
    letter = _letter(session, owner, "notice", f"t{driver.id}", notice_months="2", end_date="2026-05-31", delivery="hand")
    output, ctx = _text(session, owner, letter)
    assert "préavis de deux mois prévu au contrat" in output.letter[0] and "badges" in output.letter[-1]
    assert output.hand_receipt and "loi n° 89-462" not in " ".join(output.letter)


def test_templates_keep_options_and_text_without_personal_details(session, owner, home):
    lea = candidates.add(session, home.id, {"name": "Léa Petit"})
    letter = _letter(session, owner, "refuse", f"c{lea.id}", reason="rented", personal="Bonne continuation.")
    svc.start_manual(session, owner, letter)
    letter.body = letter.body.replace("Bonne continuation.", "Bonne continuation, Léa !")
    session.add(letter)
    session.commit()
    template = svc.save_as_template(session, owner, letter, "Refus — déjà loué")
    assert template.is_template and template.candidate_id is None and template.property_id is None
    assert svc.stored(template)["reason"] == "rented" and "[prénom]" in template.body and "Léa" not in template.body
    assert "[bien]" in template.body
    tom = candidates.add(session, home.id, {"name": "Tom Roux"})
    reused = svc.create(session, owner, "refuse", f"c{tom.id}", template.id)
    output, _ = _text(session, owner, reused)
    assert output.body.startswith("Bonjour Tom,") and "Bonne continuation, Tom !" in output.body
    copy = svc.duplicate(session, reused)
    assert copy.id != reused.id and copy.title.endswith("(copie)") and copy.body == reused.body
    listing = svc.listing(session, owner.id)
    assert [row["letter"].id for row in listing["template"]] == [template.id]
    assert {row["recipient"] for row in listing["draft"]} == {"Léa Petit", "Tom Roux"}
    svc.reset_manual(session, copy)
    assert copy.body is None
    svc.delete(session, copy)
    assert session.get(Letter, copy.id) is None
    # Deleted with the candidate (RGPD purge).
    letter_id = letter.id
    candidates.delete(session, lea)
    session.expire_all()
    assert session.get(Letter, letter_id) is None


def test_letter_pages_drafts_and_access(client_for, session, owner, home):
    tenant = save_tenant(session, home.id, {"name": "Marc Durand", "rent_cents": 60000, "charges_cents": 5000,
                                             "deposit_cents": 60000, "lease_start": date(2024, 1, 1)})
    client = client_for(owner)
    page = client.get("/letters").text
    assert "Courriers" in page and "Marc Durand — Studio Capitole" in page and "Ancien Locataire" in page
    response = client.post("/letters", data={"kind": "notice", "recipient": f"t{tenant.id}"}, follow_redirects=False)
    letter = session.exec(select(Letter)).one()
    assert response.headers["location"] == f"/letters/{letter.id}"
    editor = client.get(f"/letters/{letter.id}").text
    assert "Motif du congé" in editor and 'data-show="reason=sale"' in editor and "Lettre : Congé pour reprise" in editor
    preview = client.post(f"/letters/{letter.id}", headers={"HX-Request": "true"},
                          data={"title": "Congé Marc", "recipient": f"t{tenant.id}", "tone": "sober", "closing": "auto",
                                "reason": "sale", "end_date": "", "delivery": "lrar", "price": "150 000",
                                "protected": "no", "mail": ["early"]}).text
    assert 'id="letter-preview"' in preview and "Enregistré à" in preview and "Congé pour vente" in preview
    session.refresh(letter)
    assert letter.title == "Congé Marc" and svc.stored(letter)["price"] == 15000000
    assert client.get(f"/letters/{letter.id}/letter.pdf").content.startswith(b"%PDF")
    client.post(f"/letters/{letter.id}/manual")
    session.refresh(letter)
    assert letter.body and "Retoucher le texte" not in client.get(f"/letters/{letter.id}").text
    client.post(f"/letters/{letter.id}/sent")
    session.refresh(letter)
    assert letter.status == "sent"
    assert session.exec(select(Task).where(Task.property_id == home.id)).one().title.startswith("État des lieux de sortie")
    # Another user sees nothing of it.
    other = create_user(session, "bob")
    assert client_for(other).get(f"/letters/{letter.id}").status_code == 404
    assert client_for(other).post("/letters", data={"kind": "notice", "recipient": f"t{tenant.id}"},
                                  follow_redirects=False).headers["location"].startswith("/letters?error=")
    # Shortcuts on the candidates and property pages.
    candidates.add(session, home.id, {"name": "Léa Petit"})
    assert "Écrire un refus" in client.get(f"/properties/{home.id}/candidates").text
    assert "Donner congé" in client.get(f"/properties/{home.id}").text


def test_lease_templates_keep_clauses_not_the_tenant(client_for, session, owner, home):
    first = save_tenant(session, home.id, {"name": "Marc Durand", "rent_cents": 60000, "charges_cents": 5000,
                                            "deposit_cents": 60000, "lease_start": date(2024, 1, 1)})
    lease_doc.remember(first, {"furnished": True, "duration": "1y", "nationality": "française", "heating": "électrique",
                               "clauses": "Animaux acceptés."})
    second = save_tenant(session, home.id, {"name": "Ana Lopes", "rent_cents": 60000, "charges_cents": 5000,
                                             "deposit_cents": 60000, "lease_start": date(2025, 1, 1)})
    lease_doc.remember(second, {"nationality": "portugaise"})
    session.add_all([first, second])
    session.commit()
    client = client_for(owner)
    client.post(f"/properties/{home.id}/tenants/{first.id}/lease/template", data={"name": "Meublé 1 an"})
    template = session.exec(select(Letter).where(Letter.kind == "lease")).one()
    assert template.is_template and "nationality" not in svc.stored(template)
    page = client.get(f"/properties/{home.id}/tenants/{second.id}/lease").text
    assert "Meublé 1 an" in page and "Partir d’un modèle" in page
    client.post(f"/properties/{home.id}/tenants/{second.id}/lease/template/apply", data={"template": str(template.id)})
    session.refresh(second)
    options = lease_doc.stored(second)
    assert options["clauses"] == "Animaux acceptés." and options["heating"] == "électrique"
    assert options["nationality"] == "portugaise" and options["duration"] == "1y"
    assert "Meublé 1 an" in client.get("/letters").text


ID_KEY = "t:Pièce d’identité en cours de validité (recto verso)"


def test_visit_invitation_proposes_slots_and_sets_the_visit_once_sent(session, owner, home):
    lea = candidates.add(session, home.id, {"name": "Léa Petit", "email": "lea@example.org"}, owner.id)
    letter = _letter(session, owner, "visit", f"c{lea.id}", visit_mode="propose", visit_date="2026-03-10",
                     visit_time="18h30", meeting_detail="Code 1234B, 2e étage", prepare=["send", "confirm"])
    body = _text(session, owner, letter)[0].body
    assert "Je vous propose de le visiter le mardi 10 mars 2026 à 18h30." in body
    assert "Rendez-vous devant la porte du logement, 12 rue du Capitole" in body and "Code 1234B, 2e étage." in body
    assert "envoyez-moi votre dossier avant la visite" in body and "Merci de me confirmer votre venue." in body
    assert "vous pouvez me joindre au 06 00 00 00 00" in body
    letter.options = json.dumps({**svc.stored(letter), "visit_mode": "slots", "slots": "mardi 10 à 18 h\n- jeudi 12 à 12 h"})
    body = _text(session, owner, letter)[0].body
    assert "à l’un de ces créneaux :\n- mardi 10 à 18 h\n- jeudi 12 à 12 h" in body
    letter.options = json.dumps({**svc.stored(letter), "visit_mode": "propose"})
    svc.mark_sent(session, owner, letter)
    assert lea.visit_at == datetime(2026, 3, 10, 18, 30) and lea.status == "visit"


def test_thanks_for_documents_lists_what_is_missing(session, owner, home):
    lea = candidates.add(session, home.id, {"name": "Léa Petit", "email": "lea@example.org", "occupation": "cdi"},
                         owner.id)
    from app.services import candidate_docs

    tenant, guarantor = candidate_docs.lists(owner)
    candidates.set_documents(session, lea, [ID_KEY], tenant, guarantor)
    letter = _letter(session, owner, "received", f"c{lea.id}", list_received=True, dossierfacile=True,
                     next="compare", answer_by="date", answer_date="2026-03-20")
    output, ctx = _text(session, owner, letter)
    body = output.body
    assert output.subject == "Votre dossier : pièces manquantes — Studio Capitole"
    assert "J’ai bien reçu une partie des pièces :\n- Pièce d’identité en cours de validité (recto verso)" in body
    assert "il me manque encore :" in body and "Pouvez-vous me les envoyer d’ici une semaine ?" in body
    assert "DossierFacile" in body and "je reviens vers vous d’ici le 20 mars 2026" in body
    assert "je les supprimerai si elle n’est pas retenue" in body
    # Everything received: the file is complete.
    letter.options = json.dumps({**svc.stored(letter), "state": "complete"})
    output, _ = _text(session, owner, letter)
    assert "votre dossier est complet" in output.body and output.subject.startswith("Dossier complet")
    assert "il me manque" not in output.body and "DossierFacile" not in output.body


def test_a_recipient_in_no_list_is_typed_by_hand(session, owner, home, client_for):
    client = client_for(owner)
    assert 'value="o">Autre (saisir le destinataire)' in client.get("/letters").text
    response = client.post("/letters", data={"kind": "free", "recipient": "o"}, follow_redirects=False)
    letter = session.get(Letter, int(response.headers["location"].rsplit("/", 1)[1]))
    assert letter.other_name == "" and svc.recipient_value(letter) == "o"
    page = client.get(f"/letters/{letter.id}").text
    assert 'name="other_name"' in page and 'name="other_address"' in page and f'<option value="{home.id}"' in page
    form = {"recipient": "o", "other_name": "Mme Claire Durand", "other_address": "8 allée des Pins\r\n\r\n31400 Toulouse ",
            "other_email": "Claire.Durand@Example.org", "other_property": str(home.id), "tone": "warm",
            "subject_text": "Votre appel", "message": "Merci pour votre appel au sujet de [bien]."}
    assert client.post(f"/letters/{letter.id}", data=form, follow_redirects=False).status_code == 303
    session.refresh(letter)
    assert (letter.other_name, letter.other_address, letter.other_email, letter.property_id) == (
        "Mme Claire Durand", "8 allée des Pins\n31400 Toulouse", "claire.durand@example.org", home.id)
    output, ctx = _text(session, owner, letter)
    assert ctx.email == "claire.durand@example.org" and ctx.has_recipient
    assert output.body.startswith(f"Bonjour Mme Claire Durand,\n\nMerci pour votre appel au sujet de {home.name}.")
    assert "Mme Claire Durand" in client.get("/letters").text  # listed by the typed name
    # Checked: a broken e-mail, someone else's property.
    assert client.post(f"/letters/{letter.id}", data={**form, "other_email": "pas-un-mail"}).status_code == 400
    other_owner = create_user(session, "bruno")
    elsewhere = _property(session, other_owner, name="Ailleurs")
    assert client.post(f"/letters/{letter.id}", data={**form, "other_property": str(elsewhere.id)}).status_code in (400, 403, 404)
    session.refresh(letter)
    assert letter.property_id == home.id
    # Back to someone of the lists: the typed recipient is dropped.
    plumber = svc.recipients(session, owner.id, "free")[0]["value"]
    client.post(f"/letters/{letter.id}", data={"recipient": plumber, "message": "Bonjour"}, follow_redirects=False)
    session.refresh(letter)
    assert letter.other_name is None and letter.other_address is None
    # Every kind of letter can go to a typed recipient, with the address on the printed letter.
    for kind in svc.KINDS:
        typed = svc.create(session, owner, kind, "o")
        typed.other_name, typed.other_address, typed.property_id = "M. Paul Roux", "1 rue Haute\n31000 Toulouse", home.id
        output, ctx = _text(session, owner, typed)
        assert ctx.recipient_name == "M. Paul Roux" and output.body
        if output.letter:
            text = "".join(page.extract_text() for page in PdfReader(BytesIO(svc.letter_pdf(typed, ctx, output))).pages)
            assert "M. Paul Roux" in text and "1 rue Haute" in text


def test_free_message_to_any_contact_with_placeholders_and_logged_in_exchanges(session, owner, home, client_for):
    from app.models import Interaction
    from app.services.contacts import create_contact

    plumber = create_contact(session, "person", "Marc Durand", owner.id, first_name="Marc", email="marc@example.org")
    template = Letter(owner_id=owner.id, kind="free", title="Merci", is_template=True,
                      options=json.dumps({"subject_text": "Merci [prénom]", "message": "Merci pour votre passage.\n\nÀ bientôt."}))
    session.add(template)
    session.commit()
    client = client_for(owner)
    page = client.get(f"/contacts/{plumber.id}/letters").text
    assert "Message libre" in page and f"free|k{plumber.id}|{template.id}" in page
    response = client.post(f"/contacts/{plumber.id}/letters", data={"choice": f"free|k{plumber.id}|{template.id}"},
                           follow_redirects=False)
    letter = session.get(Letter, int(response.headers["location"].rsplit("/", 1)[1]))
    output, _ = _text(session, owner, letter)
    assert output.subject == "Merci Marc" and output.body.startswith("Bonjour Marc,\n\nMerci pour votre passage.\n\nÀ bientôt.")
    assert client.post(f"/contacts/{plumber.id}/letters", data={"choice": "free|k999|"}).status_code == 400
    svc.mark_sent(session, owner, letter)
    logged = session.exec(select(Interaction).where(Interaction.contact_id == plumber.id)).one()
    assert (logged.kind, logged.direction, logged.subject) == ("email", "outgoing", "Merci Marc")
    # A candidate's contact is offered the candidate letters.
    lea = candidates.add(session, home.id, {"name": "Léa Petit", "email": "lea@example.org"}, owner.id)
    offered = [item["value"] for item in svc.for_contact(session, owner.id, lea.contact_id)["choices"]]
    assert f"visit|c{lea.id}|" in offered and f"received|c{lea.id}|" in offered and f"refuse|c{lea.id}|" in offered


def test_a_date_can_be_a_delay_after_the_registered_letter_is_received(session, owner, client_for):
    parking = _property(session, owner, kind="parking", name="Place 7")
    driver = save_tenant(session, parking.id, {"name": "Tom Roux", "rent_cents": 8000, "charges_cents": 0,
                                                "deposit_cents": 0, "lease_start": date(2025, 1, 1)})
    letter = _letter(session, owner, "notice", f"t{driver.id}", notice_months="1", end_date_after="1m", delivery="lrar")
    output, ctx = _text(session, owner, letter)
    values = svc.values(letter, ctx)
    # Estimated from today plus the days of delivery, for the checks, the tasks and the variables.
    assert values["end_date_after"] == "1m" and values["end_date"] == date(2026, 4, 5)
    assert "prendra fin un mois après la réception de cette lettre recommandée" in output.letter[0]
    assert "un mois après la réception de cette lettre recommandée" in output.body
    notes = svc.checks(letter, ctx, values)
    assert any(level == "info" and "Fin estimée au 05/04/2026" in text for level, text in notes)
    # Shorter than the notice of the contract: a warning.
    letter = _letter(session, owner, "notice", f"t{driver.id}", notice_months="2", end_date_after="15d", delivery="hand")
    output, ctx = _text(session, owner, letter)
    assert "quinze jours après la remise de cette lettre en main propre" in output.letter[0]
    assert any(level == "warning" and "plus court que le préavis" in text
               for level, text in svc.checks(letter, ctx, svc.values(letter, ctx)))
    # Once sent, the estimate starts from the day sent: the exit task is due then.
    svc.mark_sent(session, owner, letter, date(2026, 3, 10))
    assert svc.values(letter, svc.context(session, owner, letter))["end_date"] == date(2026, 3, 28)

    # The editor offers the delays; an unknown one is refused; a template keeps the delay.
    client = client_for(owner)
    letter = _letter(session, owner, "notice", f"t{driver.id}")
    page = client.get(f"/letters/{letter.id}").text
    assert 'name="end_date_after"' in page and "1 mois après réception" in page
    response = client.post(f"/letters/{letter.id}", data={"end_date_after": "1m", "notice_months": "1", "tone": "sober",
                                                           "closing": "auto", "delivery": "lrar"})
    assert response.status_code in (200, 303)
    session.refresh(letter)
    assert svc.stored(letter)["end_date_after"] == "1m"
    with pytest.raises(ValueError):
        svc.parse("notice", svc.context(session, owner, letter), {"end_date_after": "1an", "notice_months": "1",
                                                                  "tone": "sober", "closing": "auto", "delivery": "lrar"})
    template = svc.save_as_template(session, owner, letter, "Fin de parking — un mois")
    assert svc.stored(template)["end_date_after"] == "1m"
