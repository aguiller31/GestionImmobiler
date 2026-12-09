from datetime import date
import io
from dataclasses import replace

import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import event
from sqlmodel import Session, select

from app.db import get_session
from app.inventory_enums import InventoryCategory, InventoryCondition
from app.models import (
    Document,
    DocumentCategory,
    Inspection,
    InspectionIssue,
    InspectionIssueResponsibility,
    InspectionIssueStatus,
    InspectionItem,
    InspectionKind,
    InspectionMeter,
    InspectionPhoto,
    InspectionRoom,
    InspectionStatus,
    InventoryItem,
    InventoryRoom,
    MemberRole,
    Photo,
    PropertyMember,
    Tenant,
    User,
)
from app.config import settings
from app.routes import inspections as inspections_routes
from app.routes.inspections import APP_DIR, router
from app.services.inspections import (
    CONDITION_RANK,
    add_item,
    blank_form,
    add_issue,
    apply_to_inventory,
    compare,
    create_entry,
    create_exit,
    create_legacy,
    finalize,
    issue_deposit_summary,
    link_photo,
    reopen,
    update_item,
)
from app.services.properties import create_property, parse_property_form
from app.services.library import resolve
from app.services.users import create_user


def create_inspection_property(session, *, furnished=True):
    user = create_user(session, "Inspection owner")
    property_ = create_property(
        session,
        user.id,
        parse_property_form(
            {
                "kind": "apartment",
                "name": "Appartement test inspection",
                "address": "1 rue de test",
                "is_furnished": "on" if furnished else "",
            },
            user,
            session,
        ),
    )
    return user, property_


def add_inventory(session, property_, room_name, label, quantity, condition, sort=0):
    room = session.exec(
        select(InventoryRoom).where(
            InventoryRoom.property_id == property_.id,
            InventoryRoom.name == room_name,
        )
    ).first()
    if room is None:
        room = InventoryRoom(
            property_id=property_.id,
            name=room_name,
            name_norm=room_name.casefold(),
            sort_order=0,
        )
        session.add(room)
        session.flush()
    item = InventoryItem(
        property_id=property_.id,
        room_id=room.id,
        label=label,
        label_norm=label.casefold(),
        category=InventoryCategory.FURNITURE,
        quantity=quantity,
        condition=condition,
        sort_order=sort,
    )
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def create_pdf(session, property_, user, name="Archive entrée.pdf"):
    document = Document(
        property_id=property_.id,
        display_name=name,
        original_name=name,
        sha256=("f" if "entrée" in name else "e") * 64,
        mime="application/pdf",
        size_bytes=1,
        category=DocumentCategory.LEASE_TENANTS,
        uploaded_by=user.id,
    )
    session.add(document)
    session.commit()
    session.refresh(document)
    return document


def test_entry_snapshots_only_active_inventory_and_exit_copies_references(session):
    user, property_ = create_inspection_property(session)
    sofa = add_inventory(
        session, property_, "Séjour", "Canapé", 1, InventoryCondition.GOOD
    )
    inactive = add_inventory(
        session, property_, "Séjour", "Ancien meuble", 1, InventoryCondition.WORN
    )
    inactive.is_active = False
    session.add(inactive)
    session.commit()

    entry = create_entry(session, property_.id, None, date(2026, 1, 2), user.id)
    rooms = session.exec(
        select(InspectionRoom).where(InspectionRoom.inspection_id == entry.id)
    ).all()
    items = session.exec(
        select(InspectionItem).where(InspectionItem.inspection_id == entry.id)
    ).all()
    assert entry.is_furnished is True
    assert [room.name for room in rooms] == ["Séjour"]
    assert len(items) == 1
    assert items[0].inventory_item_id == sofa.id
    assert items[0].quantity == 1
    assert items[0].condition == InventoryCondition.GOOD
    assert items[0].checked is False

    exit_inspection = create_exit(session, entry.id, user.id)
    exit_item = session.exec(
        select(InspectionItem).where(
            InspectionItem.inspection_id == exit_inspection.id
        )
    ).one()
    assert exit_inspection.linked_entry_id == entry.id
    assert exit_item.reference_item_id == items[0].id
    assert exit_item.quantity == items[0].quantity
    assert exit_item.condition is None
    assert exit_item.checked is False


