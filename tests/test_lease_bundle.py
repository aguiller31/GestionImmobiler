"""« Dossier du bail »: the lease and the files of its ticked annexes in one PDF (LEASE-BUNDLE)."""

import io
from dataclasses import replace
from datetime import date

import pytest
from PIL import Image
from pypdf import PdfReader
from sqlmodel import select

from app.inventory_enums import InventoryCategory, InventoryCondition
from app.models import Diagnostic, Document, InventoryItem, InventoryRoom
from app.routes import landlord
from app.services import charges_list, lease_bundle, lease_doc
from app.services.documents import upload_document
from app.services.properties import create_property, parse_property_form
from app.services.simple_pdf import Line, render
from app.services.tenancy import save_tenant
from app.services.users import create_user


@pytest.fixture
def home(session, tmp_path, monkeypatch):
    settings = replace(landlord.settings, data_dir=tmp_path, library_dir=tmp_path / "library")
    monkeypatch.setattr(landlord, "settings", settings)
    owner = create_user(session, "Bailleur Fictif")
    values = parse_property_form({"kind": "apartment", "name": "Studio test", "address": "1 rue Imaginaire"}, owner, session)
    property_ = create_property(session, owner.id, values)
    property_.is_furnished = True
    session.add(property_)
    session.commit()
    tenant = save_tenant(session, property_.id, {
        "name": "Locataire Fictif", "rent_cents": 50000, "charges_cents": 3000, "deposit_cents": 100000,
        "lease_start": date(2026, 9, 1),
    })
    room = InventoryRoom(property_id=property_.id, name="Séjour", name_norm="sejour")
    session.add(room)
    session.flush()
    session.add(InventoryItem(property_id=property_.id, room_id=room.id, label="Canapé", label_norm="canape",
                              category=InventoryCategory.FURNITURE, quantity=1, condition=InventoryCondition.GOOD))
    session.commit()

    def add(name: str, raw: bytes) -> Document:
        document, message = upload_document(session, property_.id, owner.id, name, io.BytesIO(raw), tmp_path,
                                            10_000_000, library_root=settings.library_path)
        assert document is not None, message
        return document

    return owner, property_, tenant, add, settings


def _pdf(text: str, pages: int = 1) -> bytes:
    return render([Line(text, new_page=index > 0) for index in range(pages)], title=text)


def _jpeg() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (400, 560), "white").save(out, "JPEG")
    return out.getvalue()


