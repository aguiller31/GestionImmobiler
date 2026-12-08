import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from app.db import get_session
from app.inventory_enums import InventoryCategory, InventoryCondition
from app.models import (
    Document,
    DocumentCategory,
    InventoryItem,
    InventoryItemPhoto,
    InventoryRoom,
    Photo,
)
from app.routes.inventory import APP_DIR, router as inventory_router
from app.services.inventory import (
    apply_room_template,
    attach_photo,
    create_item,
    create_room,
    delete_room,
    delete_item,
    duplicate_item,
    export_inventory_csv,
    get_inventory,
    inventory_totals,
    link_purchase_document,
    load_templates,
    move_item,
    photo_choices,
    photo_in_room,
    photo_score,
    set_item_photos,
)
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user


def create_test_property(session, user, name):
    values = parse_property_form(
        {
            "kind": "apartment",
            "name": name,
            "address": f"{name}, Paris",
            "is_furnished": "on",
        },
        user,
        session,
    )
    return create_property(session, user.id, values)


def create_photo(session, property_id, user_id, photo_id_hash):
    photo = Photo(
        property_id=property_id,
        room="Séjour",
        caption="Canapé",
        sha256=photo_id_hash * 64,
        mime="image/jpeg",
        width=10,
        height=10,
        uploaded_by=user_id,
    )
    session.add(photo)
    session.commit()
    session.refresh(photo)
    return photo


def create_document(session, property_id, user_id, name):
    document = Document(
        property_id=property_id,
        display_name=name,
        original_name=f"{name}.pdf",
        sha256="d" * 64,
        mime="application/pdf",
        size_bytes=1,
        category=DocumentCategory.INVOICES_WORKS,
        uploaded_by=user_id,
    )
    session.add(document)
    session.commit()
    session.refresh(document)
    return document


def test_template_application_is_idempotent_per_normalized_room(session):
    user = create_user(session, "Alice")
    property_ = create_test_property(session, user, "Appartement meublé")

    first = apply_room_template(session, property_.id, "Entrée")
    item_count = len(
        session.exec(
            select(InventoryItem).where(InventoryItem.room_id == first.id)
        ).all()
    )
    second = apply_room_template(session, property_.id, "ENTREE")

    assert first.id == second.id
    assert len(load_templates()) == 9
    assert len(
        session.exec(
            select(InventoryRoom).where(
                InventoryRoom.property_id == property_.id
            )
        ).all()
    ) == 1
    assert len(
        session.exec(
            select(InventoryItem).where(InventoryItem.room_id == first.id)
        ).all()
    ) == item_count
    assert all(
        item.quantity == 1 and item.condition == InventoryCondition.GOOD
        for item in session.exec(
            select(InventoryItem).where(InventoryItem.room_id == first.id)
        ).all()
    )


def test_room_normalization_handles_accents_and_apostrophes(session):
    user = create_user(session, "Alice")
    property_ = create_test_property(session, user, "Appartement")
    create_room(session, property_.id, "Salle d’Essai")
    with pytest.raises(ValueError, match="existe déjà"):
        create_room(session, property_.id, "salle d'essai")
    assert len(
        session.exec(
            select(InventoryRoom).where(
                InventoryRoom.property_id == property_.id
            )
        ).all()
    ) == 1


