"""Merging two properties: data, files on disk and conflicts."""

import hashlib
from dataclasses import replace
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from sqlmodel import select

from app.db import get_session
from app.models import (
    ActivityLog,
    Contact,
    ContactKind,
    ContactProperty,
    ContactRole,
    Document,
    DocumentCategory,
    Event,
    EventKind,
    Folder,
    InventoryCategory,
    InventoryCondition,
    InventoryItem,
    InventoryRoom,
    KeyInfo,
    MemberRole,
    Property,
    PropertyKind,
    PropertyMember,
    Tenant,
    User,
)
from app.routes import property_merge, web
from app.services import library, merge
from app.services.folders import create as create_folder
from app.services.text import normalize


@pytest.fixture
def root(tmp_path, monkeypatch):
    library_root = tmp_path / "library"
    library_root.mkdir()
    monkeypatch.setattr(library, "settings", replace(library.settings, library_dir=library_root))
    return library_root


def _user(session, name):
    user = User(name=name)
    session.add(user)
    session.commit()
    return user


def _property(session, owner, name, library_dir, **values):
    property_ = Property(kind=PropertyKind.APARTMENT, name=name, library_dir=library_dir,
                         address=values.pop("address", f"{name}, Toulouse"), **values)
    session.add(property_)
    session.flush()
    session.add(PropertyMember(user_id=owner.id, property_id=property_.id, role=MemberRole.OWNER))
    session.commit()
    return property_


def _document(session, user, property_, root, rel_path, content, folder=None):
    path = root / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    stat = path.stat()
    document = Document(
        property_id=property_.id, folder_id=folder.id if folder else None, display_name=path.name,
        original_name=path.name, sha256=hashlib.sha256(content).hexdigest(), rel_path=rel_path,
        file_status="ok", mime="application/pdf", size_bytes=stat.st_size, mtime_ns=stat.st_mtime_ns,
        category=DocumentCategory.OTHER, uploaded_by=user.id,
    )
    session.add(document)
    session.commit()
    return document


def _scenario(session, root):
    alice = _user(session, "Alice")
    bob = _user(session, "Bob")
    keep = _property(session, alice, "Appart", "Appart", lot="12", surface_m2=45.0, notes="Côté cour")
    drop = _property(session, alice, "Appart (doublon)", "Appart doublon", address="12 rue des Lilas",
                     floor="3e", notes="Digicode 1234")
    session.add(PropertyMember(user_id=bob.id, property_id=drop.id, role=MemberRole.VIEWER))
    lot = _property(session, alice, "Cave", "Cave", parent_id=drop.id)
    lot.kind = PropertyKind.CELLAR

    bills_keep = create_folder(session, keep.id, "Factures")
    bills_drop = create_folder(session, drop.id, "factures")  # same name, other case
    water = create_folder(session, drop.id, "Eau", parent_id=bills_drop.id)
    lease = create_folder(session, drop.id, "Bail")

    _document(session, alice, keep, root, "Appart/Factures/edf.pdf", b"keep-edf")
    _document(session, alice, drop, root, "Appart doublon/factures/edf.pdf", b"drop-edf", bills_drop)
    _document(session, alice, drop, root, "Appart doublon/factures/Eau/veolia.pdf", b"veolia", water)
    _document(session, alice, drop, root, "Appart doublon/Bail/bail.pdf", b"keep-edf", lease)  # same content
    (root / "Appart doublon" / "notes perso.txt").write_text("hors appli", encoding="utf-8")

    contact = Contact(display_name="Syndic", kind=ContactKind.ORGANIZATION)
    session.add(contact)
    session.flush()
    session.add_all([
        ContactProperty(contact_id=contact.id, property_id=keep.id, role=ContactRole.SYNDIC),
        ContactProperty(contact_id=contact.id, property_id=drop.id, role=ContactRole.SYNDIC),
        KeyInfo(property_id=keep.id, label="Digicode", value="1234"),
        KeyInfo(property_id=drop.id, label="digicode", value="1234"),
        KeyInfo(property_id=drop.id, label="Wifi", value="box"),
        InventoryRoom(property_id=keep.id, name="Salon", name_norm=normalize("Salon")),
        InventoryRoom(property_id=drop.id, name="salon", name_norm=normalize("salon")),
        Tenant(property_id=drop.id, name="Martin", rent_cents=50000, charges_cents=5000,
               deposit_cents=0, lease_start=date(2025, 1, 1)),
        Event(property_id=drop.id, kind=EventKind.OTHER, title="Visite", date=date(2026, 1, 1)),
    ])
    session.commit()
    drop_room = session.exec(select(InventoryRoom).where(InventoryRoom.property_id == drop.id)).one()
    return alice, bob, keep, drop, lot, drop_room


