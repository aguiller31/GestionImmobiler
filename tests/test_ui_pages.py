"""Every reworked page renders for a beginner (empty data) and with data."""

from pathlib import Path

from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient

from app.db import get_session
from app.models import Tenant
from app.routes import web
from app.routes.contacts import router as contacts_router
from app.routes.imports import router as imports_router
from app.routes.inspections import router as inspections_router
from app.routes.interactions import router as interactions_router
from app.routes.inventory import router as inventory_router
from app.routes.listings import router as listings_router
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user


@pytest.fixture
def client(session, monkeypatch):
    # The text index status reads the global engine; keep this test self-contained.
    monkeypatch.setattr(web, "text_index_status", lambda *_args: {"enabled": False})
    test_app = FastAPI()
    for router in (web.router, contacts_router, imports_router, inventory_router,
                   inspections_router, listings_router, interactions_router):
        test_app.include_router(router)
    test_app.mount("/static", StaticFiles(directory=str(web.APP_DIR / "static")), name="static")

    def override_session():
        yield session

    test_app.dependency_overrides[get_session] = override_session
    with TestClient(test_app) as test_client:
        yield test_client


def test_reworked_pages_render_with_guidance(session, client):
    user = create_user(session, "Alice")
    values = parse_property_form({"kind": "apartment", "name": "Appart", "address": "1 rue, Toulouse"}, user, session)
    home = create_property(session, user.id, values)
    session.add(Tenant(property_id=home.id, name="Martin", rent_cents=50000, charges_cents=0,
                       deposit_cents=0, lease_start=date(2026, 1, 1)))
    session.commit()
    home_id = home.id
    client.cookies.set("current_user_id", str(user.id))

    expectations = {
        "/": ["Premiers pas", "property-card-placeholder", f"/properties/{home_id}/documents"],
        "/properties/new": ["L’essentiel", "Détails (facultatif)", "Créer le bien"],
        f"/properties/{home_id}/edit": ["Enregistrer les modifications"],
        f"/properties/{home_id}/documents": ["Glissez vos fichiers ici", 'data-bulk-for="document_ids"',
                                             "Aucun document ici"],
        f"/properties/{home_id}/invoices": ["Factures &amp; travaux"],
        f"/properties/{home_id}/photos": ["Aucune photo pour ce bien"],
        f"/properties/{home_id}/inspections": ["Comment commencer ?", "Aucun PDF dans ce bien"],
        f"/properties/{home_id}/inventory": ["Votre inventaire est vide"],
        f"/properties/{home_id}/applications/compare": ["Aucune demande de prêt"],
        "/imports": ["Que voulez-vous importer ?", "Voir l’aperçu avant d’importer"],
        "/contacts": ["Aucun contact pour l’instant", "Nouveau contact"],
        "/users": ["menu « Utilisateur »"],
        "/settings/library": ["Bibliothèque de fichiers"],
    }
    for url, needles in expectations.items():
        response = client.get(url)
        assert response.status_code == 200, url
        for needle in needles:
            assert needle in response.text, (url, needle)
    # No more emoji icons in the main screens.
    for url in ("/", f"/properties/{home_id}", f"/properties/{home_id}/documents"):
        assert "⚠️" not in client.get(url).text and "🔒" not in client.get(url).text


def test_every_page_offers_the_theme_button_and_dark_tokens(client):
    page = client.get("/").text
    assert "data-theme-toggle" in page and 'localStorage.getItem("theme")' in page
    css = (Path(__file__).resolve().parents[1] / "app/static/css/design.css").read_text(encoding="utf-8")
    dark = css.split(':root[data-theme="dark"]')[1].split("}")[0]
    for token in ("--bg", "--surface", "--ink", "--primary", "--on-accent", "color-scheme: dark"):
        assert token in dark


def test_quick_search_finds_pages_properties_and_own_contacts(session, client):
    from app.services.contacts import create_contact

    alice = create_user(session, "Alice")
    bob = create_user(session, "Bob")
    values = parse_property_form({"kind": "apartment", "name": "Studio Écusson", "address": "3 rue Fictive, Lyon"},
                                 alice, session)
    home = create_property(session, alice.id, values)
    create_contact(session, "organization", "Plomberie Ecusson", alice.id, phone="0600000000")
    create_contact(session, "organization", "Ecusson privé de Bob", bob.id)
    session.commit()
    client.cookies.set("current_user_id", str(alice.id))

    # Accent- and case-insensitive; another user's contacts never show.
    html = client.get("/search/quick", params={"query": "ecusson"}).text
    assert f'href="/properties/{home.id}"' in html and "Studio Écusson" in html
    assert "Plomberie Ecusson" in html and "Bob" not in html
    assert "Chercher « ecusson » dans le texte des documents" in html
    assert "Finances" in client.get("/search/quick", params={"query": "bilan"}).text
    assert "Aucun résultat" in client.get("/search/quick", params={"query": "zzzz"}).text
    assert client.get("/search/quick", params={"query": ""}).text.strip() == ""
    # The palette is on every page, opened with Ctrl+K or « / ».
    page = client.get("/").text
    assert 'id="palette"' in page and 'hx-get="/search/quick"' in page and 'aria-keyshortcuts="Control+K"' in page


