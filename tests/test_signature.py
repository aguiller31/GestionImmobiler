import io
from datetime import date

import pytest
from PIL import Image, ImageDraw

from app.models import UserSignature
from app.services import rent as rent_svc
from app.services import rent_mail
from app.services import signature
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user


def _png(transparent: bool = True) -> bytes:
    image = Image.new("RGBA" if transparent else "RGB", (800, 400), (0, 0, 0, 0) if transparent else "white")
    ImageDraw.Draw(image).line([(100, 300), (300, 100), (500, 280)], fill=(20, 30, 120, 255), width=8)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def test_normalize_crops_flattens_and_rejects_bad_files():
    jpeg, width, height = signature.normalize(_png())
    assert jpeg.startswith(b"\xff\xd8") and width < 800 and height < 400
    with pytest.raises(ValueError):
        signature.normalize(b"not an image")
    blank = io.BytesIO()
    Image.new("RGB", (50, 50), "white").save(blank, "PNG")
    with pytest.raises(ValueError):
        signature.normalize(blank.getvalue())


def test_upload_shows_on_profile_receipt_and_pdf(client_for, session):
    owner = create_user(session, "Claire Martin")
    values = parse_property_form({"kind": "apartment", "name": "Studio", "address": "1 rue X"}, owner, session)
    home = create_property(session, owner.id, values)
    tenant = save_tenant(session, home.id, {"name": "Léa", "rent_cents": 50000, "charges_cents": 0, "deposit_cents": 0,
                                            "lease_start": date(2026, 1, 1), "rent_tracking_since": date(2026, 1, 1)})
    rent_svc.set_payment(session, tenant, "2026-03", True, owner.id)
    client = client_for(owner)
    receipt_url = f"/properties/{home.id}/tenants/{tenant.id}/receipts/2026-03"
    assert "Ajoutez votre signature" in client.get(receipt_url).text
    pdf_without = rent_mail.receipt_pdf(rent_mail.receipt_data(session, home, tenant, "2026-03", owner))
    assert b"/DCTDecode" not in pdf_without

    assert client.post("/settings/account/signature", files={"signature": ("s.txt", b"nope", "text/plain")}).status_code == 400
    response = client.post("/settings/account/signature", files={"signature": ("s.png", _png(), "image/png")},
                           follow_redirects=False)
    assert response.status_code == 303
    assert session.get(UserSignature, owner.id) is not None
    assert 'class="signature-image"' in client.get("/settings/account").text
    assert 'class="signature-image"' in client.get(receipt_url).text
    image = client.get("/settings/account/signature.jpg")
    assert image.status_code == 200 and image.content.startswith(b"\xff\xd8")
    session.expire_all()
    pdf = rent_mail.receipt_pdf(rent_mail.receipt_data(session, home, tenant, "2026-03", owner))
    assert b"/DCTDecode" in pdf and b"/Im1 Do" in pdf
    client.post("/settings/account/signature/delete")
    session.expire_all()
    assert session.get(UserSignature, owner.id) is None
    assert client.get("/settings/account/signature.jpg").status_code == 404


def _signed_owner(session):
    owner = create_user(session, "Claire Martin")
    values = parse_property_form({"kind": "apartment", "name": "Studio", "address": "1 rue X"}, owner, session)
    home = create_property(session, owner.id, values)
    tenant = save_tenant(session, home.id, {"name": "Léa", "rent_cents": 50000, "charges_cents": 0, "deposit_cents": 0,
                                            "lease_start": date(2026, 1, 1), "rent_tracking_since": date(2026, 1, 1),
                                            "rent_due_day": 5})
    rent_svc.set_payment(session, tenant, "2026-03", True, owner.id)
    signature.save(session, owner.id, _png())
    return owner, home, tenant


def _pdf_text(pdf: bytes) -> str:
    from pypdf import PdfReader

    return " ".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)


def test_signature_is_preceded_by_lu_et_approuve_and_can_be_left_out(session):
    owner, home, tenant = _signed_owner(session)
    data = rent_mail.receipt_data(session, home, tenant, "2026-03", owner)
    signed = rent_mail.receipt_pdf(data)
    assert b"/DCTDecode" in signed and "Lu et approuvé" in _pdf_text(signed)
    token = signature.set_wanted(False)
    try:
        unsigned = rent_mail.receipt_pdf(data)
        assert signature.url(owner) is None and signature.url(owner, always=True)
    finally:
        signature.reset_wanted(token)
    assert b"/DCTDecode" not in unsigned and "Lu et approuvé" not in _pdf_text(unsigned)


def test_each_document_asks_with_or_without_signature(client_for, session):
    owner, home, tenant = _signed_owner(session)
    client = client_for(owner)
    base = f"/properties/{home.id}/tenants/{tenant.id}"
    # Every page marks the user as having a signature, so the boxes « Avec ma signature » appear.
    page = client.get(f"/properties/{home.id}").text
    assert "data-has-signature" in page and 'data-signable="receipt"' in page
    assert 'data-sign-toggle="receipt"' in page
    lease = client.get(f"{base}/lease").text
    assert 'data-sign-toggle="lease"' in lease and 'data-signable="amendment"' in lease
    # ?signature=0 leaves the signature out of a PDF and of a printable page.
    assert b"/DCTDecode" in client.get(f"{base}/receipts/2026-03/pdf").content
    assert b"/DCTDecode" not in client.get(f"{base}/receipts/2026-03/pdf?signature=0").content
    html = client.get(f"{base}/receipts/2026-03").text
    assert 'class="signature-image"' in html and "Lu et approuvé" in html and "data-sign-reload" in html
    html = client.get(f"{base}/receipts/2026-03?signature=0").text
    assert 'class="signature-image"' not in html and "Ajoutez votre signature" not in html
    # The choice holds for one request only, and the settings page always shows the signature.
    assert b"/DCTDecode" in client.get(f"{base}/receipts/2026-03/pdf").content
    assert 'class="signature-image"' in client.get("/settings/account?signature=0").text
    # A POST that produces a PDF reads the choice from its address too.
    amendment = {"subject": "Parking", "text": "Ajout d’une place.", "action": "download"}
    assert b"/DCTDecode" in client.post(f"{base}/amendment", data=amendment).content
    assert b"/DCTDecode" not in client.post(f"{base}/amendment?signature=0", data=amendment).content


def test_user_flag_follows_the_saved_signature_and_the_migration_sets_it(session):
    from app.db import _migration_user_has_signature
    from app.models import User

    owner = create_user(session, "Claire")
    assert not signature.offered(owner)
    signature.save(session, owner.id, _png())
    assert signature.offered(session.get(User, owner.id))
    signature.delete(session, owner.id)
    assert not signature.offered(session.get(User, owner.id))
    # A signature saved before the column existed: the migration sets the flag.
    session.add(UserSignature(user_id=owner.id, jpeg=b"x", width=1, height=1))
    session.commit()
    _migration_user_has_signature(session.connection())
    session.commit()
    session.expire_all()
    assert session.get(User, owner.id).has_signature
