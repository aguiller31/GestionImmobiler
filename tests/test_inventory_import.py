"""Importing an inventory: JSON import section and the inventory page (JSON/CSV)."""

import html
import json
import re
from datetime import date
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, select
from starlette.staticfiles import StaticFiles

from app.db import get_session
from app.inventory_enums import InventoryCategory, InventoryCondition
from app.models import (
    Document,
    DocumentCategory,
    ImportBatch,
    InventoryItem,
    InventoryItemPhoto,
    InventoryRoom,
    MemberRole,
    Photo,
    Property,
    PropertyKind,
    PropertyMember,
    User,
)
from app.routes import imports as imports_routes
from app.routes import inventory as inventory_routes
from app.services import inventory as inventory_svc
from app.services import inventory_import

ROOMS = [
    {"room": "Cuisine", "items": [
        {"label": "Réfrigérateur", "category": "Électroménager", "condition": "usé", "quantity": 1,
         "brand_model": "Bosch", "purchase_date": "12/05/2023", "purchase_price_eur": "549,90",
         "purchase_document": "Facture frigo.pdf"},
        {"label": "Assiettes", "category": "kitchenware", "quantity": 6},
    ]},
    {"room": "Chambre", "items": [{"label": "Lit double", "category": "furniture", "condition": "new"}]},
]


@pytest.fixture
def setup(session):
    user = User(name="Owner")
    session.add(user)
    session.commit()
    home = Property(name="Appart", kind=PropertyKind.APARTMENT, address="Toulouse")
    session.add(home)
    session.commit()
    session.add(PropertyMember(user_id=user.id, property_id=home.id, role=MemberRole.OWNER))
    session.add(Document(property_id=home.id, display_name="Facture frigo.pdf", original_name="Facture frigo.pdf",
                         mime="application/pdf", size_bytes=1, sha256="a" * 64,
                         category=DocumentCategory.INVOICES_WORKS, uploaded_by=user.id))
    session.commit()
    # Existing inventory: the kitchen fridge (old values) and a living room with a photo link.
    kitchen = inventory_svc.create_room(session, home.id, "cuisine")
    fridge = inventory_svc.create_item(session, home.id, kitchen.id, "réfrigérateur", condition="good")
    living = inventory_svc.create_room(session, home.id, "Séjour")
    sofa = inventory_svc.create_item(session, home.id, living.id, "Canapé", category="furniture")
    photo = Photo(property_id=home.id, room="living", mime="image/jpeg", width=1, height=1, uploaded_by=user.id,
                  sha256="b" * 64)
    session.add(photo)
    session.commit()
    inventory_svc.attach_photo(session, home.id, sofa.id, photo.id)
    return user, home, fridge, sofa, photo


def _client(database_engine, user, router):
    app = FastAPI()
    app.include_router(router)
    app.mount("/static", StaticFiles(directory=str(Path(__file__).parent.parent / "app" / "static")), name="static")

    def override_session():
        with Session(database_engine) as request_session:
            yield request_session

    app.dependency_overrides[get_session] = override_session
    client = TestClient(app, follow_redirects=False)
    client.cookies.set("current_user_id", str(user.id))
    return client


def _content(page: str) -> str:
    """The rooms carried by the preview page to the apply step."""
    marker = '<form method="post" action="'
    apply_form = page[page.index("/inventory/import/apply"):]
    return html.unescape(apply_form.split('<textarea name="content" hidden>', 1)[1].split("</textarea>", 1)[0])


def _inventory(session, property_id):
    session.expire_all()
    rooms = {room.id: room.name for room in session.exec(
        select(InventoryRoom).where(InventoryRoom.property_id == property_id))}
    return sorted((rooms[item.room_id], item.label, item.quantity, item.condition.value) for item in session.exec(
        select(InventoryItem).where(InventoryItem.property_id == property_id)))