def test_compare_statuses_use_ordered_condition_rank(session):
    user, property_ = create_inspection_property(session)
    fixtures = [
        ("Dégradé", InventoryCondition.GOOD, 1, "degraded", InventoryCondition.WORN, 1, True),
        ("Manquant", InventoryCondition.GOOD, 2, "missing", InventoryCondition.MISSING, 1, True),
        ("Amélioré", InventoryCondition.WORN, 1, "improved", InventoryCondition.GOOD, 1, True),
        ("Inchangé", InventoryCondition.NEW, 1, "identical", InventoryCondition.NEW, 1, True),
        ("À vérifier", InventoryCondition.GOOD, 1, "unchecked", None, 1, False),
    ]
    assert sorted(CONDITION_RANK.values()) == [0, 1, 2, 3, 4, 5]
    for label, before, quantity, _status, _after, _exit_quantity, _checked in fixtures:
        add_inventory(session, property_, "Séjour", label, quantity, before)
    entry = create_entry(session, property_.id, None, date(2026, 1, 2), user.id)
    exit_inspection = create_exit(session, entry.id, user.id)
    exit_items = session.exec(
        select(InspectionItem)
        .where(InspectionItem.inspection_id == exit_inspection.id)
        .order_by(InspectionItem.sort_order, InspectionItem.id)
    ).all()
    for item, fixture in zip(exit_items, fixtures):
        update_item(
            session,
            exit_inspection.id,
            item.id,
            condition=fixture[4],
            quantity=fixture[5],
            checked=fixture[6],
        )
    add_item(
        session,
        exit_inspection.id,
        exit_items[0].room_id,
        "Lampe ajoutée",
    )
    statuses = {row["item"].label: row["status"] for row in compare(session, exit_inspection.id)}
    for label, _before, _quantity, expected, _after, _exit_quantity, _checked in fixtures:
        assert statuses[label] == expected
    assert statuses["Lampe ajoutée"] == "added"
    assert CONDITION_RANK[InventoryCondition.MISSING] > CONDITION_RANK[InventoryCondition.BROKEN]


def test_finalize_blocks_unchecked_and_locks_edits_until_confirmed_reopen(session):
    user, property_ = create_inspection_property(session)
    add_inventory(session, property_, "Cuisine", "Réfrigérateur", 1, InventoryCondition.GOOD)
    inspection = create_entry(session, property_.id, None, date.today(), user.id)
    item = session.exec(
        select(InspectionItem).where(InspectionItem.inspection_id == inspection.id)
    ).one()
    with pytest.raises(ValueError, match="Vérifiez tous"):
        finalize(session, inspection.id)
    finalize(session, inspection.id, ignore_unchecked=True)
    with pytest.raises(ValueError, match="finalisé"):
        update_item(session, inspection.id, item.id, checked=True)
    with pytest.raises(ValueError, match="confirmée"):
        reopen(session, inspection.id)
    reopen(session, inspection.id, confirmed=True)
    update_item(session, inspection.id, item.id, checked=True)
    finalize(session, inspection.id)
    assert session.get(Inspection, inspection.id).status == InspectionStatus.FINALIZED


def test_finalize_route_redirects_both_plain_and_htmx_submissions(session, database_engine):
    user, property_ = create_inspection_property(session)
    add_inventory(session, property_, "Cuisine", "Four", 1, InventoryCondition.GOOD)
    first = create_entry(session, property_.id, None, date.today(), user.id)
    app = FastAPI()
    app.include_router(router)
    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")

    def override_session():
        with Session(database_engine) as route_session:
            yield route_session

    app.dependency_overrides[get_session] = override_session
    target = f"/properties/{property_.id}/inspections/{first.id}"
    with TestClient(app) as client:
        client.cookies.set("current_user_id", str(user.id))
        htmx = client.post(f"{target}/finalize", data={"ignore_unchecked": "on"},
                           headers={"HX-Request": "true"}, follow_redirects=False)
        assert htmx.status_code == 204
        assert htmx.headers["HX-Redirect"] == target
        client.post(f"{target}/reopen", data={"confirmed": "yes"}, follow_redirects=False)
        plain = client.post(f"{target}/finalize", data={"ignore_unchecked": "on"},
                            follow_redirects=False)
    assert plain.status_code == 303
    assert plain.headers["location"] == target


