"""Electronic check-in/out report: on-site signatures, signed copy, tenant remarks, remote signing."""

import base64
import io
from dataclasses import replace
from datetime import date, timedelta

import pytest
from PIL import Image, ImageDraw
from pypdf import PdfReader
from sqlmodel import select

from app.inventory_enums import InventoryCategory, InventoryCondition
from app.models import (
    Document,
    InspectionItem,
    InspectionSignature,
    InspectionSigningLink,
    InventoryItem,
    InventoryRoom,
    Task,
)
from app.routes import inspection_signing as signing_routes
from app.services import inspection_signing as signing
from app.services import portal as portal_svc
from app.services.inspections import create_entry, finalize, reopen
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user


def drawing() -> str:
    image = Image.new("RGBA", (300, 120), (255, 255, 255, 0))
    ImageDraw.Draw(image).line([(20, 90), (120, 20), (200, 100), (280, 30)], fill=(0, 0, 0, 255), width=4)
    out = io.BytesIO()
    image.save(out, "PNG")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()


@pytest.fixture
def report(session, tmp_path, monkeypatch):
    monkeypatch.setattr(signing_routes, "settings", replace(signing_routes.settings, data_dir=tmp_path,
                                                            library_dir=tmp_path / "library"))
    owner = create_user(session, "Bailleur Fictif")
    values = parse_property_form({"kind": "apartment", "name": "Studio test", "address": "1 rue Imaginaire"}, owner, session)
    property_ = create_property(session, owner.id, values)
    tenant = save_tenant(session, property_.id, {"name": "Locataire Fictif", "rent_cents": 50000, "charges_cents": 0,
                                                 "deposit_cents": 0, "lease_start": date(2026, 9, 1),
                                                 "email": "locataire@example.test"})
    room = InventoryRoom(property_id=property_.id, name="Séjour", name_norm="sejour")
    session.add(room)
    session.flush()
    session.add(InventoryItem(property_id=property_.id, room_id=room.id, label="Canapé", label_norm="canape",
                              category=InventoryCategory.FURNITURE, quantity=1, condition=InventoryCondition.GOOD))
    session.commit()
    inspection = create_entry(session, property_.id, tenant.id, date(2026, 9, 1), owner.id)
    return owner, property_, tenant, inspection


def test_on_site_signatures_lock_the_content_file_the_pdf_and_reopening_clears_them(client_for, report, session):
    owner, property_, tenant, inspection = report
    client = client_for(owner)
    base = f"/properties/{property_.id}/inspections/{inspection.id}/signatures"
    # A draft cannot be signed.
    response = client.post(base, data={"role": "tenant", "name": "Locataire Fictif", "image": drawing()},
                           follow_redirects=False)
    assert "error=" in response.headers["location"]
    assert "Finalisez d’abord" in client.get(base).text
    finalize(session, inspection.id, ignore_unchecked=True)

    page = client.get(base).text
    assert "data-signature-pad" in page and "js/signature_pad.js" in page and 'value="Locataire Fictif"' in page
    # An empty drawing is refused; the landlord then the tenant sign.
    response = client.post(base, data={"role": "landlord", "name": "Bailleur Fictif", "image": ""}, follow_redirects=False)
    assert "error=" in response.headers["location"]
    client.post(base, data={"role": "landlord", "name": "Bailleur Fictif", "image": drawing()})
    assert session.exec(select(Document)).first() is None  # not filed until the tenant signs too
    response = client.post(base, data={"role": "tenant", "name": "Locataire Fictif", "image": drawing()},
                           follow_redirects=False)
    assert response.headers["location"].endswith("done=signed")
    rows = signing.signatures(session, inspection.id)
    assert [row.role for row in rows] == ["landlord", "tenant"] and signing.is_signed(rows)
    assert all(row.report_hash == signing.content_hash(session, inspection) and row.method == "on_site" for row in rows)
    # Filed in the documents and attached to the report (the lease file finds it).
    document = session.exec(select(Document)).one()
    session.refresh(inspection)
    assert inspection.source_document_id == document.id and document.display_name.endswith("-signe.pdf")
    pdf = PdfReader(io.BytesIO(client.get(f"/properties/{property_.id}/inspections/{inspection.id}/signed.pdf").content))
    text = "".join(page.extract_text() for page in pdf.pages)
    assert "Canapé : Bon état" in text and "Locataire Fictif" in text and "SHA-256" in text and "10 jours" in text
    assert "Signé" in client.get(base).text and "Télécharger le PDF signé" in client.get(base).text

    # Signing again for the same person replaces the signature; a change of content shows.
    client.post(base, data={"role": "tenant", "name": "locataire fictif", "image": drawing()})
    assert len(signing.signatures(session, inspection.id)) == 2
    item = session.exec(select(InspectionItem)).first()
    item.comment = "Tache"
    session.add(item)
    session.commit()
    assert not signing.is_valid(session, inspection, signing.signatures(session, inspection.id))
    # Without a mail account the copy is not sent, with a clear message.
    response = client.post(f"{base}/send-copy", data={"email": "locataire@example.test"}, follow_redirects=False)
    assert "error=" in response.headers["location"]
    # Reopening removes the signatures.
    response = client.post(f"/properties/{property_.id}/inspections/{inspection.id}/reopen", data={"confirmed": "yes"},
                           follow_redirects=False)
    assert response.status_code == 303 and signing.signatures(session, inspection.id) == []