def test_rooms_accept_french_labels_dates_and_prices():
    rooms, errors = inventory_import.validate_rooms(ROOMS)
    assert errors == []
    fridge = rooms[0]["items"][0]
    assert fridge["category"] == InventoryCategory.APPLIANCE
    assert fridge["condition"] == InventoryCondition.WORN
    assert fridge["purchase_date"] == date(2023, 5, 12)
    assert str(fridge["purchase_price_eur"]) == "549.9"
    _rooms, errors = inventory_import.validate_rooms([{"room": "Cuisine", "items": [{"label": "x", "condition": "?"}]}])
    assert errors == ["inventory[0].items.0.condition : état inconnu « ? »"]


def test_complete_updates_same_name_adds_the_rest_and_keeps_other_rooms(session, setup):
    user, home, fridge, sofa, photo = setup
    rooms, _errors = inventory_import.validate_rooms(ROOMS)
    plan = inventory_import.plan(session, home.id, rooms, "complete", "overwrite")
    assert (plan.added_items, plan.updated_items, plan.new_rooms, plan.removed_items) == (2, 1, 1, 0)
    inventory_import.apply(session, home.id, rooms, "complete", "overwrite")
    session.commit()
    assert _inventory(session, home.id) == [
        ("Chambre", "Lit double", 1, "new"),
        ("Séjour", "Canapé", 1, "good"),
        ("cuisine", "Assiettes", 6, "good"),
        ("cuisine", "réfrigérateur", 1, "worn"),
    ]
    session.refresh(fridge)
    assert fridge.purchase_price_cents == 54990 and fridge.brand_model == "Bosch"
    assert fridge.purchase_document_id is not None
    assert session.exec(select(InventoryItemPhoto)).one().photo_id == photo.id


def test_fill_empty_only_keeps_values_already_set(session, setup):
    user, home, fridge, sofa, photo = setup
    rooms, _errors = inventory_import.validate_rooms(ROOMS)
    plan = inventory_import.plan(session, home.id, rooms, "complete", "fill_empty_only")
    changes = plan.rooms[0]["update"][0]["changes"]
    # "good" is the default of a new item: treated as not set yet, like empty fields.
    assert set(changes) == {"category", "condition", "brand_model", "purchase_date", "purchase_price_cents",
                            "purchase_document_id"}
    assert "quantity" not in changes  # same value


def test_json_import_replace_then_undo_restores_items_and_photo_links(session, database_engine, setup):
    user, home, fridge, sofa, photo = setup
    before = _inventory(session, home.id)
    client = _client(database_engine, user, imports_routes.router)
    raw = json.dumps({"schema": "gestion-locative/1", "inventory": ROOMS})
    preview = client.post("/imports/preview", data={
        "raw_json": raw, "scope": "inventory", "property_id": str(home.id), "inventory_mode": "replace"})
    assert preview.status_code == 200
    assert "Remplacer l’inventaire actuel" in preview.text
    assert "2 pièce(s) et 2 objet(s) supprimé(s), 1 lien(s) photo" in preview.text
    assert 'value="inventory:0"' in preview.text and 'value="inventory:1"' in preview.text

    response = client.post("/imports/apply", data={
        "raw_json": raw, "scope": "inventory", "property_id": str(home.id), "inventory_mode": "replace",
        "policy": "fill_empty_only", "selected": ["inventory:0", "inventory:1"]})
    assert response.status_code == 303
    assert _inventory(session, home.id) == [
        ("Chambre", "Lit double", 1, "new"),
        ("Cuisine", "Assiettes", 6, "good"),
        ("Cuisine", "Réfrigérateur", 1, "worn"),
    ]
    assert session.exec(select(InventoryItemPhoto)).all() == []

    batch = session.exec(select(ImportBatch)).one()
    undone = client.post(f"/imports/{batch.id}/undo", data={})
    assert undone.status_code == 303, undone.text
    assert _inventory(session, home.id) == before
    link = session.exec(select(InventoryItemPhoto)).one()
    assert (link.item_id, link.photo_id) == (sofa.id, photo.id)