def test_apply_inventory_preview_and_changes_are_opt_in(session):
    user, property_ = create_inspection_property(session)
    existing = add_inventory(
        session, property_, "Cuisine", "Four", 1, InventoryCondition.GOOD
    )
    inspection = create_entry(session, property_.id, None, date.today(), user.id)
    room = session.exec(
        select(InspectionRoom).where(InspectionRoom.inspection_id == inspection.id)
    ).one()
    existing_snapshot = session.exec(
        select(InspectionItem).where(
            InspectionItem.inspection_id == inspection.id,
            InspectionItem.inventory_item_id == existing.id,
        )
    ).one()
    update_item(
        session,
        inspection.id,
        existing_snapshot.id,
        quantity=2,
        condition=InventoryCondition.WORN,
    )
    added = add_item(session, inspection.id, room.id, "Bouilloire")
    preview = apply_to_inventory(session, inspection.id, preview=True)
    assert {row["action"] for row in preview} == {"update_item", "create_item"}
    assert existing.quantity == 1
    assert session.exec(
        select(InventoryItem).where(InventoryItem.label == "Bouilloire")
    ).first() is None
    apply_to_inventory(session, inspection.id, preview=False)
    session.refresh(existing)
    assert existing.quantity == 2
    assert existing.condition == InventoryCondition.WORN
    new_inventory = session.exec(
        select(InventoryItem).where(
            InventoryItem.property_id == property_.id,
            InventoryItem.label == added.label,
        )
    ).one()
    assert new_inventory.room_id == existing.room_id
    assert new_inventory.quantity == added.quantity
    apply_to_inventory(session, inspection.id, preview=False)
    assert len(
        session.exec(
            select(InventoryItem).where(
                InventoryItem.property_id == property_.id,
                InventoryItem.label == added.label,
            )
        ).all()
    ) == 1


def test_tenant_issue_costs_are_integer_cents_and_pdf_archive_is_legacy(session):
    user, property_ = create_inspection_property(session)
    from app.models import Tenant

    tenant = Tenant(
        property_id=property_.id,
        name="Camille Fictive",
        rent_cents=70000,
        charges_cents=0,
        deposit_cents=85000,
        lease_start=date(2025, 1, 1),
    )
    session.add(tenant)
    session.commit()
    document = create_pdf(session, property_, user)
    legacy = create_legacy(
        session, property_.id, tenant.id, "entry", date(2025, 1, 1), document.id, user.id
    )
    assert legacy.source_document_id == document.id
    assert session.exec(
        select(InspectionItem).where(InspectionItem.inspection_id == legacy.id)
    ).first() is None

    exit_doc = create_pdf(session, property_, user, "Archive sortie.pdf")
    exit_legacy = create_legacy(
        session, property_.id, tenant.id, "exit", date(2026, 1, 1), exit_doc.id, user.id
    )
    add_issue(session, exit_legacy.id, "Mur abîmé")
    issue = session.exec(
        select(InspectionIssue).where(InspectionIssue.inspection_id == exit_legacy.id)
    ).one()
    issue.responsibility = InspectionIssueResponsibility.TENANT
    issue.estimated_cost_cents = 12_345
    issue.status = InspectionIssueStatus.DEDUCTED
    session.add(issue)
    session.commit()
    assert issue_deposit_summary(session, exit_legacy.id) == {
        "proposed_cents": 12_345,
        "deposit_cents": 85_000,
        "remaining_cents": 72_655,
    }