def test_quantity_is_nonnegative_in_service_and_database(session):
    user = create_user(session, "Alice")
    property_ = create_test_property(session, user, "Appartement")
    room = create_room(session, property_.id, "Séjour")
    with pytest.raises(ValueError, match="négative"):
        create_item(session, property_.id, room.id, "Canapé", quantity=-1)

    session.add(
        InventoryItem(
            property_id=property_.id,
            room_id=room.id,
            label="Chaise",
            label_norm="chaise",
            category=InventoryCategory.FURNITURE,
            quantity=-1,
            condition=InventoryCondition.GOOD,
        )
    )
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_move_and_duplicate_item(session):
    user = create_user(session, "Alice")
    property_ = create_test_property(session, user, "Appartement")
    living_room = create_room(session, property_.id, "Séjour")
    bedroom = create_room(session, property_.id, "Chambre")
    item = create_item(
        session,
        property_.id,
        living_room.id,
        "Matelas",
        category=InventoryCategory.FURNITURE,
        quantity=2,
    )

    moved = move_item(session, property_.id, item.id, bedroom.id)
    duplicate = duplicate_item(session, property_.id, item.id)

    assert moved.room_id == bedroom.id
    assert duplicate.room_id == bedroom.id
    assert duplicate.id != item.id
    assert duplicate.label == "Matelas (copie)"
    assert duplicate.quantity == 2
    assert duplicate.condition == InventoryCondition.GOOD


def test_nonempty_room_cannot_be_deleted_until_items_are_removed_or_moved(session):
    user = create_user(session, "Alice")
    property_ = create_test_property(session, user, "Appartement")
    room = create_room(session, property_.id, "Séjour")
    create_item(session, property_.id, room.id, "Canapé")

    with pytest.raises(ValueError, match="Déplacez ou supprimez"):
        delete_room(session, property_.id, room.id)
    assert session.get(InventoryRoom, room.id) is not None


def test_photo_link_cascade_never_deletes_photo_when_item_is_deleted(session):
    user = create_user(session, "Alice")
    property_ = create_test_property(session, user, "Appartement")
    room = create_room(session, property_.id, "Séjour")
    item = create_item(session, property_.id, room.id, "Canapé")
    photo = create_photo(session, property_.id, user.id, "a")
    document = create_document(session, property_.id, user.id, "Ticket canapé")
    link_purchase_document(session, property_.id, item.id, document.id)
    link = attach_photo(session, property_.id, item.id, photo.id)
    link_id = link.id

    delete_item(session, property_.id, item.id)

    assert session.get(Photo, photo.id) is not None
    assert session.get(Document, document.id) is not None
    assert session.get(InventoryItemPhoto, link_id) is None


def test_deleting_photo_removes_only_its_inventory_links(session):
    user = create_user(session, "Alice")
    property_ = create_test_property(session, user, "Appartement")
    room = create_room(session, property_.id, "Séjour")
    item = create_item(session, property_.id, room.id, "Canapé")
    photo = create_photo(session, property_.id, user.id, "b")
    link = attach_photo(session, property_.id, item.id, photo.id)
    link_id = link.id

    session.delete(photo)
    session.commit()

    assert session.get(InventoryItemPhoto, link_id) is None
    assert session.get(InventoryItem, item.id) is not None


def test_purchase_document_is_restricted_to_same_property(session):
    user = create_user(session, "Alice")
    property_ = create_test_property(session, user, "Appartement 1")
    other_property = create_test_property(session, user, "Appartement 2")
    room = create_room(session, property_.id, "Chambre")
    item = create_item(session, property_.id, room.id, "Matelas")
    document = create_document(session, property_.id, user.id, "Ticket Conforama Matelas")
    other_document = create_document(
        session, other_property.id, user.id, "Facture étrangère"
    )

    link_purchase_document(session, property_.id, item.id, document.id)
    with pytest.raises(LookupError, match="même bien"):
        link_purchase_document(session, property_.id, item.id, other_document.id)
    session.refresh(item)
    assert item.purchase_document_id == document.id