def test_json_export_contains_the_inventory_and_reimports_unchanged(session, database_engine, setup):
    user, home, fridge, sofa, photo = setup
    client = _client(database_engine, user, imports_routes.router)
    exported = client.get(f"/properties/{home.id}/export.json").json()
    assert [room["room"] for room in exported["inventory"]] == ["cuisine", "Séjour"]
    preview = client.post("/imports/preview", data={
        "raw_json": json.dumps(exported), "scope": "inventory", "property_id": str(home.id)})
    assert preview.text.count("unchanged") >= 2
    prompt = client.get("/import/ai-prompt?scope=inventory").text
    assert "inventory.items[].condition" in prompt


def test_inventory_page_imports_the_exported_csv_into_another_property(session, database_engine, setup):
    user, home, fridge, sofa, photo = setup
    other = Property(name="Studio", kind=PropertyKind.APARTMENT, address="Albi")
    session.add(other)
    session.commit()
    session.add(PropertyMember(user_id=user.id, property_id=other.id, role=MemberRole.OWNER))
    session.commit()
    fridge.purchase_price_cents = 12345
    session.add(fridge)
    session.commit()
    csv_bytes = inventory_svc.export_inventory_csv(session, home.id)
    client = _client(database_engine, user, inventory_routes.router)

    preview = client.post(f"/properties/{other.id}/inventory/import/preview",
                          data={"mode": "complete"},
                          files={"file": ("inventaire.csv", csv_bytes, "text/csv")})
    assert preview.status_code == 200
    assert "2 objet(s) à ajouter" in preview.text
    applied = client.post(f"/properties/{other.id}/inventory/import/apply",
                          data={"mode": "complete", "content": _content(preview.text)})
    assert applied.status_code == 303
    assert _inventory(session, other.id) == [("Séjour", "Canapé", 1, "good"), ("cuisine", "réfrigérateur", 1, "good")]
    copied = session.exec(select(InventoryItem).where(InventoryItem.property_id == other.id,
                                                      InventoryItem.label == "réfrigérateur")).one()
    assert copied.purchase_price_cents == 12345
    batch = session.exec(select(ImportBatch)).one()
    assert batch.scope == "inventory" and batch.property_id == other.id
    # Undo from the imports page removes what was added.
    undo = _client(database_engine, user, imports_routes.router).post(f"/imports/{batch.id}/undo", data={})
    assert undo.status_code == 303
    assert _inventory(session, other.id) == []


def test_inventory_page_import_rejects_bad_files(session, database_engine, setup):
    user, home, fridge, sofa, photo = setup
    client = _client(database_engine, user, inventory_routes.router)
    bad_csv = "Pièce;Objet;État\nCuisine;Four;cassé\nCuisine;Grille-pain;bizarre\n".encode("utf-8")
    response = client.post(f"/properties/{home.id}/inventory/import/preview", data={"mode": "replace"},
                           files={"file": ("x.csv", bad_csv, "text/csv")})
    assert response.status_code == 200
    assert "état inconnu « bizarre »" in response.text
    assert "/inventory/import/apply" not in response.text  # nothing can be applied while errors remain
    wrong = client.post(f"/properties/{home.id}/inventory/import/preview", data={"mode": "complete"},
                        files={"file": ("x.txt", b"hello", "text/plain")})
    assert "JSON ou CSV" in wrong.text
    no_header = client.post(f"/properties/{home.id}/inventory/import/preview", data={"mode": "complete"},
                            files={"file": ("x.csv", b"a;b\n1;2\n", "text/csv")})
    assert "« Pièce » et « Objet »" in no_header.text


