import hashlib
import zipfile
from datetime import date

from PIL import Image
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import select

from app.inventory_enums import InventoryCategory, InventoryCondition
from app.models import (
    InventoryItem,
    InventoryRoom,
    KeyInfo,
    Listing,
    ListingOutcome,
    ListingPhoto,
    ListingPublication,
    ListingStatus,
    Photo,
    Tenant,
)
from app.db import get_session
from app.routes.listings import router
from app.routes.web import APP_DIR, router as web_router
from app.services.listings import (
    close_listing,
    create_from_property,
    create_photo_zip,
    duplicate,
    description_from_template,
    load_config,
    listing_photos,
    mark_online,
    platform_config,
    property_listing_cards,
    readiness,
)
from app.services.photos import photo_derivative_path
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user


def _property(session, *, furnished=True):
    user = create_user(session, "Listing user")
    property_ = create_property(
        session,
        user.id,
        parse_property_form(
            {
                "kind": "apartment",
                "name": "Appartement test",
                "address": "12 rue du Test, 31000 Toulouse",
                "surface_m2": "42",
                "floor": "2",
                "is_furnished": "on" if furnished else "",
            },
            user,
            session,
        ),
    )
    return user, property_


def _photo(session, property_, user, name, room, cover=False):
    digest = hashlib.sha256(name.encode()).hexdigest()
    photo = Photo(
        property_id=property_.id,
        room=room,
        caption=name,
        sha256=digest,
        mime="image/jpeg",
        width=10,
        height=10,
        uploaded_by=user.id,
        is_cover=cover,
    )
    session.add(photo)
    session.commit()
    session.refresh(photo)
    return photo


def test_prefill_uses_property_current_tenant_key_info_and_photo_order(session):
    user, property_ = _property(session)
    session.add(
        Tenant(
            property_id=property_.id,
            name="Locataire",
            rent_cents=85000,
            charges_cents=8000,
            deposit_cents=85000,
            lease_start=date.today(),
        )
    )
    session.add_all(
        [
            KeyInfo(property_id=property_.id, label="DPE", value="C"),
            KeyInfo(property_id=property_.id, label="GES", value="A"),
        ]
    )
    bedroom = _photo(session, property_, user, "bedroom", "bedroom")
    cover = _photo(session, property_, user, "cover", "living_room", cover=True)
    listing = create_from_property(session, property_.id, user.id)

    assert listing.rent_cents == 85000
    assert listing.charges_cents == 8000
    assert listing.deposit_cents == 85000
    assert listing.surface_m2 == 42
    assert listing.floor == "2"
    assert listing.public_location == property_.address
    assert listing.furnished is True
    assert (listing.energy_class, listing.ges_class) == ("C", "A")
    assert [photo.id for photo in listing_photos(session, listing.id)] == [
        cover.id,
        bedroom.id,
    ]