def test_inventory_totals_use_integer_cents_and_csv_is_french_csv(session):
    user = create_user(session, "Alice")
    property_ = create_test_property(session, user, "Appartement")
    room = create_room(session, property_.id, "Cuisine")
    item = create_item(
        session,
        property_.id,
        room.id,
        "Meuble cuisine",
        category=InventoryCategory.FURNITURE,
        quantity=2,
    )
    item.purchase_price_cents = 12_345
    item.notes = "Facture IDMarket"
    session.add(item)
    session.commit()

    inventory = get_inventory(session, property_.id)
    csv_bytes = export_inventory_csv(session, property_.id)
    csv_content = csv_bytes.decode("utf-8-sig")

    assert inventory["totals"] == {
        "item_count": 1,
        "total_quantity": 2,
        "total_purchase_value_cents": 24_690,
    }
    assert inventory_totals(inventory["items"])["total_purchase_value_cents"] == 24_690
    assert csv_bytes.startswith(b"\xef\xbb\xbf")
    assert "Pièce;Objet;Catégorie;Quantité;État" in csv_content
    assert "Cuisine;Meuble cuisine;furniture;2;good" in csv_content
    assert "24690" not in csv_content
    assert "Facture IDMarket" in csv_content


def test_inventory_page_uses_constant_queries_with_200_items(
    session, database_engine
):
    user = create_user(session, "Alice")
    property_ = create_test_property(session, user, "Appartement")
    room = create_room(session, property_.id, "Séjour")
    session.add_all(
        [
            InventoryItem(
                property_id=property_.id,
                room_id=room.id,
                label=f"Objet {index}",
                label_norm=f"objet {index}",
                category=InventoryCategory.OTHER,
                quantity=1,
                condition=InventoryCondition.GOOD,
            )
            for index in range(200)
        ]
    )
    session.commit()

    app = FastAPI()
    app.include_router(inventory_router)
    app.mount(
        "/static",
        StaticFiles(directory=str(APP_DIR / "static")),
        name="static",
    )

    def override_session():
        yield session

    app.dependency_overrides[get_session] = override_session
    property_id = property_.id
    statement_count = 0

    def count_statements(_connection, _cursor, _statement, _parameters, _context, _many):
        nonlocal statement_count
        statement_count += 1

    event.listen(database_engine, "before_cursor_execute", count_statements)
    try:
        inventory = get_inventory(session, property_id)
        assert len(inventory["items"]) == 200
        assert statement_count == 3
        statement_count = 0
        with TestClient(app) as client:
            client.cookies.set("current_user_id", str(user.id))
            response = client.get(f"/properties/{property_id}/inventory")
        assert response.status_code == 200
        assert "Objet 199" in response.text
        assert statement_count == 8  # + the Gmail address (mailto links)
    finally:
        event.remove(database_engine, "before_cursor_execute", count_statements)


def test_item_row_shows_photos_and_links_one_from_the_gallery(session):
    user = create_user(session, "Alice")
    property_ = create_test_property(session, user, "Appartement")
    room = create_room(session, property_.id, "Séjour")
    item = create_item(session, property_.id, room.id, "Canapé")
    first = create_photo(session, property_.id, user.id, "a")
    second = create_photo(session, property_.id, user.id, "b")
    attach_photo(session, property_.id, item.id, first.id)
    app = FastAPI()
    app.include_router(inventory_router)
    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
    app.dependency_overrides[get_session] = lambda: session
    with TestClient(app) as client:
        client.cookies.set("current_user_id", str(user.id))
        page = client.get(f"/properties/{property_.id}/inventory").text
        assert f'/photos/{first.id}/thumbnail' in page and 'class="inventory-camera-button"' in page
        picker = client.get(f"/properties/{property_.id}/inventory/items/{item.id}/photo-picker").text
        assert f'value="{second.id}" >' in picker and f'value="{first.id}" checked' in picker
        response = client.post(f"/properties/{property_.id}/inventory/items/{item.id}/photos/link",
                               data={"photo_id": str(second.id)}, follow_redirects=False)
        assert response.status_code == 303
        assert client.post(f"/properties/{property_.id}/inventory/items/{item.id}/photos/link",
                           data={"photo_id": "x"}).status_code == 400
    linked = session.exec(select(InventoryItemPhoto.photo_id).where(InventoryItemPhoto.item_id == item.id)).all()
    assert sorted(linked) == sorted([first.id, second.id])