def test_bundle_finds_each_annex_file_and_joins_them_after_the_lease(client_for, home, session):
    owner, property_, tenant, add, settings = home
    dpe = add("rapport-diag-2026.pdf", _pdf("DPE fictif", pages=2))
    session.add(Diagnostic(property_id=property_.id, kind="dpe", done_on=date(2026, 1, 5), document_id=dpe.id))
    notice = add("Notice d'information.jpg", _jpeg())
    other = add("Facture peinture.pdf", _pdf("Facture"))
    session.commit()

    pieces = {piece.key: piece for piece in lease_bundle.plan(session, property_, tenant)}
    # Default annexes of a furnished lease: dpe, erp, notice, inspection, surface, repairs, charges, inventory.
    assert list(pieces)[0] == "lease" and pieces["lease"].generated
    assert pieces["dpe"].document.id == dpe.id and pieces["dpe"].guess == "diagnostic"
    assert pieces["notice"].document.id == notice.id and pieces["notice"].guess == "name"
    assert pieces["inventory"].generated and pieces["erp"].missing and pieces["inspection"].missing

    client = client_for(owner)
    base = f"/properties/{property_.id}/tenants/{tenant.id}/lease"
    page = client.get(base).text
    assert 'id="dossier"' in page and 'name="doc_dpe"' in page and "Document lié au diagnostic." in page
    response = client.post(f"{base}/bundle", data={"action": "download"})
    assert response.headers["content-type"] == "application/pdf"
    reader = PdfReader(io.BytesIO(response.content))
    lease_pages = len(PdfReader(io.BytesIO(lease_doc.lease_pdf(
        owner, property_, tenant, lease_doc.load_options(property_, tenant)))).pages)
    charges_pages = len(PdfReader(io.BytesIO(charges_list.pdf(property_, tenant))).pages)
    # Contents + lease + DPE (2 pages) + the notice scan (1 page) + the printed inventory and charges list.
    assert len(reader.pages) == 1 + lease_pages + 2 + 1 + charges_pages + 1
    contents = reader.pages[0].extract_text()
    assert "1. Bail — pages 2 à" in contents and "Diagnostic de performance" in contents
    assert "remises à part" in contents and "État des risques (ERP)" in contents
    assert "Canapé" in reader.pages[-1 - charges_pages].extract_text()
    assert "Liste des charges récupérables" in reader.pages[-charges_pages].extract_text()
    assert [item.title for item in reader.outline][:2] == ["Bail", "Diagnostic de performance énergétique (DPE)"]

    # Another document in place of a guess, the inventory left out: kept for next time.
    response = client.post(f"{base}/bundle", data={"action": "keep", "doc_erp": str(other.id), "doc_inventory": ""},
                           follow_redirects=False)
    assert response.status_code == 303 and "bundle=kept" in response.headers["location"]
    session.refresh(tenant)
    again = {piece.key: piece for piece in lease_bundle.plan(session, property_, tenant)}
    assert again["erp"].document.id == other.id and again["inventory"].missing and again["erp"].guess == "saved"
    # Guesses are not stored: only what differs from them, and the lease form's autosave keeps it.
    assert set(lease_doc.stored(tenant)["bundle"]) == {"erp", "inventory"}
    client.post(base, data={"action": "keep", "furnished": "1", "duration": "1y"})
    session.refresh(tenant)
    assert lease_doc.stored(tenant)["bundle"] == {"erp": str(other.id), "inventory": ""}
    # A document of another property, or « generated » for an annex the app cannot print, is refused.
    response = client.post(f"{base}/bundle", data={"action": "download", "doc_erp": "999999"}, follow_redirects=False)
    assert "error=" in response.headers["location"]
    assert lease_bundle.remember_choices(tenant, {"doc_erp": "generated"},
                                         lease_bundle.plan(session, property_, tenant),
                                         lease_bundle.usable_documents(session, property_.id))[1].choice != "generated"

    # Saved among the documents, in « Locataires et baux ».
    before = len(session.exec(select(Document)).all())
    response = client.post(f"{base}/bundle", data={"action": "save"}, follow_redirects=False)
    assert response.status_code == 303 and "folder=" in response.headers["location"]
    names = [document.display_name for document in session.exec(select(Document)).all()]
    assert len(names) == before + 1 and any(name.startswith("dossier-bail-2026-09-01") for name in names)


