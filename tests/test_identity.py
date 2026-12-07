from datetime import date

from app.models import Contact, ContactKind, PropertyKind, User
from app.services import rent as rent_svc
from app.services import rent_mail
from app.services.identity import display_name, landlord_lines, tenant_address
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user


def _lease(session, kind="apartment", contact_address=None):
    owner = create_user(session, "claire")
    values = parse_property_form({"kind": kind, "name": "Bien", "address": "12 rue du Capitole, Toulouse"}, owner, session)
    property_ = create_property(session, owner.id, values)
    contact = Contact(display_name="Léa Petit", user_id=owner.id, kind=ContactKind.PERSON, address=contact_address)
    session.add(contact)
    session.commit()
    tenant = save_tenant(session, property_.id, {
        "name": "Léa Petit", "email": "lea@exemple.fr", "rent_cents": 52000, "charges_cents": 4000,
        "deposit_cents": 52000, "lease_start": date(2026, 1, 1), "rent_due_day": 5,
        "rent_tracking_since": date(2026, 1, 1), "contact_id": contact.id,
    })
    return owner, property_, tenant


def test_display_name_and_lines():
    user = User(name="claire")
    assert display_name(user) == "claire" and landlord_lines(user) == []
    user.first_name, user.last_name = "Claire", "Martin"
    user.postal_address, user.phone, user.email = "3 rue des Lilas\n31000 Toulouse", "06 12 34 56 78", "c@m.fr"
    assert display_name(user) == "Claire Martin"
    assert landlord_lines(user) == ["3 rue des Lilas", "31000 Toulouse", "Tél. 06 12 34 56 78", "c@m.fr"]


def test_tenant_address_fallbacks(session):
    _, property_, tenant = _lease(session, contact_address="8 allée des Pins\n33000 Bordeaux")
    assert tenant_address(tenant, property_) == ["8 allée des Pins", "33000 Bordeaux"]
    _, flat, tenant = _lease(session)
    assert tenant_address(tenant, flat) == ["12 rue du Capitole, Toulouse"]
    _, parking, tenant = _lease(session, kind=PropertyKind.PARKING.value)
    assert tenant_address(tenant, parking) == []


def test_profile_form_and_receipt(client_for, session):
    owner, property_, tenant = _lease(session, contact_address="8 allée des Pins, Bordeaux")
    client = client_for(owner)
    assert "Mon profil" in client.get("/settings/account").text
    response = client.post("/settings/account/profile", data={
        "first_name": "Claire", "last_name": "Martin", "phone": "06 12 34 56 78",
        "email": "claire@exemple.fr", "postal_address": "3 rue des Lilas, 31000 Toulouse",
    }, follow_redirects=False)
    assert response.status_code == 303
    session.refresh(owner)
    assert (owner.first_name, owner.last_name, owner.email) == ("Claire", "Martin", "claire@exemple.fr")
    assert client.post("/settings/account/profile", data={"email": "pas-un-email"}).status_code == 400

    rent_svc.set_payment(session, tenant, "2026-03", True, owner.id)
    page = client.get(f"/properties/{property_.id}/tenants/{tenant.id}/receipts/2026-03")
    assert "Claire Martin" in page.text and "8 allée des Pins" in page.text
    pdf = rent_mail.receipt_pdf(rent_mail.receipt_data(session, property_, tenant, "2026-03", owner))
    for text in ("Claire Martin", "3 rue des Lilas", "06 12 34 56 78", "8 allée des Pins"):
        assert text.encode("cp1252") in pdf