def test_printed_inventory_is_plain_text_with_large_photos_and_signatures(session):
    user = create_user(session, "Alice")
    property_ = create_test_property(session, user, "Appartement")
    room = create_room(session, property_.id, "Séjour")
    item = create_item(session, property_.id, room.id, "Canapé d’angle")
    photo = create_photo(session, property_.id, user.id, "a")
    attach_photo(session, property_.id, item.id, photo.id)
    app = FastAPI()
    app.include_router(inventory_router)
    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
    app.dependency_overrides[get_session] = lambda: session
    with TestClient(app) as client:
        client.cookies.set("current_user_id", str(user.id))
        page = client.get(f"/properties/{property_.id}/inventory?include_photos=true").text
        without = client.get(f"/properties/{property_.id}/inventory").text
    printed = page.split('class="print-only inventory-print print-document"', 1)[1]
    assert "Inventaire et état détaillé du mobilier" in printed
    assert '<table class="print-table">' in printed and "<td>Canapé d’angle</td>" in printed
    assert f"/photos/{photo.id}/display" in printed  # full-size image, not the thumbnail
    assert "Le bailleur" in printed and "Le locataire" in printed and "lu et approuvé" in printed
    assert f"/photos/{photo.id}/display\" alt" not in without.split("print-document", 1)[1]


def test_print_rules_apply_on_a4_and_the_chosen_condition_stands_out():
    css = (APP_DIR / "static" / "css" / "app.css").read_text(encoding="utf-8")
    block = css[css.rindex("@media print {"):]
    # Top-level block (not nested in a phone-width media query): tables wrap, photos are large.
    assert css[: css.rindex("@media print {")].count("{") == css[: css.rindex("@media print {")].count("}")
    assert "@page { size: A4" in block and "table-layout: fixed" in block
    assert "max-height: 115mm" in block and "#inventory-content" in block
    assert ".condition-segments .condition-button.selected" in css and 'content: "✓"' in css


def test_gallery_dialog_puts_the_item_room_first_and_saves_the_ticked_photos(session):
    user = create_user(session, "Alice")
    property_ = create_test_property(session, user, "Appartement")
    kitchen = create_room(session, property_.id, "Cuisine")
    item = create_item(session, property_.id, kitchen.id, "Réfrigérateur")
    living = create_photo(session, property_.id, user.id, "a")
    fridge = create_photo(session, property_.id, user.id, "b")
    oven = create_photo(session, property_.id, user.id, "c")
    fridge.room = "cuisine"  # added from the inventory: the room's name, whatever the case
    oven.room = "kitchen"  # added to the gallery: the gallery's kitchen
    session.add_all([fridge, oven])
    session.commit()
    attach_photo(session, property_.id, item.id, living.id)

    choices = photo_choices(session, property_.id, item.id)
    assert [photo.id for photo in choices["same_room"]] == [oven.id, fridge.id]
    assert [name for name, _photos in choices["other_rooms"]] == ["Séjour"]
    assert choices["linked"] == {living.id} and choices["other_count"] == 1

    app = FastAPI()
    app.include_router(inventory_router)
    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
    app.dependency_overrides[get_session] = lambda: session
    with TestClient(app) as client:
        client.cookies.set("current_user_id", str(user.id))
        page = client.get(f"/properties/{property_.id}/inventory").text
        assert 'id="inventory-photo-dialog"' in page and 'class="inventory-gallery-button" data-dialog="photo-picker"' in page
        picker = client.get(f"/properties/{property_.id}/inventory/items/{item.id}/photo-picker").text
        assert picker.index(f'value="{oven.id}"') < picker.index(f'value="{living.id}"')
        assert "pièce de l’objet" in picker and "Séjour <small" in picker and "<details" not in picker
        # Every room is shown at once; a new photo can be taken from the dialog, sent to the item's row.
        assert "Nouvelle photo" in picker and f'data-chips-before="#inventory-row-{item.id} .inventory-camera"' in picker
        assert f'id="photo-picker-upload-{item.id}"' in picker and f'form="photo-picker-upload-{item.id}"' in picker
        # One save links the ticked photos and unlinks the others.
        response = client.post(f"/properties/{property_.id}/inventory/items/{item.id}/photos/set",
                               data={"photo_ids": [str(fridge.id), str(oven.id)]},
                               headers={"HX-Request": "true"})
        assert response.status_code == 200
        assert "2 photos liées, 1 déliée" in response.headers["HX-Trigger"].encode().decode("unicode_escape")
        assert client.post(f"/properties/{property_.id}/inventory/items/{item.id}/photos/set",
                           data={"photo_ids": "x"}).status_code == 400
    linked = session.exec(select(InventoryItemPhoto.photo_id).where(InventoryItemPhoto.item_id == item.id)).all()
    assert sorted(linked) == sorted([fridge.id, oven.id])
    other = create_test_property(session, user, "Autre")
    stranger = create_photo(session, other.id, user.id, "d")
    with pytest.raises(LookupError):
        set_item_photos(session, property_.id, item.id, [stranger.id])