def test_annexes_sent_by_email_and_the_mail_after_signing(client_for, home, session, monkeypatch):
    """Annexes marked « transmise par e-mail » stay out of the file and are listed apart; after the
    signing one e-mail draft carries the signed lease, each guarantor's signed deed and those
    annexes, to the tenant, the co-tenants and the guarantors ticked (TEN-028)."""
    from app.models import CoTenant, LeaseGuarantee
    from app.services import mailer

    owner, property_, tenant, add, settings = home
    tenant.email = "locataire@example.test"
    session.add(tenant)
    session.add(CoTenant(tenant_id=tenant.id, name="Coloc Fictif", email="coloc@example.test"))
    session.add(LeaseGuarantee(tenant_id=tenant.id, kind="person", name="Paul Garant", email="garant@example.test"))
    session.commit()
    notice = add("Notice d'information.pdf", _pdf("Notice"))
    signed = add("Bail signé Locataire Fictif.pdf", _pdf("Bail signé"))
    add("Projet de bail signé.pdf", _pdf("Projet"))  # a draft is never taken for the signed lease
    deed = add("Acte de cautionnement Garant.jpg", _jpeg())
    repairs = add("Décret réparations locatives.pdf", _pdf("Réparations"))

    client = client_for(owner)
    base = f"/properties/{property_.id}/tenants/{tenant.id}/lease"
    client.post(f"{base}/bundle", data={"action": "keep", "doc_notice": "email", "doc_repairs": "email"})
    session.refresh(tenant)
    pieces = {piece.key: piece for piece in lease_bundle.plan(session, property_, tenant)}
    assert pieces["notice"].by_mail and pieces["notice"].found.id == notice.id
    response = client.post(f"{base}/bundle", data={"action": "download"})
    contents = PdfReader(io.BytesIO(response.content)).pages[0].extract_text()
    assert "transmises par e-mail" in contents and "Notice d" in contents
    assert "Notice" not in [item.title for item in PdfReader(io.BytesIO(response.content)).outline]
    # « Transmise par e-mail » is refused for the lease itself.
    assert lease_bundle.remember_choices(tenant, {"doc_lease": "email"}, lease_bundle.plan(session, property_, tenant),
                                         lease_bundle.usable_documents(session, property_.id))[0].choice == ""

    mail = {piece.key: piece for piece in lease_bundle.mail_plan(session, property_, tenant)}
    assert list(mail)[:2] == ["signed_lease", next(key for key in mail if key.startswith("surety_"))]
    assert mail["signed_lease"].document.id == signed.id and mail["signed_lease"].send
    surety_key = list(mail)[1]
    assert mail[surety_key].document.id == deed.id and mail[surety_key].label.endswith("Paul Garant")
    assert mail["notice"].document.id == notice.id and mail["repairs"].document.id == repairs.id
    page = client.get(base).text
    assert 'id="envoi"' in page and 'name="file_signed_lease"' in page and "coloc@example.test" in page

    sent = {}

    def fake_draft(session_, user, to, subject, body, attachments):
        sent.update(to=to, subject=subject, body=body, names=[name for name, _ in attachments])
        return None

    monkeypatch.setattr(mailer, "save_draft_as_user", fake_draft)
    form = {"action": "mail", "to": ["tenant", f"surety_{surety_key[len('surety_'):]}"], "to_other": "agence@example.test",
            f"send_{surety_key}": "1", "send_signed_lease": "1", "send_notice": "1",
            "file_signed_lease": str(signed.id), f"file_{surety_key}": str(deed.id), "file_notice": str(notice.id),
            "file_repairs": str(repairs.id), "extra": [str(repairs.id)], "intro": "Bonjour,\n\nVoici le bail."}
    response = client.post(f"{base}/after-signing", data=form, follow_redirects=False)
    assert "after=mailed" in response.headers["location"], response.headers["location"]
    assert sent["to"] == ["locataire@example.test", "garant@example.test", "agence@example.test"]
    assert sent["names"] == ["Bail signé Locataire Fictif.pdf", "Acte de cautionnement Garant.jpg",
                             "Notice d'information.pdf", "Décret réparations locatives.pdf"]
    assert sent["body"].startswith("Bonjour,\n\nVoici le bail.") and "- Bail signé (scan)" in sent["body"]
    assert "Bail signé et annexes" in sent["subject"]
    # The choices are kept: repairs not ticked, the co-tenant not ticked, the message.
    session.refresh(tenant)
    again = {piece.key: piece for piece in lease_bundle.mail_plan(session, property_, tenant)}
    assert not again["repairs"].send and again["notice"].send
    page = client.get(base).text
    assert "Voici le bail." in page

    # Nothing ticked, an unknown document, a bad address, too heavy: refused with a message.
    for bad in ({"action": "mail", "to": ["tenant"]},
                {**form, "file_notice": "999999"},
                {**form, "to_other": "pas-une-adresse"},
                {"action": "mail", "send_signed_lease": "1", "file_signed_lease": str(signed.id)}):
        response = client.post(f"{base}/after-signing", data=bad, follow_redirects=False)
        assert "error=" in response.headers["location"] and "#envoi" in response.headers["location"]
    pieces = lease_bundle.mail_plan(session, property_, tenant)
    with pytest.raises(ValueError, match="Mo"):
        lease_bundle.mail_attachments(pieces, [], settings.library_path, limit=10)


