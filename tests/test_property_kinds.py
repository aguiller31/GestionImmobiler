from datetime import date

from app.models import AccessItem, Property
from app.services.properties import create_property, features, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user


def _property(session, owner, kind, **extra):
    values = parse_property_form({"kind": kind, "name": f"Bien {kind}", "address": "1 rue X", **extra}, owner, session)
    return create_property(session, owner.id, values)


def test_features_follow_the_kind(session):
    owner = create_user(session, "Claire")
    parking = _property(session, owner, "parking")
    box = _property(session, owner, "parking", enclosed="on")
    flat = _property(session, owner, "apartment", enclosed="on")
    assert features(parking) == {"inventory": False, "inspections": False, "bookings": False, "access_first": True}
    assert box.enclosed and features(box)["inventory"] and features(box)["inspections"]
    assert not flat.enclosed and features(flat)["bookings"] and not features(flat)["access_first"]


def test_parking_page_has_no_inventory_and_lists_badges(client_for, session):
    owner = create_user(session, "Claire")
    parking = _property(session, owner, "parking")
    tenant = save_tenant(session, parking.id, {"name": "Marc", "rent_cents": 8000, "charges_cents": 0,
                                               "deposit_cents": 0, "lease_start": date(2025, 1, 1),
                                               "lease_end": date(2026, 6, 30)})
    client = client_for(owner)
    page = client.get(f"/properties/{parking.id}").text
    assert f'href="/properties/{parking.id}/inventory"' not in page
    assert "États des lieux</h2>" not in page and "Locations courtes" not in page
    assert "Clés, badges et télécommandes" in page and 'role="tablist"' in page
    assert page.index('id="sec-access"') < page.index('id="sec-tenants"')  # first thing for a parking

    response = client.post(f"/properties/{parking.id}/access-items", follow_redirects=False, data={
        "kind": "badge", "label": "n° 4512", "quantity": "1", "tenant_id": str(tenant.id), "handed_on": "2025-01-01"})
    assert response.status_code == 303 and response.headers["location"].endswith("#sec-access")
    item = session.query(AccessItem).one()
    page = client.get(f"/properties/{parking.id}").text
    assert "n° 4512" in page and "À récupérer" in page  # lease ended, badge not back
    assert client.post(f"/properties/{parking.id}/access-items", data={"kind": "badge", "quantity": "0"}).status_code == 400
    client.post(f"/properties/{parking.id}/access-items/{item.id}/returned")
    session.refresh(item)
    assert item.returned_on == date.today()
    assert "À récupérer" not in client.get(f"/properties/{parking.id}").text
    client.post(f"/properties/{parking.id}/access-items/{item.id}/delete")
    assert session.query(AccessItem).count() == 0


def test_box_and_flat_keep_inventory_and_tabs(client_for, session):
    owner = create_user(session, "Claire")
    box = _property(session, owner, "parking", enclosed="on")
    flat = _property(session, owner, "apartment")
    client = client_for(owner)
    assert f'href="/properties/{box.id}/inventory"' in client.get(f"/properties/{box.id}").text
    page = client.get(f"/properties/{flat.id}").text
    assert f'href="/properties/{flat.id}/inventory"' in page and "Locations courtes" in page
    for key in ("apercu", "suivi", "echanges", "documents", "projets", "historique"):
        assert f'id="panel-{key}"' in page
    assert page.index('id="sec-tenants"') < page.index('id="sec-access"')
    edit = client.get(f"/properties/{box.id}/edit").text
    assert 'name="enclosed" checked' in edit
    session.refresh(box)
    assert isinstance(box, Property)
