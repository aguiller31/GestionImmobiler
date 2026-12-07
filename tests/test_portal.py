import re
from datetime import date, timedelta

from app.models import Task
from app.services import portal
from app.services import rent as rent_svc
from app.services.auth import set_password
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user
from sqlmodel import select


def _lease(session):
    owner = create_user(session, "Claire")
    owner.phone = "06 11 22 33 44"
    home = create_property(session, owner.id, parse_property_form(
        {"kind": "apartment", "name": "T2", "address": "1 rue X"}, owner, session))
    tenant = save_tenant(session, home.id, {
        "name": "Léa Petit", "rent_cents": 60000, "charges_cents": 5000, "deposit_cents": 0,
        "lease_start": date(2026, 1, 1), "rent_due_day": 5, "rent_tracking_since": date(2026, 1, 1),
    })
    return owner, home, tenant


def test_link_lifecycle(session):
    _, _, tenant = _lease(session)
    token = portal.create_link(session, tenant)
    assert tenant.portal_token_hash != token and portal.find(session, token).id == tenant.id
    new = portal.create_link(session, tenant)
    assert portal.find(session, token) is None and portal.find(session, new) is not None
    tenant.lease_end = date.today() - timedelta(days=200)
    assert portal.find(session, new) is None
    tenant.lease_end = None
    portal.revoke(session, tenant)
    assert portal.find(session, new) is None


def test_portal_pages_work_without_signing_in(client_for, session):
    owner, home, tenant = _lease(session)
    rent_svc.set_payment(session, tenant, "2026-02", True, owner.id)
    landlord_client = client_for(owner)
    page = landlord_client.post(f"/properties/{home.id}/tenants/{tenant.id}/portal")
    link = re.search(r'value="(http[^"]+/locataire/[^"]+)"', page.text).group(1)
    token = link.rsplit("/", 1)[1]
    set_password(session, owner, "un mot de passe solide", "un mot de passe solide")  # sign-in now required

    from fastapi.testclient import TestClient

    from app.main import app

    tenant_client = TestClient(app)
    view = tenant_client.get(f"/locataire/{token}")
    assert view.status_code == 200 and "Bonjour Léa Petit" in view.text
    assert "06 11 22 33 44" in view.text and "Février 2026" in view.text
    pdf = tenant_client.get(f"/locataire/{token}/quittances/2026-02.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert tenant_client.get(f"/locataire/{token}/quittances/2026-03.pdf").status_code == 404
    assert tenant_client.post(f"/locataire/{token}/signalement", data={"text": "x"}).status_code == 400
    sent = tenant_client.post(f"/locataire/{token}/signalement", data={"text": "Le chauffe-eau fuit."}, follow_redirects=False)
    assert sent.status_code == 303
    assert session.exec(select(Task)).one().title == "Signalement de Léa Petit : Le chauffe-eau fuit."
    assert tenant_client.get("/locataire/wrong-token").status_code == 404
    # The tenant link opens nothing else.
    assert tenant_client.get(f"/properties/{home.id}", follow_redirects=False).status_code in (303, 307, 401)