def test_template_substitution_keeps_unknown_placeholders(monkeypatch, tmp_path, session):
    user, property_ = _property(session, furnished=False)
    listing = create_from_property(session, property_.id, user.id)
    config_path = tmp_path / "listing.toml"
    config_path.write_text(
        '[template]\ndescription = "À louer {title}, {unknown}"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr("app.services.listings._CONFIG_PATH", config_path)
    assert description_from_template(session, listing) == (
        "À louer Appartement test, {unknown}"
    )


def test_description_leaves_no_gap_and_uses_french_numbers_and_dates(session):
    user, property_ = _property(session, furnished=False)
    listing = create_from_property(session, property_.id, user.id)
    listing.surface_m2, listing.rooms_count, listing.bedrooms_count = 28.0, None, None
    listing.available_from, listing.deposit_cents = None, None
    sparse = description_from_template(session, listing)
    assert "28 m²" in sparse and "28.0" not in sparse
    assert "pièce" not in sparse and "Disponible" not in sparse and "Dépôt" not in sparse
    assert "\n\n\n" not in sparse and sparse == sparse.strip()
    if listing.rent_cents is None:
        assert "Loyer" not in sparse

    listing.rooms_count, listing.bedrooms_count, listing.surface_m2 = 2, 1, 41.5
    listing.available_from, listing.deposit_cents = date(2027, 2, 1), 125000
    full = description_from_template(session, listing)
    assert "41,5 m² · 2 pièces · 1 chambre" in full
    assert "Dépôt de garantie : 1\u202f250,00 €" in full and full.endswith("Disponible le 01/02/2027.")


def test_inventory_is_inserted_by_room_and_quantity(session):
    user, property_ = _property(session)
    room = InventoryRoom(
        property_id=property_.id, name="Séjour", name_norm="sejour", sort_order=0
    )
    session.add(room)
    session.flush()
    session.add(
        InventoryItem(
            property_id=property_.id,
            room_id=room.id,
            label="Chaise",
            label_norm="chaise",
            category=InventoryCategory.FURNITURE,
            condition=InventoryCondition.GOOD,
            quantity=4,
        )
    )
    session.commit()
    listing = create_from_property(session, property_.id, user.id)
    assert "Mobilier :" in listing.description
    assert "Séjour : Chaise (x4)" in listing.description


def test_platform_limits_read_from_toml_and_readiness_warnings(session):
    user, property_ = _property(session)
    listing = create_from_property(session, property_.id, user.id)
    limits = platform_config("leboncoin")
    assert limits["title_max_length"] == load_config()["platforms"]["leboncoin"]["title_max_length"]
    listing.title = "x" * (limits["title_max_length"] + 1)
    listing.description = "x" * (limits["description_max_length"] + 1)
    result = readiness(session, listing)
    assert result["checks"][0][1] is False
    assert result["checks"][1][1] is False
    assert len(result["warnings"]) == 2
    assert result["checks"][2][1] is False


def test_duplicate_is_a_draft_with_same_photos_and_no_publication_history(session):
    user, property_ = _property(session)
    photo = _photo(session, property_, user, "photo", "kitchen")
    listing = create_from_property(session, property_.id, user.id)
    listing.rent_cents = 100000
    session.add(listing)
    session.commit()
    publication = mark_online(session, listing, date(2026, 1, 1))
    duplicate_listing = duplicate(session, listing.id, user.id)

    assert listing.status == ListingStatus.ONLINE
    assert duplicate_listing.status == ListingStatus.DRAFT
    assert duplicate_listing.based_on_id == listing.id
    assert duplicate_listing.title == listing.title
    assert session.exec(
        select(ListingPhoto).where(ListingPhoto.listing_id == duplicate_listing.id)
    ).one().photo_id == photo.id
    assert session.exec(
        select(ListingPublication).where(
            ListingPublication.listing_id == duplicate_listing.id
        )
    ).all() == []
    assert publication.rent_cents_at_publication == listing.rent_cents


def test_publication_snapshot_is_integer_cents_and_close_records_outcome(session):
    user, property_ = _property(session)
    listing = create_from_property(session, property_.id, user.id)
    listing.rent_cents = 98765
    session.add(listing)
    session.commit()
    publication = mark_online(session, listing, date(2026, 1, 4))
    listing.rent_cents = 100000
    session.add(listing)
    session.commit()
    close_listing(session, listing, date(2026, 1, 20), ListingOutcome.RENTED, 7)

    session.refresh(publication)
    assert publication.rent_cents_at_publication == 98765
    assert publication.outcome == ListingOutcome.RENTED
    assert publication.contacts_count == 7
    assert listing.status == ListingStatus.CLOSED


def test_photo_zip_uses_selected_order_and_expected_names(session, tmp_path):
    user, property_ = _property(session)
    first = _photo(session, property_, user, "first", "living_room")
    second = _photo(session, property_, user, "second", "bedroom")
    listing = create_from_property(session, property_.id, user.id)
    from app.services.listings import set_photos

    set_photos(session, listing, [second.id, first.id])
    data_dir = tmp_path / "data"
    for photo, content in ((second, b"second"), (first, b"first")):
        path = photo_derivative_path(data_dir, photo.sha256, "display")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    archive_path = create_photo_zip(session, listing, data_dir)
    with zipfile.ZipFile(archive_path) as archive:
        assert archive.namelist() == ["01.jpg", "02.jpg"]
        assert archive.read("01.jpg") == b"second"
        assert archive.read("02.jpg") == b"first"


def test_listing_card_query_count_is_constant_across_list_size(session, database_engine):
    user, property_ = _property(session)
    listing = create_from_property(session, property_.id, user.id)
    statements = []

    def count_statement(_connection, _cursor, statement, _parameters, _context, _many):
        nonlocal statements
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(database_engine, "before_cursor_execute", count_statement)
    try:
        property_listing_cards(session, property_.id)
        assert len(statements) == 3
        for index in range(4):
            duplicate(session, listing.id, user.id)
        statements.clear()
        property_listing_cards(session, property_.id)
        assert len(statements) == 3, statements
    finally:
        event.remove(database_engine, "before_cursor_execute", count_statement)


def test_listing_editor_publication_mode_and_property_block_render(session):
    user, property_ = _property(session)
    listing = create_from_property(session, property_.id, user.id)
    app = FastAPI()
    app.include_router(web_router)
    app.include_router(router)
    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")

    def override_session():
        yield session

    app.dependency_overrides[get_session] = override_session
    with TestClient(app, follow_redirects=False) as client:
        client.cookies.set("current_user_id", str(user.id))
        property_page = client.get(f"/properties/{property_.id}")
        assert property_page.status_code == 200
        assert "Annonces" in property_page.text
        assert listing.name in property_page.text
        editor = client.get(
            f"/properties/{property_.id}/listings/{listing.id}/edit"
        )
        assert editor.status_code == 200
        assert "Vérifications avant publication" in editor.text
        save_response = client.post(
            f"/properties/{property_.id}/listings/{listing.id}/edit",
            data={
                "name": "Annonce sauvegardée",
                "platform": "leboncoin",
                "title": "Appartement Toulouse",
                "description": "Description éditée",
                "rent": "950.25",
                "charges": "55.50",
                "charges_included": "on",
                "deposit": "950",
                "agency_fees": "300",
                "furnished": "on",
                "surface_m2": "42",
                "rooms_count": "2",
                "bedrooms_count": "1",
                "floor": "2",
                "energy_class": "C",
                "ges_class": "A",
                "available_from": "2026-04-01",
                "public_location": "Toulouse centre",
                "attribute_balcony": "Oui",
            },
            follow_redirects=False,
        )
        assert save_response.status_code == 303
        session.refresh(listing)
        assert listing.rent_cents == 95025
        assert listing.charges_cents == 5550
        assert listing.charges_included is True
        assert listing.agency_fees_cents == 30000
        assert listing.attributes == '{"balcony": "Oui"}'
        publication_page = client.get(
            f"/properties/{property_.id}/listings/{listing.id}/publish"
        )
        assert publication_page.status_code == 200
        assert "Copier tout le texte" in publication_page.text
        assert "Aucune publication historisée" in publication_page.text
        online_response = client.post(
            f"/properties/{property_.id}/listings/{listing.id}/online",
            data={"published_on": "2026-04-01", "external_url": "https://example.test/ad"},
            follow_redirects=False,
        )
        assert online_response.status_code == 303
        assert session.exec(
            select(ListingPublication).where(
                ListingPublication.listing_id == listing.id
            )
        ).one().rent_cents_at_publication == 95025
        close_response = client.post(
            f"/properties/{property_.id}/listings/{listing.id}/close",
            data={
                "ended_on": "2026-04-20",
                "outcome": "rented",
                "contacts_count": "5",
            },
            follow_redirects=False,
        )
        assert close_response.status_code == 303
        assert session.get(Listing, listing.id).status == ListingStatus.CLOSED
