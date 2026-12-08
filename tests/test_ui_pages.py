from pathlib import Path
"""Every reworked page renders for a beginner (empty data) and with data."""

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