def test_photo_link_deletion_never_deletes_the_photo(session):
    user, property_ = create_inspection_property(session)
    inspection = create_entry(session, property_.id, None, date.today(), user.id)
    photo = Photo(
        property_id=property_.id,
        room="Séjour",
        sha256="a" * 64,
        mime="image/jpeg",
        width=10,
        height=10,
        uploaded_by=user.id,
    )
    session.add(photo)
    session.commit()
    link = link_photo(session, inspection.id, photo.id)
    session.delete(link)
    session.commit()
    assert session.get(InspectionPhoto, link.id) is None
    assert session.get(Photo, photo.id) is not None
    link_photo(session, inspection.id, photo.id)
    session.delete(inspection)
    session.commit()
    assert session.exec(select(InspectionPhoto).where(InspectionPhoto.photo_id == photo.id)).first() is None
    assert session.get(Photo, photo.id) is not None


def test_inspection_pages_keep_query_counts_constant_with_100_items(
    session, database_engine
):
    user, property_ = create_inspection_property(session)
    for index in range(100):
        add_inventory(
            session,
            property_,
            "Séjour",
            f"Objet {index:03}",
            1,
            InventoryCondition.GOOD,
            index,
        )
    entry = create_entry(session, property_.id, None, date.today(), user.id)
    exit_inspection = create_exit(session, entry.id, user.id)
    viewer = create_user(session, "Inspection viewer")
    session.add(
        PropertyMember(
            user_id=viewer.id, property_id=property_.id, role=MemberRole.VIEWER
        )
    )
    session.commit()

    app = FastAPI()
    app.include_router(router)
    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")

    def override_session():
        with Session(database_engine) as route_session:
            yield route_session

    app.dependency_overrides[get_session] = override_session
    statement_count = 0

    def count_statement(_connection, _cursor, _statement, _parameters, _context, _many):
        nonlocal statement_count
        statement_count += 1

    event.listen(database_engine, "before_cursor_execute", count_statement)
    try:
        with TestClient(app) as client:
            client.cookies.set("current_user_id", str(viewer.id))
            fill = client.get(
                f"/properties/{property_.id}/inspections/{exit_inspection.id}"
            )
            fill_queries = statement_count
            statement_count = 0
            comparison = client.get(
                f"/properties/{property_.id}/inspections/{exit_inspection.id}/compare"
            )
            compare_queries = statement_count
            small_user, small_property = create_inspection_property(session)
            add_inventory(
                session,
                small_property,
                "Séjour",
                "Un seul objet",
                1,
                InventoryCondition.GOOD,
            )
            small_entry = create_entry(
                session, small_property.id, None, date.today(), small_user.id
            )
            small_exit = create_exit(session, small_entry.id, small_user.id)
            client.cookies.set("current_user_id", str(small_user.id))
            statement_count = 0
            small_fill = client.get(
                f"/properties/{small_property.id}/inspections/{small_exit.id}"
            )
            small_fill_queries = statement_count
            statement_count = 0
            small_comparison = client.get(
                f"/properties/{small_property.id}/inspections/{small_exit.id}/compare"
            )
            small_compare_queries = statement_count
            outsider = create_user(session, "Inspection outsider")
            client.cookies.set("current_user_id", str(outsider.id))
            forbidden = client.get(
                f"/properties/{property_.id}/inspections/{exit_inspection.id}"
            )
        assert fill.status_code == 200
        assert comparison.status_code == 200
        assert small_fill.status_code == 200
        assert small_comparison.status_code == 200
        assert forbidden.status_code == 404
        assert "Objet 099" in fill.text
        assert "Objet 099" in comparison.text
        assert fill_queries == 18  # + the Gmail address (mailto links), + the inventory photo counts
        assert compare_queries == 23  # + the Gmail address
        assert small_fill_queries < 20
        assert small_compare_queries < 30
        print(
            f"Inspection fill: {fill_queries} SQL statements "
            f"{len(fill.content)} HTML bytes for 100 items; "
            f"comparison: {compare_queries} SQL statements "
            f"{len(comparison.content)} HTML bytes."
        )
    finally:
        event.remove(database_engine, "before_cursor_execute", count_statement)