def test_inventory_with_photos_in_the_mail_after_signing(client_for, home, session, monkeypatch):
    """The inventory printed by the app, with its items' photos cropped and drawn on, is one of the
    files of « Envoi après la signature », unticked until chosen (TEN-029)."""
    from PIL import Image as PILImage

    from app.models import InventoryItemPhoto
    from app.services import inventory, mailer
    from app.services.photos import upload_photo

    owner, property_, tenant, add, settings = home
    tenant.email = "locataire@example.test"
    session.add(tenant)
    session.commit()
    out = io.BytesIO()
    PILImage.new("RGB", (800, 600), "navy").save(out, "JPEG")
    photo, message = upload_photo(session, property_.id, owner.id, "canape.jpg", io.BytesIO(out.getvalue()),
                                  settings.data_dir, 10_000_000, library_root=settings.library_path)
    assert photo is not None, message
    item = session.exec(select(InventoryItem).where(InventoryItem.property_id == property_.id)).one()
    inventory.attach_photo(session, property_.id, item.id, photo.id)
    link = session.exec(select(InventoryItemPhoto)).one()
    link.edits = '{"ratio":1.3333,"crop":[0,0,0.5,0.5],"strokes":[{"color":"#d62828","width":0.02,' \
                 '"points":[[0.1,0.1],[0.4,0.4]]}]}'
    session.add(link)
    session.commit()

    pdf = lease_bundle.inventory_pdf(session, property_, settings.data_dir, settings.library_path)
    reader = PdfReader(io.BytesIO(pdf))
    text = "".join(page.extract_text() for page in reader.pages)
    assert "Canapé" in text and "Photo : Canapé" in text
    images = [image for page in reader.pages for image in page.images]
    assert len(images) == 1
    shown = PILImage.open(io.BytesIO(images[0].data))
    assert shown.size == (400, 300)  # the crop: a quarter of the photo
    red, green, blue = shown.convert("RGB").getpixel((200, 150))
    assert red > 150 and blue < 120  # the red stroke drawn across it
    assert len(PdfReader(io.BytesIO(lease_bundle.inventory_pdf(session, property_))).pages[0].images) == 0

    pieces = {piece.key: piece for piece in lease_bundle.mail_plan(session, property_, tenant)}
    assert pieces["inventory"].generated and not pieces["inventory"].send
    client = client_for(owner)
    base = f"/properties/{property_.id}/tenants/{tenant.id}/lease"
    page = client.get(base).text
    assert 'value="generated"' in page and "Inventaire avec photos, généré" in page
    preview = client.get(f"{base}/inventory.pdf")
    assert preview.headers["content-type"] == "application/pdf" and len(PdfReader(io.BytesIO(preview.content)).pages[0].images) == 1

    sent = {}
    monkeypatch.setattr(mailer, "save_draft_as_user",
                        lambda _s, _u, to, subject, body, attachments: sent.update(
                            names=[name for name, _ in attachments], body=body))
    response = client.post(f"{base}/after-signing", data={
        "action": "mail", "to": ["tenant"], "send_inventory": "1", "file_inventory": "generated"},
        follow_redirects=False)
    assert "after=mailed" in response.headers["location"], response.headers["location"]
    assert sent["names"] == ["Inventaire avec photos — Studio test.pdf"]
    assert "- Inventaire du mobilier avec photos" in sent["body"]
    session.refresh(tenant)
    again = {piece.key: piece for piece in lease_bundle.mail_plan(session, property_, tenant)}
    assert again["inventory"].generated and again["inventory"].send  # the choice is kept


