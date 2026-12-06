"""Progressive Web App: manifest, service worker, offline page, share target."""

import json
from dataclasses import replace
from datetime import date
from io import BytesIO

import pytest
from fastapi import FastAPI
from PIL import Image
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from sqlmodel import select

from app.db import get_session
from app.models import Document, Task
from app.routes import pwa as pwa_routes
from app.routes import web
from app.services import folders as folder_svc
from app.services import pwa
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user

STATIC = web.APP_DIR / "static"


def _property(session, user, name):
    return create_property(session, user.id, parse_property_form(
        {"kind": "apartment", "name": name, "address": f"{name}, Toulouse"}, user, session))


def _png():
    buffer = BytesIO()
    Image.new("RGB", (8, 8), "green").save(buffer, "PNG")
    return buffer.getvalue()


@pytest.fixture
def client(session, tmp_path, monkeypatch):
    monkeypatch.setattr(pwa_routes, "settings", replace(
        pwa_routes.settings, data_dir=tmp_path / "data", library_dir=None))
    app = FastAPI()
    app.include_router(web.router)
    app.include_router(pwa_routes.router)
    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")
    app.dependency_overrides[get_session] = lambda: (yield session)
    return TestClient(app)


def test_manifest_is_installable_and_every_file_exists(client):
    response = client.get("/manifest.webmanifest")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/manifest+json")
    data = response.json()
    assert data["id"] == "/" and data["scope"] == "/" and data["start_url"].startswith("/")
    assert data["display"] == "standalone" and data["lang"] == "fr"
    sizes = {icon["sizes"] for icon in data["icons"] if icon["purpose"] == "any"}
    assert {"192x192", "512x512"} <= sizes
    assert any(icon["purpose"] == "maskable" for icon in data["icons"])
    assert {shot["form_factor"] for shot in data["screenshots"]} == {"wide", "narrow"}
    images = [icon["src"] for icon in data["icons"]] + [shot["src"] for shot in data["screenshots"]]
    images += [icon["src"] for item in data["shortcuts"] for icon in item["icons"]]
    for src in images:
        assert (STATIC / src.removeprefix("/static/")).is_file(), src
    # Shared files and "Open with" both land on the import page.
    assert data["share_target"]["action"] == "/share-target"
    assert data["share_target"]["enctype"] == "multipart/form-data"
    assert "application/pdf" in data["file_handlers"][0]["accept"]
    assert ".pdf" in data["file_handlers"][0]["accept"]["application/pdf"]


def test_service_worker_is_served_from_the_root_with_its_version(client):
    response = client.get("/sw.js")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/javascript")
    assert response.headers["service-worker-allowed"] == "/"
    assert response.headers["cache-control"] == "no-cache"
    source = response.text
    assert "__VERSION__" not in source and "__PRECACHE__" not in source
    version = web.templates.env.globals["asset_version"]
    assert f'"/static/css/app.css?v={version}"' in source
    assert '"/offline"' in source