def test_signed_scan_uses_document_storage_and_attaches_category_folder_and_tag(
    session, tmp_path, monkeypatch
):
    user, property_ = create_inspection_property(session)
    inspection = create_entry(session, property_.id, None, date.today(), user.id)
    monkeypatch.setattr(
        inspections_routes,
        "settings",
        replace(settings, data_dir=tmp_path / "data"),
    )
    app = FastAPI()
    app.include_router(router)
    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")

    def override_session():
        yield session

    app.dependency_overrides[get_session] = override_session
    with TestClient(app) as client:
        client.cookies.set("current_user_id", str(user.id))
        response = client.post(
            f"/properties/{property_.id}/inspections/{inspection.id}/signed-scan",
            files={"document": ("signe.pdf", io.BytesIO(b"%PDF-1.7\nscan"), "application/pdf")},
            follow_redirects=False,
        )
    assert response.status_code == 303
    session.refresh(inspection)
    document = session.get(Document, inspection.source_document_id)
    assert document.category == DocumentCategory.LEASE_TENANTS
    assert document.folder_id is not None
    assert resolve(
        document.rel_path, tmp_path / "data" / "library"
    ).is_file()
    from app.models import DocumentTag, Tag

    tag = session.exec(select(Tag).where(Tag.name == "État des lieux d’entrée")).one()
    assert session.get(DocumentTag, (document.id, tag.id)) is not None


def test_fill_additions_and_photo_upload_use_htmx_partials(session, tmp_path, monkeypatch):
    user, property_ = create_inspection_property(session)
    entry_item = add_inventory(
        session, property_, "Séjour", "Canapé", 1, InventoryCondition.GOOD
    )
    inspection = create_entry(session, property_.id, None, date.today(), user.id)
    room = session.exec(
        select(InspectionRoom).where(InspectionRoom.inspection_id == inspection.id)
    ).one()
    snapshot_item = session.exec(
        select(InspectionItem).where(
            InspectionItem.inspection_id == inspection.id,
            InspectionItem.inventory_item_id == entry_item.id,
        )
    ).one()
    monkeypatch.setattr(
        inspections_routes,
        "settings",
        replace(settings, data_dir=tmp_path / "data"),
    )
    app = FastAPI()
    app.include_router(router)
    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")

    def override_session():
        yield session

    app.dependency_overrides[get_session] = override_session
    with TestClient(app) as client:
        client.cookies.set("current_user_id", str(user.id))
        fill = client.get(
            f"/properties/{property_.id}/inspections/{inspection.id}"
        )
        added_item = client.post(
            f"/properties/{property_.id}/inspections/{inspection.id}/rooms/{room.id}/items",
            data={"label": "Lampe ajoutée", "category": "other", "quantity": "1"},
            headers={"HX-Request": "true"},
        )
        meter_response = client.post(
            f"/properties/{property_.id}/inspections/{inspection.id}/meters",
            data={
                "kind": "electricity",
                "label": "Compteur principal",
                "reading": "12345",
                "unit": "kWh",
            },
            headers={"HX-Request": "true"},
        )
        issue_response = client.post(
            f"/properties/{property_.id}/inspections/{inspection.id}/issues",
            data={
                "room_id": str(room.id),
                "item_id": str(snapshot_item.id),
                "description": "Trace sur le mur",
            },
            headers={"HX-Request": "true"},
        )
        image_buffer = io.BytesIO()
        Image.new("RGB", (20, 20), "red").save(image_buffer, format="JPEG")
        image_buffer.seek(0)
        photo_response = client.post(
            f"/properties/{property_.id}/inspections/{inspection.id}/photos",
            data={
                "room_id": str(room.id),
                "item_id": str(snapshot_item.id),
            },
            files={"photo": ("phone.jpg", image_buffer, "image/jpeg")},
            headers={"HX-Request": "true"},
        )
    assert fill.status_code == 200
    assert added_item.status_code == 200
    assert "Lampe ajoutée" in added_item.text
    assert "hx-swap-oob" in added_item.text
    assert meter_response.status_code == 200
    assert "Compteur principal" in meter_response.text
    assert issue_response.status_code == 200
    assert "Problème ajouté" in issue_response.text
    assert photo_response.status_code == 200
    assert 'data-display="/properties/' in photo_response.text
    photo_link = session.exec(
        select(InspectionPhoto).where(
            InspectionPhoto.inspection_id == inspection.id,
            InspectionPhoto.item_id == snapshot_item.id,
        )
    ).one()
    photo = session.get(Photo, photo_link.photo_id)
    assert photo.room == "Séjour"
    assert session.exec(
        select(InspectionMeter).where(InspectionMeter.inspection_id == inspection.id)
    ).one().reading == "12345"