def test_inventory_actions_answer_htmx_with_the_block_filters_and_a_message(session, database_engine, setup):
    user, home, fridge, sofa, photo = setup
    client = _client(database_engine, user, inventory_routes.router)
    hx = {"HX-Request": "true", "HX-Current-URL": f"http://x/properties/{home.id}/inventory?query=canap&category="}
    response = client.post(f"/properties/{home.id}/inventory/items/{sofa.id}/duplicate", headers=hx)
    assert response.status_code == 200
    assert response.text.lstrip().startswith('<div id="inventory-content"')
    assert json.loads(response.headers["HX-Trigger"]) == {"app-toast": "Objet dupliqué."}
    # The search on screen is kept: the fridge stays hidden, both sofas are shown.
    labels = re.findall(r'<span class="inventory-label">([^<]*)', html.unescape(response.text))
    assert labels == ["Canapé", "Canapé (copie)"]
    quantity = client.post(f"/properties/{home.id}/inventory/items/{fridge.id}/quantity", data={"delta": "1"},
                           headers={"HX-Request": "true"})
    assert quantity.status_code == 200 and "HX-Trigger" not in quantity.headers
    # Without JavaScript: a redirect back to the same filtered page.
    plain = client.post(f"/properties/{home.id}/inventory/items/{sofa.id}/reorder/up",
                        headers={"referer": f"http://x/properties/{home.id}/inventory?condition=good&query=a"})
    assert plain.status_code == 303
    assert plain.headers["location"] == f"/properties/{home.id}/inventory?condition=good&query=a"
    other = client.post(f"/properties/{home.id}/inventory/items/{sofa.id}/reorder/up",
                        headers={"referer": "http://x/properties/999/inventory?query=a"})
    assert other.headers["location"] == f"/properties/{home.id}/inventory"


def test_photo_actions_redraw_only_the_item_row(session, database_engine, setup, tmp_path, monkeypatch):
    import dataclasses
    import io

    from PIL import Image

    user, home, fridge, sofa, photo = setup
    monkeypatch.setattr(inventory_routes, "settings", dataclasses.replace(
        inventory_routes.settings, data_dir=tmp_path, library_dir=tmp_path / "library"))
    home.library_dir = "Appart"
    session.add(home)
    session.commit()
    client = _client(database_engine, user, inventory_routes.router)
    hx = {"HX-Request": "true", "HX-Current-URL": f"http://x/properties/{home.id}/inventory"}
    base = f"/properties/{home.id}/inventory/items"

    def row_only(response, item):
        assert response.status_code == 200, response.text
        assert response.text.lstrip().startswith(f'<tr id="inventory-row-{item.id}"')
        assert 'id="inventory-content"' not in response.text and response.text.count("<tr") == 1
        assert response.headers["HX-Retarget"] == f"#inventory-row-{item.id}"
        assert response.headers["HX-Reswap"] == "outerHTML"
        return json.loads(response.headers["HX-Trigger"])["app-toast"]

    assert row_only(client.post(f"{base}/{fridge.id}/photos/link", data={"photo_id": photo.id}, headers=hx),
                    fridge) == "Photo liée à l’objet."
    response = client.post(f"{base}/{fridge.id}/photos/{photo.id}/delete", headers=hx)
    assert row_only(response, fridge) == "Photo déliée." and f"/photos/{photo.id}/" not in response.text
    assert row_only(client.post(f"{base}/{fridge.id}/photos/set", data={"photo_ids": [photo.id]}, headers=hx),
                    fridge) == "1 photo liée."
    edits = json.dumps({"ratio": 1, "crop": [0.1, 0.1, 0.5, 0.5]})
    assert row_only(client.post(f"{base}/{sofa.id}/photos/{photo.id}/edits", data={"edits": edits}, headers=hx),
                    sofa) == "Photo recadrée ou annotée."
    # A photo taken with the camera button: processed off the event loop, then the row alone.
    jpeg = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(jpeg, "JPEG")
    upload = client.post(f"{base}/{sofa.id}/photos", headers=hx,
                         files={"files": ("canape.jpg", jpeg.getvalue(), "image/jpeg")})
    assert row_only(upload, sofa) == "Photo(s) ajoutée(s)."
    assert len(inventory_svc.get_inventory(session, home.id)["photos_by_item"][sofa.id]) == 2
    assert "data-instant-photos" in upload.text and "onchange=" not in upload.text
    # The row is hidden by the search on screen: the whole block, as for the other actions.
    hidden = client.post(f"{base}/{fridge.id}/photos/{photo.id}/delete",
                         headers={**hx, "HX-Current-URL": f"http://x/properties/{home.id}/inventory?query=canap"})
    assert hidden.text.lstrip().startswith('<div id="inventory-content"') and "HX-Retarget" not in hidden.headers
    # Without JavaScript: back to the page.
    assert client.post(f"{base}/{sofa.id}/photos/{photo.id}/delete").status_code == 303