def test_list_of_recoverable_charges_printed_for_the_lease(client_for, home, session, monkeypatch):
    """The list of recoverable charges (annex of the décret n° 87-713) is printed by the app for the
    lease file and the e-mail after the signing; a document of the property may be chosen instead
    (TEN-052)."""
    from app.services import mailer

    owner, property_, tenant, add, settings = home
    text = "".join(page.extract_text() for page in PdfReader(io.BytesIO(charges_list.pdf(property_, tenant))).pages)
    for words in ("Liste des charges récupérables", "décret n° 87-713", "I. – Ascenseurs et monte-charge",
                  "pompes à chaleur", "VIII. – Impositions et redevances", "Taxe de balayage", "75 %",
                  "Annexe au bail de Locataire Fictif"):
        assert words in text, words

    pieces = {piece.key: piece for piece in lease_bundle.plan(session, property_, tenant)}
    assert pieces["charges_list"].generated and not pieces["charges_list"].missing
    client = client_for(owner)
    base = f"/properties/{property_.id}/tenants/{tenant.id}/lease"
    page = client.get(base).text
    assert "Liste générée par l’application (annexe du décret n° 87-713)" in page and f"{base}/charges.pdf" in page
    preview = client.get(f"{base}/charges.pdf")
    assert preview.headers["content-type"] == "application/pdf"
    response = client.post(f"{base}/bundle", data={"action": "download"})
    assert any(item.title.startswith("Liste des charges récupérables")
               for item in PdfReader(io.BytesIO(response.content)).outline)

    # A file of the property named after it is found instead, and « generated » can still be chosen.
    own = add("Liste charges recuperables.pdf", _pdf("Ma liste"))
    pieces = {piece.key: piece for piece in lease_bundle.plan(session, property_, tenant)}
    assert pieces["charges_list"].document.id == own.id and not pieces["charges_list"].generated
    chosen = lease_bundle.remember_choices(tenant, {"doc_charges_list": "generated"},
                                           lease_bundle.plan(session, property_, tenant),
                                           lease_bundle.usable_documents(session, property_.id))
    assert next(piece for piece in chosen if piece.key == "charges_list").generated

    # Sent by e-mail after the signing, printed by the app.
    tenant.email = "locataire@example.test"
    session.add(tenant)
    session.commit()
    client.post(f"{base}/bundle", data={"action": "keep", "doc_charges_list": "email"})
    sent = {}
    monkeypatch.setattr(mailer, "save_draft_as_user",
                        lambda _s, _u, to, subject, body, attachments: sent.update(
                            names=[name for name, _ in attachments], raw=dict(attachments)))
    response = client.post(f"{base}/after-signing", data={
        "action": "mail", "to": ["tenant"], "send_charges_list": "1", "file_charges_list": "generated"},
        follow_redirects=False)
    assert "after=mailed" in response.headers["location"], response.headers["location"]
    assert sent["names"] == ["Liste des charges récupérables — Studio test.pdf"]
    attached = PdfReader(io.BytesIO(sent["raw"][sent["names"][0]])).pages[0].extract_text()
    assert "Ascenseurs" in attached


def test_list_of_recoverable_charges_can_leave_out_sections_without_object(client_for, home, session):
    """The landlord may leave out the sections without object for the home, named as not
    reproduced, hide the notes and add a précision; nothing can be added to the list (TEN-053)."""
    owner, property_, tenant, _add, _settings = home
    client = client_for(owner)
    base = f"/properties/{property_.id}/tenants/{tenant.id}/lease"
    page = client.get(base).text
    assert "Personnaliser la liste des charges récupérables" in page and 'value="VIII" checked' in page
    kept = ["II", "III", "IV", "VI", "VIII"]
    response = client.post(f"{base}/charges", data={"section": kept, "precision": "Provisions mensuelles, régularisées chaque année."},
                           follow_redirects=False)
    assert "charges=saved" in response.headers["location"]
    session.refresh(tenant)
    assert charges_list.settings(tenant) == {"left_out": ["I", "V", "VII"], "notes": False,
                                             "precision": "Provisions mensuelles, régularisées chaque année."}
    text = "".join(page.extract_text() for page in PdfReader(io.BytesIO(client.get(f"{base}/charges.pdf").content)).pages)
    assert "Ascenseurs et monte-charge." not in text and "III. – Installations individuelles" in text
    assert "non reproduites : I (ascenseurs et monte-charge)" in text
    assert "75 %" not in text and "Précisions du bailleur" in text and "Provisions mensuelles" in text
    # The lease form's autosave keeps these choices.
    client.post(base, data={"action": "keep", "furnished": "1", "duration": "1y"})
    session.refresh(tenant)
    assert charges_list.settings(tenant)["left_out"] == ["I", "V", "VII"]
    # At least one section, and a précision of reasonable length.
    response = client.post(f"{base}/charges", data={"precision": "x"}, follow_redirects=False)
    assert "error=" in response.headers["location"]
    response = client.post(f"{base}/charges", data={"section": ["I"], "precision": "x" * 2001}, follow_redirects=False)
    assert "error=" in response.headers["location"]