def test_report_prints_wrapping_tables_and_full_size_photos(session, database_engine):
    user, property_ = create_inspection_property(session)
    add_inventory(session, property_, "Séjour", "Canapé", 1, InventoryCondition.GOOD)
    entry = create_entry(session, property_.id, None, date.today(), user.id)
    app = FastAPI()
    app.include_router(router)
    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")

    def override_session():
        with Session(database_engine) as route_session:
            yield route_session

    app.dependency_overrides[get_session] = override_session
    with TestClient(app) as client:
        client.cookies.set("current_user_id", str(user.id))
        report = client.get(f"/properties/{property_.id}/inspections/{entry.id}/report").text
        fill = client.get(f"/properties/{property_.id}/inspections/{entry.id}").text
    assert 'class="inspection-report print-document"' in report
    assert '<table class="print-table"><colgroup>' in report
    # The condition picked for a line is marked for sighted and screen-reader users alike.
    assert 'name="condition" value="good" checked><span>' in fill  # a checked radio, styled filled and bold


def test_long_report_is_light_loads_rooms_on_demand_and_reuses_inventory_photos(session):
    from app.models import InventoryItemPhoto

    user, property_ = create_inspection_property(session)
    rooms = ["Entrée", "Séjour", "Cuisine", "Chambre"]
    for room_index, room_name in enumerate(rooms):
        for number in range(15):
            add_inventory(session, property_, room_name, f"{room_name} {number}", 1, InventoryCondition.GOOD, number)
    sofa = add_inventory(session, property_, "Séjour", "Canapé", 1, InventoryCondition.GOOD, 99)
    armchair = add_inventory(session, property_, "Séjour", "Fauteuil", 1, InventoryCondition.GOOD, 100)
    photos = []
    for index in range(3):
        photo = Photo(property_id=property_.id, room="Séjour", mime="image/jpeg", width=1, height=1,
                      uploaded_by=user.id, sha256=f"{index}" * 64)
        session.add(photo)
        session.commit()
        photos.append(photo)
    session.add_all([
        InventoryItemPhoto(item_id=sofa.id, photo_id=photos[0].id),
        InventoryItemPhoto(item_id=sofa.id, photo_id=photos[1].id, edits='{"ratio":1,"crop":[0.1,0.1,0.5,0.5]}'),
        InventoryItemPhoto(item_id=armchair.id, photo_id=photos[1].id),  # shared: offered once
        InventoryItemPhoto(item_id=armchair.id, photo_id=photos[2].id),
    ])
    session.commit()
    inspection = create_entry(session, property_.id, None, date.today(), user.id)
    item = session.exec(select(InspectionItem).where(
        InspectionItem.inspection_id == inspection.id, InspectionItem.inventory_item_id == sofa.id)).one()
    base = f"/properties/{property_.id}/inspections/{inspection.id}"
    app = FastAPI()
    app.include_router(router)
    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
    app.dependency_overrides[get_session] = lambda: session
    hx = {"HX-Request": "true"}
    with TestClient(app) as client:
        client.cookies.set("current_user_id", str(user.id))
        page = client.get(base).text
        # The first two rooms are drawn, the later ones load when they come into view.
        assert page.count('<article id="item-') == 32 and page.count('hx-trigger="revealed"') == 2
        lazy_room = session.exec(select(InspectionRoom).where(
            InspectionRoom.inspection_id == inspection.id, InspectionRoom.name == "Cuisine")).one()
        loaded = client.get(f"{base}/rooms/{lazy_room.id}/items").text
        assert loaded.lstrip().startswith(f'<div id="inspection-items-room-{lazy_room.id}"') and "Cuisine 14" in loaded
        # A card: condition radios and « Vérifié » saved on change; the rest in the panel.
        card = page[page.index(f'id="item-{item.id}"'):]
        card = card[:card.index("</article>")]
        assert card.count('type="radio"') == 6 and "<textarea" not in card and 'data-dialog="panel"' in card
        assert 'title="Photos de l’inventaire à réutiliser"' in card
        panel = client.get(f"{base}/items/{item.id}/panel").text
        assert "Photos de l’inventaire" in panel and "Autres objets de la pièce « Séjour »" in panel
        offered = [photo.id for photo in photos if f'name="photo_id" value="{photo.id}"' in panel]
        assert offered == [photo.id for photo in photos]  # the shared photo once
        assert 'class="photo-edited"' in panel  # shown with its inventory crop
        # « Utiliser »: linked to the element without a new upload; the strip comes back alone.
        used = client.post(f"{base}/items/{item.id}/photos/link", data={"photo_id": photos[2].id}, headers=hx)
        assert used.status_code == 200 and used.headers["HX-Retarget"] == f"#item-photos-{item.id}"
        assert f"/photos/{photos[2].id}/display" in used.text
        assert client.post(f"{base}/items/{item.id}/photos/link", data={"photo_id": "x"}).status_code == 400
        link = session.exec(select(InspectionPhoto).where(InspectionPhoto.item_id == item.id)).one()
        assert f"{photos[2].id}" in client.get(f"{base}/items/{item.id}/panel").text.split("Photos de l’inventaire")[0]
        # Saving the panel redraws the card with the progress bar out of band.
        saved = client.post(f"{base}/items/{item.id}", data={"panel": "1", "quantity": "2", "comment": "Tache"}, headers=hx)
        assert saved.headers["HX-Retarget"] == f"#item-{item.id}" and "Tache" in saved.text and "×2" in saved.text
        assert 'id="inspection-progress"' in saved.text and 'hx-swap-oob="outerHTML"' in saved.text
        checked = client.post(f"{base}/items/{item.id}", data={"condition": "worn", "checked": ["false", "on"]}, headers=hx)
        assert "Avancement : 1/62" in checked.text
        # Removing a photo from the report keeps it in the gallery.
        removed = client.post(f"{base}/photos/{link.id}/delete", headers=hx)
        assert removed.status_code == 200 and f"/photos/{photos[2].id}/" not in removed.text
        assert session.get(Photo, photos[2].id) is not None
    session.refresh(item)
    assert (item.quantity, item.comment, item.condition, item.checked) == (2, "Tache", InventoryCondition.WORN, True)