def test_classic_form_errors_show_a_readable_page_and_htmx_keeps_json(session, client_for):
    owner = create_user(session, "Alice")
    values = parse_property_form({"kind": "apartment", "name": "T2 Fictif", "address": "1 rue Fictive, Lyon"},
                                 owner, session)
    home = create_property(session, owner.id, values)
    session.commit()
    client = client_for(owner)
    page = {"Accept": "text/html", "Sec-Fetch-Mode": "navigate"}

    # The route's own message, in a page with a way back.
    refused = client.post(f"/properties/{home.id}/tenants", data={}, headers=page)
    assert refused.status_code == 400 and refused.headers["content-type"].startswith("text/html")
    assert "Le nom du locataire est obligatoire" in refused.text and "history.back()" in refused.text
    # A missing required field (FastAPI validation) gets a French sentence, not the raw list.
    missing = client.post("/settings/calls/preview", data={}, headers=page)
    assert missing.status_code == 422 and "Le formulaire est incomplet" in missing.text
    assert '"loc"' not in missing.text
    unknown = client.get("/properties/999999", headers=page)
    assert unknown.status_code == 404 and "Page introuvable" in unknown.text

    # HTMX and the API keep JSON, which the interface shows in a toast.
    toast = client.post("/settings/calls/preview", data={}, headers={"HX-Request": "true"})
    assert toast.status_code == 422 and toast.json() == {"detail": "Le formulaire est incomplet ou une valeur n’est pas valide."}
    assert client.get("/api/v1/nope", headers=page).headers["content-type"].startswith("application/json")


def test_python_error_messages_never_reach_the_user(session, client_for):
    from app.errors import INVALID_VALUE, message_for

    # A ValueError raised by Python itself and passed on with str(exc) becomes plain French.
    assert message_for(400, "invalid literal for int() with base 10: ''") == INVALID_VALUE
    assert message_for(400, "day is out of range for month") == INVALID_VALUE
    assert message_for(400, "Le loyer est obligatoire.") == "Le loyer est obligatoire."
    assert message_for(404, "Not Found").startswith("Cette page n’existe pas")

    owner = create_user(session, "Alice")
    values = parse_property_form({"kind": "apartment", "name": "T2 Fictif", "address": "1 rue Fictive, Lyon"},
                                 owner, session)
    home = create_property(session, owner.id, values)
    session.commit()
    client = client_for(owner)
    htmx = {"HX-Request": "true"}
    legacy = client.post(f"/properties/{home.id}/inspections/legacy",
                         data={"kind": "entry", "inspection_date": "2026-01-05", "document_id": ""}, headers=htmx)
    assert legacy.status_code == 400 and legacy.json()["detail"] == "Choisissez le document PDF de l’état des lieux."
    # Any other technical message left in a route is replaced in the JSON answer too.
    folder = client.post(f"/properties/{home.id}/folders/create", data={"name": "Divers", "parent_id": "abc"},
                         headers=htmx)
    assert folder.status_code == 400 and "invalid literal" not in folder.text



def test_built_in_help_panel_follows_the_page_and_marks_elements(session, client):
    user = create_user(session, "Alice")
    values = parse_property_form({"kind": "apartment", "name": "Appart", "address": "1 rue, Toulouse"}, user, session)
    home = create_property(session, user.id, values)
    client.cookies.set("current_user_id", str(user.id))

    page = client.get(f"/properties/{home.id}").text
    assert "data-help-toggle" in page and 'id="help-panel"' in page and 'id="help-tip"' in page
    assert page.count("data-help=") >= 3 and "/static/js/help.js" in page

    documents = client.get("/help", params={"path": f"/properties/{home.id}/documents"}).text
    assert "Documents du bien" in documents and "Aide des autres pages" in documents
    general = client.get("/help", params={"path": "/nowhere/at/all"}).text
    assert 'id="help-title"' in general and "Raccourcis" in general
    agenda = client.get("/help", params={"topic": "agenda"}).text
    assert ">Agenda<" in agenda