def test_preview_lists_conflicts_and_duplicates(session, root):
    _alice, _bob, keep, drop, lot, _room = _scenario(session, root)
    data = merge.preview(session, keep, drop)
    conflicts = {item["field"]: item for item in data["conflicts"]}
    assert conflicts["name"]["default"] == "target"
    assert conflicts["floor"]["default"] == "source"  # empty on the kept property
    assert conflicts["notes"]["default"] == "both"
    assert "lot" not in conflicts  # empty on the merged one: nothing to choose
    assert data["merged_folders"] == ["factures"]
    assert data["merged_rooms"] == ["salon"]
    assert data["duplicate_count"] == 1
    assert data["new_access"] == ["Bob"]
    assert [item.name for item in data["attached_lots"]] == ["Cave"]
    counts = {item["label"]: item["count"] for item in data["counts"]}
    assert counts["documents"] == 3 and counts["locataires et baux"] == 1


def test_merge_moves_everything_and_resolves_conflicts(session, root):
    alice, bob, keep, drop, lot, drop_room = _scenario(session, root)
    session.add(InventoryItem(property_id=drop.id, room_id=drop_room.id, label="Canapé", label_norm="canape",
                              category=InventoryCategory.FURNITURE, condition=InventoryCondition.GOOD))
    session.commit()
    drop_id = drop.id

    summary = merge.merge_properties(session, keep, drop, alice.id,
                                     {"name": "target", "floor": "source", "notes": "both"})

    assert session.get(Property, drop_id) is None
    assert keep.floor == "3e" and keep.lot == "12" and keep.name == "Appart"
    assert "Côté cour" in keep.notes and "Digicode 1234" in keep.notes
    assert session.get(Property, lot.id).parent_id == keep.id

    # Folders: "factures" merged into "Factures", the rest moved under the kept property.
    folders = session.exec(select(Folder).where(Folder.property_id == keep.id)).all()
    names = sorted(item.name for item in folders)
    assert "factures" not in names and {"Factures", "Eau", "Bail"} <= set(names)
    factures = next(item for item in folders if item.name == "Factures")
    assert next(item for item in folders if item.name == "Eau").parent_id == factures.id

    # Files: moved on disk, name clash renamed, untracked file moved too, old folder gone.
    documents = session.exec(select(Document).where(Document.property_id == keep.id)).all()
    paths = sorted(item.rel_path for item in documents)
    assert paths == ["Appart/Bail/bail.pdf", "Appart/Factures/Eau/veolia.pdf",
                     "Appart/Factures/edf (2).pdf", "Appart/Factures/edf.pdf"]
    for document in documents:
        assert (root / document.rel_path).is_file()
    assert (root / "Appart/Factures/edf (2).pdf").read_bytes() == b"drop-edf"
    assert (root / "Appart/notes perso.txt").is_file()
    assert not (root / "Appart doublon").exists()
    assert summary["renamed"] == 1 and summary["files"] == 4

    # Duplicates removed, everything else re-attached.
    assert len(session.exec(select(ContactProperty).where(ContactProperty.property_id == keep.id)).all()) == 1
    infos = session.exec(select(KeyInfo).where(KeyInfo.property_id == keep.id)).all()
    assert sorted(item.label for item in infos) == ["Digicode", "Wifi"]
    rooms = session.exec(select(InventoryRoom).where(InventoryRoom.property_id == keep.id)).all()
    assert [item.name for item in rooms] == ["Salon"]
    assert session.exec(select(InventoryItem)).one().room_id == rooms[0].id
    assert session.exec(select(Tenant)).one().property_id == keep.id
    assert session.exec(select(Event)).one().property_id == keep.id
    members = {item.user_id: item.role for item in session.exec(
        select(PropertyMember).where(PropertyMember.property_id == keep.id))}
    assert members == {alice.id: MemberRole.OWNER, bob.id: MemberRole.VIEWER}