def test_blank_paper_form_lists_inventory_rooms_items_quantities_and_condition_boxes(session, database_engine):
    user, property_ = create_inspection_property(session)
    add_inventory(session, property_, "Cuisine", "Verres", 6, InventoryCondition.GOOD)
    add_inventory(session, property_, "Cuisine", "Murs", 1, InventoryCondition.GOOD)
    gone = add_inventory(session, property_, "Cuisine", "Vieux grille-pain", 1, InventoryCondition.BROKEN)
    gone.is_active = False
    session.add(gone)
    session.commit()
    tenant = Tenant(property_id=property_.id, name="Locataire Fictif", rent_cents=50000, charges_cents=0, deposit_cents=0, lease_start=date(2026, 1, 1))
    session.add(tenant)
    session.commit()

    rooms = blank_form(session, property_.id)
    assert [room["name"] for room in rooms] == ["Cuisine"]
    labels = [item["label"] for item in rooms[0]["items"]]
    # The inventory's own « Murs » replaces the standard line; removed items are left out.
    assert labels.count("Murs") == 1 and "Vieux grille-pain" not in labels
    assert labels[0] == "Sol" and {"label": "Verres", "quantity": 6, "condition": InventoryCondition.GOOD,
                                   "notes": ""} in rooms[0]["items"]
    assert [item["label"] for item in blank_form(session, property_.id, surfaces=False)[0]["items"]] == ["Verres", "Murs"]

    app = FastAPI()
    app.include_router(router)
    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")

    def override_session():
        with Session(database_engine) as route_session:
            yield route_session

    app.dependency_overrides[get_session] = override_session
    with TestClient(app) as client:
        client.cookies.set("current_user_id", str(user.id))
        page = client.get(f"/properties/{property_.id}/inspections/blank-form").text
        named = client.get(f"/properties/{property_.id}/inspections/blank-form",
                           params={"kind": "exit", "tenant_id": tenant.id, "extra_lines": 1, "surfaces": "false"}).text
        listing = client.get(f"/properties/{property_.id}/inspections").text
    assert 'class="inspection-report print-document blank-form"' in page
    assert "<td>Verres</td><td class=\"center\">6</td>" in page
    # 8 lines (6 surfaces with Murs from the inventory, Verres) + 2 free lines, 6 boxes each.
    assert page.count('<span class="paper-box" aria-hidden="true"></span>') == (6 + 1 + 2) * 6
    assert "d’entrée <span class=\"paper-box\"></span> de sortie" in page
    assert "Notes sur la pièce" in page and "Observations générales" in page
    assert "État des lieux de sortie" in named and "Locataire Fictif" in named
    # Décret n° 2016-382: the landlord, a representative if any; on exit the tenant's new address
    # and the entry report's date; the 10 days to complete it only on entry.
    assert "<dt>Bailleur</dt>" in page and "Mandataire" in page
    assert "nouvelle adresse du locataire" in named and "date de l’état des lieux d’entrée" in named
    assert "dans les 10 jours" in page and "dans les 10 jours" not in named
    assert named.count('<span class="paper-box" aria-hidden="true"></span>') == (2 + 1) * 6
    assert f'action="/properties/{property_.id}/inspections/blank-form"' in listing
    assert 'value="contradictory"' in listing