def test_remote_link_shows_the_report_signs_once_and_tenant_remarks_follow_the_legal_delays(client_for, report, session):
    owner, property_, tenant, inspection = report
    finalize(session, inspection.id, ignore_unchecked=True)
    client = client_for(owner)
    base = f"/properties/{property_.id}/inspections/{inspection.id}/signatures"
    page = client.post(f"{base}/link", data={"name": "Locataire Fictif", "email": "locataire@example.test"}).text
    assert "/locataire/edl/" in page and "Il ne sera plus affiché" in page
    token = page.split("/locataire/edl/")[1].split('"')[0]
    assert session.exec(select(InspectionSigningLink)).one().token_hash != token  # only its hash is kept

    public = client_for(None)  # no account
    view = public.get(f"/locataire/edl/{token}")
    assert view.status_code == 200 and "Canapé" in view.text and "Bon état" in view.text and "noindex" in view.headers["x-robots-tag"]
    assert public.get("/locataire/edl/nope").status_code == 404
    assert public.get(f"/locataire/edl/{token}/photos/12345.jpg").status_code == 404
    # The approval is required; then the tenant signs once.
    response = public.post(f"/locataire/edl/{token}/signer", data={"name": "Locataire Fictif", "image": drawing()})
    assert response.status_code == 400 and "J’ai lu" in response.text
    response = public.post(f"/locataire/edl/{token}/signer", data={"name": "Locataire Fictif", "image": drawing(),
                                                                    "approved": "1"}, follow_redirects=False)
    assert response.status_code == 303
    row = session.exec(select(InspectionSignature)).one()
    assert row.method == "remote" and row.role == "tenant"
    assert public.post(f"/locataire/edl/{token}/signer", data={"image": drawing(), "approved": "1"}).status_code == 400
    assert "Votre copie" in public.get(f"/locataire/edl/{token}").text
    # The landlord's signature completes it.
    client.post(base, data={"role": "landlord", "name": "Bailleur Fictif", "image": drawing()})
    rows = signing.signatures(session, inspection.id)
    assert signing.is_signed(rows)
    assert public.get(f"/locataire/edl/{token}/etat-des-lieux.pdf").headers["content-type"] == "application/pdf"

    # Remarks: 10 days after signing; the heating until the end of the first heating month.
    signed = signing.signed_on(rows)
    window = signing.can_remark(inspection, rows, today=signed)
    assert window["general"] and window["until"] == signed + timedelta(days=10)
    late = signed + timedelta(days=11)
    with pytest.raises(ValueError):
        signing.add_remark(session, inspection, "Locataire Fictif", "Joint de baignoire noirci", False, today=late)
    heating_late = signing.can_remark(inspection, rows, today=late)["heating"]
    assert heating_late == (late <= window["heating_until"])
    response = public.post(f"/locataire/edl/{token}/remarques", data={"text": "Tache d’humidité au plafond"},
                           follow_redirects=False)
    assert response.status_code == 303
    assert session.exec(select(Task).where(Task.title.contains("Tache d’humidité"))).first() is not None
    pdf = PdfReader(io.BytesIO(client.get(f"/properties/{property_.id}/inspections/{inspection.id}/signed.pdf").content))
    assert "Tache d’humidité au plafond".replace("’", "'") in "".join(p.extract_text() for p in pdf.pages).replace("’", "'")

    # The tenant's portal lists the signed report, its PDF and the same remark form.
    portal_token = portal_svc.create_link(session, tenant)
    portal = public.get(f"/locataire/{portal_token}").text
    assert "Mes états des lieux" in portal and f"/etats-des-lieux/{inspection.id}.pdf" in portal
    response = public.post(f"/locataire/{portal_token}/etats-des-lieux/{inspection.id}/remarques",
                           data={"text": "Radiateur de la chambre froid", "heating": "1"}, follow_redirects=False)
    assert response.status_code == 303 and "sent=edl" in response.headers["location"]
    assert [remark.heating for remark in signing.remarks(session, inspection.id)] == [False, True]
    assert public.get(f"/locataire/{portal_token}/etats-des-lieux/{inspection.id}.pdf").status_code == 200
    # An expired link no longer opens.
    link = session.exec(select(InspectionSigningLink)).one()
    link.expires_at = signing.utcnow() - timedelta(minutes=1)
    session.add(link)
    session.commit()
    assert public.get(f"/locataire/edl/{token}").status_code == 404
    # Reopening the report also deletes its links.
    reopen(session, inspection.id, confirmed=True)
    signing.clear(session, inspection.id)
    assert session.exec(select(InspectionSigningLink)).first() is None