def test_every_inventory_action_stays_on_the_page(session, database_engine, setup):
    user, home, fridge, sofa, photo = setup
    page = _client(database_engine, user, inventory_routes.router).get(f"/properties/{home.id}/inventory").text
    block = page[page.index('<div id="inventory-content"'):page.index("</main>")]
    assert "data-keep-place" in block
    forms = re.findall(r"<form[^>]*>", block)
    posts = [form for form in forms if 'method="post"' in form]
    assert posts and all("hx-post=" in form and "action=" in form for form in posts)
    assert "onsubmit=" not in block and block.count("hx-confirm=") == 2  # one per room
    assert f'id="inventory-row-{sofa.id}"' in block


def test_long_inventory_rows_are_light_and_the_item_is_edited_in_a_panel(session, database_engine, setup):
    user, home, fridge, sofa, photo = setup
    for number in range(60):
        inventory_svc.create_item(session, home.id, fridge.room_id, f"Objet {number}")
    client = _client(database_engine, user, inventory_routes.router)
    page = client.get(f"/properties/{home.id}/inventory").text
    rows = re.findall(r'<tr id="inventory-row-\d+".*?</tr>', page, re.S)
    assert len(rows) == 62
    # A row holds no field to edit: one form (the camera), buttons that open the dialog.
    biggest = max(rows, key=len)
    assert len(biggest) < 1800, len(biggest)
    assert all(row.count("<form") == 1 and "<select" not in row and "<textarea" not in row for row in rows)
    assert f'data-item-url="/properties/{home.id}/inventory/items/{sofa.id}"' in page and 'data-dialog="panel"' in page
    # The panel holds everything else: fields, photos, move, duplicate, delete.
    panel = client.get(f"/properties/{home.id}/inventory/items/{sofa.id}/panel").text
    for needle in ('name="label" value="Canapé"', 'name="condition" value="good"', "Facture frigo.pdf",
                   f"/photos/{photo.id}/delete", "/move", "/duplicate", "hx-confirm=", "Prendre une photo",
                   "Choisir dans la galerie", "data-close-dialog"):
        assert needle in panel, needle
    assert client.get(f"/properties/{home.id}/inventory/items/99999/panel").status_code == 404
    # « Enregistrer » redraws the row alone, with the totals out of band.
    hx = {"HX-Request": "true", "HX-Current-URL": f"http://x/properties/{home.id}/inventory"}
    response = client.post(f"/properties/{home.id}/inventory/items/{sofa.id}/edit", headers=hx, data={
        "label": "Canapé d’angle", "quantity": "2", "category": "furniture", "condition": "worn", "is_active": "on"})
    assert response.status_code == 200 and response.headers["HX-Retarget"] == f"#inventory-row-{sofa.id}"
    assert response.text.lstrip().startswith(f'<tr id="inventory-row-{sofa.id}"') and "Canapé d’angle" in response.text
    assert 'id="inventory-summary"' in response.text and 'hx-swap-oob="outerHTML"' in response.text
    assert "63 unités" in response.text