def test_asset_version_changes_with_the_shell_files(tmp_path, monkeypatch):
    for name in pwa.VERSIONED:
        target = tmp_path / name.removeprefix("/static/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("a", encoding="utf-8")
    monkeypatch.setattr(pwa, "STATIC_DIR", tmp_path)
    before = pwa.asset_version()
    (tmp_path / "css" / "app.css").write_text("b", encoding="utf-8")
    assert pwa.asset_version() != before


def test_offline_page_needs_no_user(client):
    response = client.get("/offline")
    assert response.status_code == 200
    assert "hors connexion" in response.text
    assert "Réessayer" in response.text


def test_pages_link_the_manifest_and_the_install_button(session, client):
    user = create_user(session, "Alice")
    client.cookies.set("current_user_id", str(user.id))
    page = client.get("/").text
    assert '<link rel="manifest" href="/manifest.webmanifest">' in page
    assert 'name="theme-color"' in page
    assert "js/pwa.js" in page
    assert "data-pwa-install" in page
    assert f'data-user-id="{user.id}"' in page


def test_badge_counts_overdue_items_of_the_current_user(session, client):
    alice = create_user(session, "Alice")
    bob = create_user(session, "Bob")
    home = _property(session, alice, "Appart")
    session.add(Task(property_id=home.id, title="Changer le joint", due_date=date(2020, 1, 1)))
    session.add(Task(property_id=home.id, title="Plus tard", due_date=date(2099, 1, 1)))
    session.commit()
    assert client.get("/pwa/badge").json() == {"count": 0}
    client.cookies.set("current_user_id", str(alice.id))
    assert client.get("/pwa/badge").json() == {"count": 1}
    client.cookies.set("current_user_id", str(bob.id))
    assert client.get("/pwa/badge").json() == {"count": 0}


def test_share_page_lists_properties_and_folders(session, client):
    user = create_user(session, "Alice")
    home = _property(session, user, "Appart")
    parent = folder_svc.create(session, home.id, "Factures")
    folder_svc.create(session, home.id, "2026", parent_id=parent.id)
    client.cookies.set("current_user_id", str(user.id))
    page = client.get("/share").text
    assert 'id="share-form"' in page
    assert "Appart" in page
    data = page.split('id="share-folders">', 1)[1].split("</script>", 1)[0]
    paths = [item["path"] for item in json.loads(data)[str(home.id)]]
    assert {"Factures", "Factures › 2026"} <= set(paths) and paths == sorted(paths, key=str.casefold)
    assert "js/share.js" in page
    assert "ouvrez l’application" in client.get("/share?error=worker").text


def test_share_target_without_worker_redirects_to_the_share_page(client):
    response = client.post("/share-target", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/share?error=worker"


def test_shared_files_are_stored_in_the_chosen_folder(session, client):
    user = create_user(session, "Alice")
    home = _property(session, user, "Appart")
    folder = folder_svc.create(session, home.id, "Factures")
    client.cookies.set("current_user_id", str(user.id))
    response = client.post("/share/upload", data={"property_id": str(home.id), "folder_id": str(folder.id)},
                           files=[("files", ("facture.pdf", b"%PDF-1.7\nfacture", "application/pdf")),
                                  ("files", ("photo.png", _png(), "image/png"))])
    assert response.status_code == 200
    result = response.json()
    assert result["ok"] is True and result["added"] == 2, result
    assert result["redirect"] == f"/properties/{home.id}/documents?folder={folder.id}"
    documents = session.exec(select(Document).where(Document.property_id == home.id)).all()
    assert sorted(item.original_name for item in documents) == ["facture.pdf", "photo.png"]
    assert {item.folder_id for item in documents} == {folder.id}


def test_share_upload_rejects_bad_input_and_other_users_properties(session, client):
    alice = create_user(session, "Alice")
    bob = create_user(session, "Bob")
    home = _property(session, alice, "Appart")
    other = _property(session, bob, "Maison de Bob")
    bob_folder = folder_svc.create(session, other.id, "Privé")
    client.cookies.set("current_user_id", str(alice.id))
    pdf = [("files", ("a.pdf", b"%PDF-1.7\na", "application/pdf"))]

    missing = client.post("/share/upload", data={"property_id": ""}, files=pdf)
    assert missing.status_code == 400 and missing.json()["ok"] is False
    assert client.post("/share/upload", data={"property_id": str(other.id)}, files=pdf).status_code in (403, 404)
    wrong_folder = client.post("/share/upload", data={"property_id": str(home.id), "folder_id": str(bob_folder.id)},
                               files=pdf)
    assert wrong_folder.status_code == 400 and wrong_folder.json()["errors"] == ["Dossier invalide."]
    empty = client.post("/share/upload", data={"property_id": str(home.id)})
    assert empty.status_code == 400 and empty.json()["errors"] == ["Aucun fichier reçu."]
    bad_type = client.post("/share/upload", data={"property_id": str(home.id)},
                           files=[("files", ("script.exe", b"MZ\x90\x00", "application/octet-stream"))])
    assert bad_type.json()["ok"] is False and bad_type.json()["added"] == 0
    assert session.exec(select(Document)).all() == []


def test_folder_choices_use_one_query_per_call(session, database_engine):
    from sqlalchemy import event

    user = create_user(session, "Alice")
    homes = [_property(session, user, f"Bien {index}") for index in range(3)]
    for home in homes:
        folder_svc.create(session, home.id, "Factures")
    ids = [home.id for home in homes]
    session.expire_all()
    homes = [session.get(type(homes[0]), item) for item in ids]
    statements = []
    listener = lambda *args: statements.append(args[2])  # noqa: E731
    event.listen(database_engine, "before_cursor_execute", listener)
    try:
        choices = pwa.folder_choices(session, homes)
    finally:
        event.remove(database_engine, "before_cursor_execute", listener)
    assert len(statements) == 1
    assert all(any(item["path"] == "Factures" for item in choices[home_id]) for home_id in ids)


def test_uploads_are_spooled_in_the_app_temp_dir_and_stale_files_removed(tmp_path, monkeypatch):
    import os
    import tempfile

    from app.services.tempfiles import STALE_AFTER_SEC, use_temp_dir

    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)
    target = tmp_path / "tmp"
    target.mkdir()
    old = target / "tmpold"
    old.write_bytes(b"x")
    fresh = target / "tmpfresh"
    fresh.write_bytes(b"x")
    now = old.stat().st_mtime + STALE_AFTER_SEC + 10
    os.utime(fresh, (now, now))
    assert use_temp_dir(target, now=now) == 1
    assert not old.exists() and fresh.exists()
    with tempfile.NamedTemporaryFile() as spooled:
        assert os.path.dirname(spooled.name) == str(target)


def test_config_names_the_setting_that_is_out_of_range(tmp_path, monkeypatch):
    from app.config import load_settings

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MAIL_ATTACHMENT_MAX_MB", "20000")
    with pytest.raises(ValueError, match="MAIL_ATTACHMENT_MAX_MB must be between 1 and 200.*APP_MAX_UPLOAD_SIZE_MB"):
        load_settings()
    monkeypatch.setenv("MAIL_ATTACHMENT_MAX_MB", "25")
    monkeypatch.setenv("APP_TMP_DIR", str(tmp_path / "data" / "library" / "tmp"))
    with pytest.raises(ValueError, match="APP_TMP_DIR"):
        load_settings()
    monkeypatch.setenv("APP_TMP_DIR", str(tmp_path / "spool"))
    settings = load_settings()
    assert settings.tmp_path == tmp_path / "spool" and settings.tmp_path.is_dir()
    monkeypatch.delenv("APP_TMP_DIR")
    assert load_settings().tmp_path == (tmp_path / "data").resolve() / "tmp"