def test_contradictory_paper_form_states_the_landlords_conditions(session, database_engine):
    user, property_ = create_inspection_property(session)
    add_inventory(session, property_, "Séjour", "Canapé", 1, InventoryCondition.WORN)
    lamp = add_inventory(session, property_, "Séjour", "Lampe", 2, InventoryCondition.BROKEN)
    lamp.notes = "Interrupteur cassé"
    session.add(lamp)
    session.commit()

    app = FastAPI()
    app.include_router(router)
    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")

    def override_session():
        with Session(database_engine) as route_session:
            yield route_session

    app.dependency_overrides[get_session] = override_session
    with TestClient(app) as client:
        client.cookies.set("current_user_id", str(user.id))
        page = client.get(f"/properties/{property_.id}/inspections/blank-form",
                          params={"layout": "contradictory", "extra_lines": 1}).text
        boxes = client.get(f"/properties/{property_.id}/inspections/blank-form", params={"layout": "other"}).text
    assert 'class="blank-items blank-contradictory"' in page and '<span class="paper-box" aria-hidden="true">' not in page
    assert "<th class=\"center\">Bailleur</th><th class=\"center\">Locataire</th><th class=\"center\">Constat final</th><th>Observations</th>" in page
    # The landlord's column holds the inventory's condition; the tenant's and the final one are empty.
    assert '<td>Canapé</td><td class="center">1</td>\n                <td class="center blank-landlord">Usage</td><td></td><td></td>' in page
    assert '<td class="center blank-landlord">HS</td><td></td><td></td>\n                <td class="blank-obs">Interrupteur cassé</td>' in page
    # The standard surfaces have no condition yet: the landlord writes it.
    assert '<td>Murs</td><td class="center"></td>\n                <td class="center blank-landlord"></td>' in page
    assert "ne rien écrire si vous êtes d’accord" in page and "Notes sur la pièce" in page
    assert "commissaire de justice" in page and "art. 3-2" in page and "commissaire de justice" not in boxes
    assert 'class="blank-items blank-contradictory"' not in boxes and '<span class="paper-box" aria-hidden="true">' in boxes
