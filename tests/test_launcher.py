"""Home pages that show each area as an app tile with a detailed help (UI-024)."""

import re
from datetime import date

from app.models import Document, DocumentCategory, Tenant
from app.services import launcher
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user


def _property(session, user, kind="apartment", name="Appart"):
    values = parse_property_form({"kind": kind, "name": name, "address": "1 rue, Toulouse"}, user, session)
    return create_property(session, user.id, values)


def test_property_home_shows_every_area_as_a_tile_with_help_and_status(session, client_for):
    user = create_user(session, "Alice")
    home = _property(session, user)
    session.add(Tenant(property_id=home.id, name="Martin", rent_cents=50000, charges_cents=0,
                       deposit_cents=0, lease_start=date(2026, 1, 1)))
    session.add(Document(property_id=home.id, display_name="Bail", original_name="bail.pdf",
                         mime="application/pdf", size_bytes=1, sha256="0" * 64,
                         category=DocumentCategory.LEASE_TENANTS, uploaded_by=user.id))
    session.commit()
    page = client_for(user).get(f"/properties/{home.id}")
    assert page.status_code == 200
    text = page.text
    assert "Que voulez-vous faire ?" in text and 'data-panel="accueil"' in text
    # The « Accueil » entry leads the tab bar and is the default panel.
    assert text.index('data-panel="accueil"') < text.index('data-panel="apercu"')
    for label in ("Aperçu", "Documents", "Photos", "Finances", "Contrats", "Inventaire", "États des lieux",
                  "Candidats", "Factures", "Courriers", "Fiche d’urgence"):
        assert f'<span class="app-tile-title">{label}</span>' in text, label
    # Each tile has a help popover tied to its link and a live status.
    tips = re.findall(r'id="(property-tip-[a-z]+)"', text)
    assert len(tips) >= 12 and len(set(tips)) == len(tips)
    for tip in tips:
        assert f'aria-describedby="{tip}"' in text and f'popovertarget="{tip}"' in text
    assert "Loué à Martin" in text and "1 document" in text
    # A tile for a part of this page switches the tab in place.
    assert 'href="#tab-suivi"' in text or f'href="/properties/{home.id}#tab-suivi"' in text


def test_property_tiles_follow_the_kind_of_property(session):
    user = create_user(session, "Alice")
    parking = _property(session, user, kind="parking", name="Box")
    from app.services.properties import features
    counts = launcher.property_counts(session, parking.id)
    assert set(counts) >= {"documents", "photos", "inventory", "expenses"} and not any(counts.values())
    keys = [app["key"] for app in launcher.property_apps(parking, features(parking), counts)]
    assert "inventory" not in keys and "documents" in keys and keys[0] == "apercu"
    apps = launcher.property_apps(parking, {"inventory": True, "inspections": True, "bookings": True}, counts,
                                  late_rents=2)
    keys = [app["key"] for app in apps]
    assert {"inventory", "inspections", "bookings"} <= set(keys)
    assert apps[0]["status"] == "Vacant" and apps[0]["alert"] == "2 loyers en retard"
    assert all(len(app["details"]) > 80 for app in apps)


def test_main_home_shows_main_areas_and_tools_as_tiles(session, client_for):
    user = create_user(session, "Alice")
    _property(session, user)
    session.commit()
    text = client_for(user).get("/").text
    assert "<h1>Accueil</h1>" in text and 'id="mes-biens"' in text
    for label in ("Mes biens", "Documents", "Agenda", "Finances", "Contacts", "Courriers",
                  "Importer des fichiers", "Mes réglages", "Sauvegardes"):
        assert f'<span class="app-tile-title">{label}</span>' in text, label
    assert "1 bien" in text and 'popovertarget="home-tip-agenda"' in text

    main, tools = launcher.home_apps(properties=0, upcoming=0, late_rents=1, counts={}, calls=True, admin=False)
    assert main[0]["status"] == "Aucun bien" and main[0]["alert"] == "1 loyer en retard"
    assert "calls" in [app["key"] for app in main]
    assert "users" not in [app["key"] for app in tools]
    assert launcher.home_counts(session, user.id) == {"documents": 0, "contacts": 0}


def test_every_tile_leads_to_an_existing_page(session, client_for):
    user = create_user(session, "Alice")
    home = _property(session, user)
    session.commit()
    client = client_for(user)
    main, tools = launcher.home_apps(properties=1, upcoming=0, late_rents=0, counts={}, calls=False, admin=False)
    apps = launcher.property_apps(home, {"inventory": True, "inspections": True}, launcher.property_counts(session, home.id))
    for app in main + tools + apps:
        href = app["href"].split("#")[0]
        if href:
            assert client.get(href).status_code == 200, href