def test_failed_merge_puts_files_back(session, root, monkeypatch):
    alice, _bob, keep, drop, _lot, _room = _scenario(session, root)
    original = merge._property_tables

    def broken():
        raise RuntimeError("boom")

    monkeypatch.setattr(merge, "_property_tables", broken)
    with pytest.raises(RuntimeError):
        merge.merge_properties(session, keep, drop, alice.id)
    monkeypatch.setattr(merge, "_property_tables", original)
    session.expire_all()
    assert session.get(Property, drop.id) is not None
    assert (root / "Appart doublon/factures/edf.pdf").read_bytes() == b"drop-edf"
    assert (root / "Appart doublon/notes perso.txt").is_file()
    assert not (root / "Appart/Factures/edf (2).pdf").exists()
    assert session.exec(select(Document).where(Document.property_id == drop.id)).all()


def test_same_property_is_refused(session, root):
    alice = _user(session, "Alice")
    home = _property(session, alice, "Appart", "Appart")
    with pytest.raises(ValueError):
        merge.merge_properties(session, home, home, alice.id)


@pytest.fixture
def client(session):
    test_app = FastAPI()
    test_app.include_router(web.router)
    test_app.include_router(property_merge.router)
    test_app.mount("/static", StaticFiles(directory=str(web.APP_DIR / "static")), name="static")

    def override_session():
        yield session

    test_app.dependency_overrides[get_session] = override_session
    with TestClient(test_app) as test_client:
        yield test_client


def test_merge_routes(session, root, client):
    alice, bob, keep, drop, _lot, _room = _scenario(session, root)
    client.cookies.set("current_user_id", str(alice.id))
    page = client.get(f"/properties/{keep.id}/merge")
    assert page.status_code == 200 and "Appart (doublon)" in page.text
    page = client.get(f"/properties/{keep.id}/merge?with={drop.id}")
    assert "Fiche du bien" in page.text and "Garder les deux" in page.text and "Bob" in page.text
    # Keep the other one instead.
    page = client.get(f"/properties/{keep.id}/merge?with={drop.id}&keep={drop.id}")
    assert "Fusionner dans « Appart (doublon) »" in page.text

    assert client.post(f"/properties/{keep.id}/merge", data={"with": drop.id}).status_code == 400  # not confirmed
    assert client.post(f"/properties/{keep.id}/merge", data={"with": keep.id, "confirmed": "1"}).status_code == 400

    # A viewer cannot merge.
    client.cookies.set("current_user_id", str(bob.id))
    assert client.get(f"/properties/{drop.id}/merge").status_code == 403
    assert client.post(f"/properties/{keep.id}/merge", data={"with": drop.id, "confirmed": "1"}).status_code == 404

    client.cookies.set("current_user_id", str(alice.id))
    response = client.post(f"/properties/{keep.id}/merge",
                           data={"with": drop.id, "keep": keep.id, "confirmed": "1", "choice_name": "source"},
                           follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == f"/properties/{keep.id}?merged=1"
    session.expire_all()
    assert session.get(Property, drop.id) is None
    assert session.get(Property, keep.id).name == "Appart (doublon)"
    log = session.exec(select(ActivityLog).where(ActivityLog.action == "property_merge")).one()
    assert log.property_id == keep.id and "fusionné" in log.label
