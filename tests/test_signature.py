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