def test_gallery_rooms_match_the_usual_inventory_room_names():
    assert photo_in_room("living_room", "Séjour") and photo_in_room("living_room", "Salon")
    assert photo_in_room("bedroom", "Chambre 2") and photo_in_room("bathroom", "Salle d’eau")
    assert photo_in_room("Entrée", "entree") and photo_in_room("outdoor", "Balcon")
    assert not photo_in_room("bedroom", "Cuisine") and not photo_in_room("other", "Autre pièce")
    assert not photo_in_room("kitchen", "Chambre") and not photo_in_room("", "Cuisine")


def test_gallery_suggests_photos_whose_caption_or_file_name_names_the_item(session):
    user = create_user(session, "Alice")
    property_ = create_test_property(session, user, "Appartement")
    kitchen = create_room(session, property_.id, "Cuisine")
    item = create_item(session, property_.id, kitchen.id, "Fourchettes inox")
    named = create_photo(session, property_.id, user.id, "a")
    named.caption, named.original_name, named.room = "", "IMG_2041_fourchette.jpg", "other"
    captioned = create_photo(session, property_.id, user.id, "b")
    captioned.caption, captioned.room = "Couverts : fourchettes et couteaux", "kitchen"
    unrelated = create_photo(session, property_.id, user.id, "c")
    unrelated.caption, unrelated.original_name, unrelated.room = "Hotte", "DSC_0001.jpg", "kitchen"
    session.add_all([named, captioned, unrelated])
    session.commit()

    choices = photo_choices(session, property_.id, item.id)
    # Matching photos come first, those of the item's room before the others; no duplicate below.
    assert [photo.id for photo in choices["suggested"]] == [captioned.id, named.id]
    assert [photo.id for photo in choices["same_room"]] == [unrelated.id]
    assert choices["other_rooms"] == [] and choices["other_count"] == 0

    words = {"refrigerateur"}
    fridge = Photo(property_id=property_.id, room="other", caption="", original_name="refrigerateur_cuisine.jpg",
                   sha256="d" * 64, mime="image/jpeg", width=1, height=1, uploaded_by=user.id)
    assert photo_score(words, fridge) == 1
    noise = Photo(property_id=property_.id, room="other", caption="Photo du salon", original_name="IMG_1234.jpg",
                  sha256="e" * 64, mime="image/jpeg", width=1, height=1, uploaded_by=user.id)
    assert photo_score({"table"}, noise) == 0

    app = FastAPI()
    app.include_router(inventory_router)
    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
    app.dependency_overrides[get_session] = lambda: session
    with TestClient(app) as client:
        client.cookies.set("current_user_id", str(user.id))
        picker = client.get(f"/properties/{property_.id}/inventory/items/{item.id}/photo-picker").text
    assert "Suggérées" in picker and "IMG_2041_fourchette.jpg" in picker
    assert picker.index(f'value="{captioned.id}"') < picker.index(f'value="{unrelated.id}"')
    assert picker.count(f'value="{captioned.id}"') == 1
