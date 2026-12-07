"""Every search box and filter, with text and with empty filters (« Tous les biens »…)."""

from datetime import date

import pytest

from app.services.properties import create_property, parse_property_form
from app.services.tenancy import save_tenant
from app.services.users import create_user


@pytest.fixture
def setup(session, client_for, monkeypatch):
    from app.services import text_index

    monkeypatch.setattr(text_index, "_fts_available", False)  # no text index in the test database
    owner = create_user(session, "Claire Martin")
    values = parse_property_form({"kind": "apartment", "name": "Studio", "address": "1 rue A, Toulouse"}, owner, session)
    property_ = create_property(session, owner.id, values)
    save_tenant(session, property_.id, {"name": "Léa Martin", "rent_cents": 50000, "charges_cents": 0,
                                         "deposit_cents": 0, "lease_start": date(2026, 1, 1)})
    return client_for(owner), property_


def test_empty_query_parameters_use_defaults(setup):
    client, property_ = setup
    pid = property_.id
    for url in (
        "/contacts?query=&role=&property_id=",
        "/contacts?query=Léa&role=&property_id=",
        f"/contacts?query=a&role=tenant&property_id={pid}",
        "/search?query=Léa", "/search?query=",
        "/documents?search=bail&origin=&sort=", "/documents?page=",
        f"/properties/{pid}/documents?search=bail&folder=&category=&year=&sort=&page=&sensitive=",
        f"/properties/{pid}/documents?text_query=loyer",
        f"/properties/{pid}/inventory?category=&query=chaise&documents_query=&imported=",
        f"/properties/{pid}/invoices?page=",
        f"/properties/{pid}/inspections?tenant_id=",
        f"/properties/{pid}/timeline?limit=",
        "/imports?property_id=", "/import/template?property_id=&prefill=",
    ):
        response = client.get(url)
        assert response.status_code == 200, (url, response.status_code)


def test_dashboard_counts_rented_properties_not_properties(session, client_for):
    import re

    from app.services.properties import create_property, parse_property_form
    from app.services.users import create_user

    owner = create_user(session, "Rented")
    for name in ("Loué", "Vacant"):
        values = parse_property_form({"kind": "apartment", "name": name, "address": "1 rue A, Toulouse"}, owner, session)
        property_ = create_property(session, owner.id, values)
        if name == "Loué":
            save_tenant(session, property_.id, {"name": "Léa", "rent_cents": 50000, "charges_cents": 0,
                                                 "deposit_cents": 0, "lease_start": date(2026, 1, 1)})
    page = client_for(owner).get("/").text
    assert re.search(r"Biens loués</dt><dd>1 <small>sur 2</small>", page)


def test_sidebar_lists_active_properties(client_for, session):
    from app.services.properties import create_property, parse_property_form
    from app.services.users import create_user

    owner = create_user(session, "Claire")
    ids = []
    for name in ("Studio", "Ancien parking"):
        values = parse_property_form({"kind": "apartment", "name": name, "address": "1 rue X"}, owner, session)
        ids.append(create_property(session, owner.id, values).id)
    from app.models import Property
    old = session.get(Property, ids[1])
    old.archived = True
    session.add(old)
    session.commit()
    client = client_for(owner)
    home = client.get("/").text
    assert 'id="nav-properties" class="nav-sub"' in home and "Ancien parking</span>" not in home
    page = client.get(f"/properties/{ids[0]}").text
    assert 'class="nav-sub is-open"' in page and f'href="/properties/{ids[0]}" title="Studio" aria-current="page"' in page