def _scan(size=(2480, 3508), kind="JPEG") -> bytes:
    """A heavy fictitious scan: a noisy A4 page at 300 dpi (as a photo or inside a PDF)."""
    import random

    random.seed(7)
    picture = Image.effect_noise(size, 60).convert("RGB")
    out = io.BytesIO()
    picture.save(out, kind, **({"quality": 95} if kind == "JPEG" else {"resolution": 300.0}))
    return out.getvalue()


def test_files_after_signing_downloaded_or_sent_as_a_zip_and_compressed(client_for, home, session, monkeypatch):
    """« Envoi après la signature »: the ticked files download as one zip, go in the e-mail as one
    zip, and can be compressed (scans and photos downscaled) first; the choices are kept (TEN-054)."""
    import zipfile

    from app.services import file_pack, mailer

    owner, property_, tenant, add, settings = home
    tenant.email = "locataire@example.test"
    session.add(tenant)
    session.commit()
    signed = add("Bail signé Locataire Fictif.pdf", _scan(kind="PDF"))
    photo = add("Etat des lieux photo.jpg", _scan())
    client = client_for(owner)
    base = f"/properties/{property_.id}/tenants/{tenant.id}/lease"
    form = {"send_signed_lease": "1", "file_signed_lease": str(signed.id), "extra": [str(photo.id)], "to": ["tenant"]}

    response = client.post(f"{base}/after-signing", data={**form, "action": "zip"}, follow_redirects=False)
    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    assert "attachment" in response.headers["content-disposition"] and ".zip" in response.headers["content-disposition"]
    plain = zipfile.ZipFile(io.BytesIO(response.content))
    assert sorted(plain.namelist()) == ["Bail signé Locataire Fictif.pdf", "Etat des lieux photo.jpg"]
    raw_size = sum(info.file_size for info in plain.infolist())

    small = client.post(f"{base}/after-signing", data={**form, "action": "zip", "compress": "1"})
    light = zipfile.ZipFile(io.BytesIO(small.content))
    assert sum(info.file_size for info in light.infolist()) < raw_size / 2
    pdf = light.read("Bail signé Locataire Fictif.pdf")
    assert len(PdfReader(io.BytesIO(pdf)).pages) == 1  # still a readable PDF
    with Image.open(io.BytesIO(light.read("Etat des lieux photo.jpg"))) as picture:
        assert max(picture.size) <= file_pack.MAX_SIDE

    sent = {}
    monkeypatch.setattr(mailer, "save_draft_as_user",
                        lambda session_, user, to, subject, body, attachments: sent.update(body=body, files=attachments))
    response = client.post(f"{base}/after-signing", data={**form, "action": "mail", "compress": "1", "as_zip": "1"},
                           follow_redirects=False)
    assert "after=mailed" in response.headers["location"]
    [(name, raw)] = sent["files"]
    assert name.endswith(".zip") and len(zipfile.ZipFile(io.BytesIO(raw)).namelist()) == 2
    assert "Dans le fichier zip joint :" in sent["body"]
    page = client.get(base).text
    assert 'name="compress" checked' in page and 'name="as_zip" checked' in page
    # A file that is not a PDF or a picture, or a PDF that cannot be read, goes as it is.
    assert file_pack.compress([("notes.txt", b"abc"), ("x.pdf", b"not a pdf")]) == [("notes.txt", b"abc"), ("x.pdf", b"not a pdf")]
