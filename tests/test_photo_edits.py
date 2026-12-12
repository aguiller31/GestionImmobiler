import json

import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from sqlmodel import select

from app.db import get_session
from app.models import InventoryItemPhoto
from app.routes.inventory import APP_DIR, router as inventory_router
from app.services import photo_edits
from app.services.inventory import attach_photo, create_item, create_room
from app.services.users import create_user
from tests.test_inventory import create_photo, create_test_property


def test_photo_edits_are_checked_and_kept_small():
    stroke = {"color": "#D62828", "width": 0.008, "points": [[0.1, 0.2], [0.30001, 0.4]]}
    stored = photo_edits.normalize(json.dumps({"ratio": 1.3333333, "crop": [0.1, 0.1, 0.5, 0.5], "strokes": [stroke]}))
    assert json.loads(stored) == {"ratio": 1.3333, "crop": [0.1, 0.1, 0.5, 0.5],
                                  "strokes": [{"color": "#d62828", "width": 0.008, "points": [[0.1, 0.2], [0.3, 0.4]]}]}
    assert " " not in stored  # compact JSON
    # The whole photo without drawing: nothing to store.
    assert photo_edits.normalize({"ratio": 1.5, "crop": [0, 0, 1, 1], "strokes": []}) is None
    assert photo_edits.normalize("") is None
    # A crop larger than the photo is clipped to it.
    assert json.loads(photo_edits.normalize({"ratio": 1, "crop": [0.5, 0.5, 0.9, 0.9]}))["crop"] == [0.5, 0.5, 0.5, 0.5]
    for bad in ("{", {"ratio": 0}, {"ratio": 1, "crop": [0.5, 0.5, 0.01, 0.5]},
                {"ratio": 1, "crop": [2, 0, 1, 1]},
                {"ratio": 1, "strokes": [{"color": "red", "width": 0.01, "points": [[0, 0]]}]},
                {"ratio": 1, "strokes": [{"color": "#d62828", "width": 1, "points": [[0, 0]]}]},
                {"ratio": 1, "strokes": [{"color": "#d62828", "width": 0.01, "points": []}]},
                {"ratio": 1, "strokes": "x"}, "x" * (photo_edits.MAX_TEXT + 1)):
        with pytest.raises(ValueError):
            photo_edits.normalize(bad if isinstance(bad, str) else json.dumps(bad))


def test_photo_edit_view_draws_the_crop_and_strokes_in_photo_space():
    stored = photo_edits.normalize({"ratio": 2, "crop": [0.25, 0.5, 0.5, 0.5],
                                    "strokes": [{"color": "#1d6fd8", "width": 0.01, "points": [[0.5, 0.5], [1, 1]]},
                                                {"color": "#ffffff", "width": 0.01, "points": [[0.1, 0.1]]}]})
    view = photo_edits.view(stored)
    assert view["viewbox"] == "0.5000 0.5000 1.0000 0.5000" and view["aspect"] == "1.0000 / 0.5000"
    assert view["strokes"][0]["points"] == "1.0000,0.5000 2.0000,1.0000"
    assert view["strokes"][1]["points"].count(",") == 2  # a dot is drawn as a tiny line
    assert view["cropped"] and view["drawn"]
    assert photo_edits.view(None) is None and photo_edits.view("not json") is None


def test_inventory_photo_is_cropped_and_annotated_without_a_new_image(session):
    user = create_user(session, "Alice")
    property_ = create_test_property(session, user, "Appartement")
    room = create_room(session, property_.id, "Cuisine")
    item = create_item(session, property_.id, room.id, "Plaque de cuisson")
    other_item = create_item(session, property_.id, room.id, "Hotte")
    photo = create_photo(session, property_.id, user.id, "a")
    attach_photo(session, property_.id, other_item.id, photo.id)
    edits = json.dumps({"ratio": 1.5, "crop": [0.2, 0.2, 0.5, 0.4],
                        "strokes": [{"color": "#d62828", "width": 0.008, "points": [[0.3, 0.3], [0.4, 0.35]]}]})

    app = FastAPI()
    app.include_router(inventory_router)
    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
    app.dependency_overrides[get_session] = lambda: session
    base = f"/properties/{property_.id}/inventory/items/{item.id}/photos/{photo.id}"
    with TestClient(app) as client:
        client.cookies.set("current_user_id", str(user.id))
        editor = client.get(f"{base}/editor").text
        assert "data-photo-editor" in editor and "Recadrer" in editor and "Dessiner" in editor
        assert f"/photos/{photo.id}/display" in editor and "sera liée" in editor
        picker = client.get(f"/properties/{property_.id}/inventory/items/{item.id}/photo-picker").text
        assert f"{base}/editor" in picker
        # Saving the edits links the photo (cropped before being assigned) and keeps the numbers.
        response = client.post(f"{base}/edits", data={"edits": edits}, headers={"HX-Request": "true"})
        assert response.status_code == 200
        assert 'class="photo-edited"' in response.text and 'viewBox="0.3000 0.2000 0.7500 0.4000"' in response.text
        assert 'stroke="#d62828"' in response.text
        page = client.get(f"/properties/{property_.id}/inventory?include_photos=1").text
        assert page.count('class="photo-edited"') >= 3  # chip, thumbnail, printed report
        assert client.post(f"{base}/edits", data={"edits": "{oops"}).status_code == 400
        assert client.get(f"/properties/{property_.id}/inventory/items/{item.id}/photos/9999/editor").status_code == 404
        # Back to the plain photo: the link stays, the edits go.
        client.post(f"{base}/edits", data={"edits": ""})
    links = {link.item_id: link for link in session.exec(select(InventoryItemPhoto)).all()}
    assert links[item.id].edits is None
    assert links[other_item.id].edits is None  # the other item's photo is untouched


def test_printed_report_shows_a_shared_photo_once_with_all_its_items(session):
    user = create_user(session, "Alice")
    property_ = create_test_property(session, user, "Appartement")
    kitchen = create_room(session, property_.id, "Cuisine")
    living = create_room(session, property_.id, "Séjour")
    plates = create_item(session, property_.id, kitchen.id, "Assiettes")
    glasses = create_item(session, property_.id, kitchen.id, "Verres")
    cups = create_item(session, property_.id, kitchen.id, "Tasses")
    table = create_item(session, property_.id, living.id, "Table basse")
    shelf = create_photo(session, property_.id, user.id, "a")
    for item in (plates, glasses, table):
        attach_photo(session, property_.id, item.id, shelf.id)
    # Cropped for the cups: another picture, printed on its own.
    attach_photo(session, property_.id, cups.id, shelf.id)
    from app.services.inventory import set_photo_edits  # noqa: PLC0415
    set_photo_edits(session, property_.id, cups.id, shelf.id, {"ratio": 1.5, "crop": [0, 0, 0.5, 0.5]})

    app = FastAPI()
    app.include_router(inventory_router)
    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
    app.dependency_overrides[get_session] = lambda: session
    with TestClient(app) as client:
        client.cookies.set("current_user_id", str(user.id))
        page = client.get(f"/properties/{property_.id}/inventory?include_photos=true").text
    printed = page.split('class="print-only inventory-print print-document"', 1)[1]
    assert printed.count('class="print-photo"') == 2
    assert "<figcaption>Cuisine — Assiettes, Verres, Séjour — Table basse</figcaption>" in printed
    assert "<figcaption>Cuisine — Tasses</figcaption>" in printed
