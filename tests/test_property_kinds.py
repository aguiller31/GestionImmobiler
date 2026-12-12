from datetime import date

from app.models import AccessItem, Property
from app.services.properties import create_property, features, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user
from sqlmodel import select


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
    assert "Clés, badges et télécommandes" in page and 'data-tab-link="suivi"' in page
    assert page.index('id="sec-access"') < page.index('id="sec-tenants"')  # first thing for a parking

    response = client.post(f"/properties/{parking.id}/access-items", follow_redirects=False, data={
        "kind": "badge", "label": "n° 4512", "quantity": "1", "tenant_id": str(tenant.id), "handed_on": "2025-01-01"})
    assert response.status_code == 303 and response.headers["location"].endswith("#sec-access")
    item = session.exec(select(AccessItem)).one()
    page = client.get(f"/properties/{parking.id}").text
    assert "n° 4512" in page and "À récupérer" in page  # lease ended, badge not back
    assert client.post(f"/properties/{parking.id}/access-items", data={"kind": "badge", "quantity": "0"}).status_code == 400
    client.post(f"/properties/{parking.id}/access-items/{item.id}/returned")
    session.refresh(item)
    assert item.returned_on == date.today()
    assert "À récupérer" not in client.get(f"/properties/{parking.id}").text
    client.post(f"/properties/{parking.id}/access-items/{item.id}/delete")
    assert len(session.exec(select(AccessItem)).all()) == 0


def test_box_and_flat_keep_inventory_and_tabs(client_for, session):
    owner = create_user(session, "Claire")
    box = _property(session, owner, "parking", enclosed="on")
    flat = _property(session, owner, "apartment")
    client = client_for(owner)
    assert f'href="/properties/{box.id}/inventory"' in client.get(f"/properties/{box.id}").text
    page = client.get(f"/properties/{flat.id}").text
    assert f'href="/properties/{flat.id}/inventory"' in page and "Locations courtes" in page
    for key in ("apercu", "suivi", "echanges", "projets", "historique"):
        assert f'id="panel-{key}"' in page and f'data-tab-link="{key}"' in page
    # One tab bar: the parts of the overview sit in the property's bar, with its other areas.
    assert 'role="tablist"' not in page and page.count('class="property-tabs"') == 1
    assert page.index('id="sec-documents"') < page.index('id="panel-suivi"')  # recent documents in the overview
    assert '<details class="key-info-add-wrap" open>' in page  # nothing yet: the add form is open
    client.post(f"/properties/{flat.id}/key-info", data={"label": "Syndic", "value": "Syndic Fictif"})
    page = client.get(f"/properties/{flat.id}").text
    assert '<details class="key-info-add-wrap">' in page  # folded once there is something to show
    assert '<details class="key-info-add-wrap" open>' in client.post(
        f"/properties/{flat.id}/key-info", data={"label": "Code", "value": "1234"}, headers={"HX-Request": "true"}).text
    assert f'href="/properties/{flat.id}/invoices"' in client.get(f"/properties/{flat.id}/invoices").text
    assert page.index('id="sec-tenants"') < page.index('id="sec-access"')
    edit = client.get(f"/properties/{box.id}/edit").text
    assert 'name="enclosed" checked' in edit
    session.refresh(box)
    assert isinstance(box, Property)


def test_access_item_and_diagnostic_can_be_edited_and_linked(session, client_for):
    from datetime import date

    from app.models import AccessItem, Diagnostic, Document, DocumentCategory
    from app.services.properties import create_property, parse_property_form
    from app.services.users import create_user

    user = create_user(session, "Alice")
    home = create_property(session, user.id, parse_property_form(
        {"kind": "apartment", "name": "Studio", "address": "1 rue A, 31000 Toulouse"}, user, session))
    other = create_property(session, user.id, parse_property_form(
        {"kind": "apartment", "name": "Autre", "address": "2 rue B, 31000 Toulouse"}, user, session))
    client = client_for(user)
    client.post(f"/properties/{home.id}/access-items", data={"kind": "key", "quantity": "2"})
    item = session.exec(select(AccessItem)).one()
    page = client.get(f"/properties/{home.id}").text
    assert f'popovertarget="access-edit-{item.id}"' in page
    response = client.post(f"/properties/{home.id}/access-items/{item.id}",
                           data={"kind": "badge", "label": "n° 12", "quantity": "1", "notes": "portail"},
                           follow_redirects=False)
    assert response.status_code == 303
    session.refresh(item)
    assert (item.kind, item.label, item.quantity, item.notes) == ("badge", "n° 12", 1, "portail")
    assert client.post(f"/properties/{other.id}/access-items/{item.id}", data={"kind": "key"}).status_code == 404

    def document(property_id, name):
        row = Document(property_id=property_id, display_name=name, original_name=f"{name}.pdf", sha256=name[0] * 64,
                       mime="application/pdf", size_bytes=1, category=DocumentCategory.DIAGNOSTICS, uploaded_by=user.id)
        session.add(row)
        session.commit()
        return row

    report, foreign = document(home.id, "DPE 2025"), document(other.id, "Ailleurs")
    client.post(f"/properties/{home.id}/diagnostics", data={"kind": "erp", "done_on": "2025-05-02"})
    diagnostic = session.exec(select(Diagnostic)).one()
    edit = client.get(f"/properties/{home.id}/diagnostics?edit={diagnostic.id}").text
    assert "Modifier le diagnostic" in edit and 'value="2025-05-02"' in edit and "DPE 2025" in edit
    response = client.post(f"/properties/{home.id}/diagnostics/{diagnostic.id}",
                           data={"kind": "dpe", "done_on": "2025-05-03", "dpe_class": "C", "document_id": str(report.id)},
                           follow_redirects=False)
    assert response.status_code == 303
    session.refresh(diagnostic)
    assert (diagnostic.kind, diagnostic.done_on, diagnostic.dpe_class, diagnostic.document_id) == (
        "dpe", date(2025, 5, 3), "C", report.id)
    assert f"/documents/{report.id}/preview" in client.get(f"/properties/{home.id}/diagnostics").text
    bad = client.post(f"/properties/{home.id}/diagnostics/{diagnostic.id}",
                      data={"kind": "dpe", "done_on": "2025-05-03", "document_id": str(foreign.id)})
    assert bad.status_code == 400 and "n’appartient pas à ce bien" in bad.text
