import io
from datetime import datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient
from fastapi.staticfiles import StaticFiles
from PIL import Image
import pytest
from sqlmodel import select

from app.config import Settings
from app.db import get_session
from app.models import Photo
from app.routes import web
from app.services.documents import upload_document
from app.services.photos import (
    ROOMS,
    delete_photo,
    photo_derivative_path,
    set_cover_photo,
    update_photo,
    upload_photo,
)
from app.services import library
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user


def create_property_for(session, user, name):
    values = parse_property_form(
        {"kind": "apartment", "name": name, "address": f"{name}, Toulouse"},
        user,
        session,
    )
    return create_property(session, user.id, values)


def make_jpeg(width=80, height=40, orientation=None, taken_at=None):
    exif = Image.Exif()
    if orientation is not None:
        exif[274] = orientation
    if taken_at is not None:
        exif[36867] = taken_at
    content = io.BytesIO()
    Image.new("RGB", (width, height), "red").save(
        content, format="JPEG", exif=exif
    )
    return content.getvalue()


def test_photo_upload_reads_exif_orients_and_preserves_original(session, tmp_path):
    user = create_user(session, "Alice")
    property_ = create_property_for(session, user, "Bien")
    data_dir = tmp_path / "data"
    original = make_jpeg(
        orientation=6,
        taken_at="2025:04:03 12:34:56",
    )
    photo, message = upload_photo(
        session,
        property_.id,
        user.id,
        "photo.jpg",
        io.BytesIO(original),
        data_dir,
        1024 * 1024,
        room="kitchen",
    )

    assert message == "photo.jpg ajouté"
    assert photo.taken_at == datetime(2025, 4, 3, 12, 34, 56)
    assert (photo.width, photo.height) == (40, 80)
    assert photo.is_cover
    assert library.resolve(photo.rel_path, data_dir / "library").read_bytes() == original
    with Image.open(photo_derivative_path(data_dir, photo.sha256, "display")) as image:
        assert image.size == (40, 80)
        assert image.format == "JPEG"
    with Image.open(photo_derivative_path(data_dir, photo.sha256, "thumb")) as image:
        assert image.size == (40, 80)


def test_photo_derivatives_are_bounded_and_non_images_are_rejected(session, tmp_path):
    user = create_user(session, "Alice")
    property_ = create_property_for(session, user, "Bien")
    data_dir = tmp_path / "data"
    photo, _ = upload_photo(
        session,
        property_.id,
        user.id,
        "large.jpg",
        io.BytesIO(make_jpeg(2000, 1000)),
        data_dir,
        1024 * 1024,
    )

    with Image.open(photo_derivative_path(data_dir, photo.sha256, "display")) as image:
        assert image.size == (1600, 800)
    with Image.open(photo_derivative_path(data_dir, photo.sha256, "thumb")) as image:
        assert image.size == (320, 160)
    with pytest.raises(ValueError, match="Seules les images"):
        upload_photo(
            session,
            property_.id,
            user.id,
            "document.pdf",
            io.BytesIO(b"%PDF-1.7\n"),
            data_dir,
            1024 * 1024,
        )


def test_photo_room_caption_and_cover_updates(session, tmp_path):
    user = create_user(session, "Alice")
    property_ = create_property_for(session, user, "Bien")
    data_dir = tmp_path / "data"
    first, _ = upload_photo(
        session, property_.id, user.id, "first.jpg",
        io.BytesIO(make_jpeg()), data_dir, 1024 * 1024,
    )
    second, _ = upload_photo(
        session, property_.id, user.id, "second.jpg",
        io.BytesIO(make_jpeg(90, 45)), data_dir, 1024 * 1024,
    )
    update_photo(
        session,
        second,
        "bathroom",
        " Salle de bains ",
        library_root=data_dir / "library",
    )
    set_cover_photo(session, property_.id, second.id)

    assert first.is_cover is False
    assert second.is_cover is True
    assert second.room == "bathroom"
    assert second.caption == "Salle de bains"
    assert len(ROOMS) == 9


def test_shared_photo_hashes_have_independent_originals_and_shared_derivatives(
    session, tmp_path
):
    user = create_user(session, "Alice")
    first_property = create_property_for(session, user, "Bien 1")
    second_property = create_property_for(session, user, "Bien 2")
    data_dir = tmp_path / "data"
    original = make_jpeg()
    first, _ = upload_photo(
        session, first_property.id, user.id, "first.jpg",
        io.BytesIO(original), data_dir, 1024 * 1024,
    )
    second, _ = upload_photo(
        session, second_property.id, user.id, "shared.jpg",
        io.BytesIO(original), data_dir, 1024 * 1024,
    )
    stored = library.resolve(first.rel_path, data_dir / "library")
    thumbnail = photo_derivative_path(data_dir, first.sha256, "thumb")
    display = photo_derivative_path(data_dir, first.sha256, "display")

    delete_photo(session, first, data_dir)
    assert not stored.exists()
    assert (data_dir / first.trash_rel_path).is_file()
    assert thumbnail.is_file()
    assert display.is_file()
    delete_photo(session, second, data_dir)
    assert (data_dir / second.trash_rel_path).is_file()
    assert thumbnail.is_file()
    assert display.is_file()


def test_document_and_photo_share_original_storage(session, tmp_path):
    user = create_user(session, "Alice")
    property_ = create_property_for(session, user, "Bien")
    data_dir = tmp_path / "data"
    original = make_jpeg()
    document, _ = upload_document(
        session, property_.id, user.id, "photo.jpg", io.BytesIO(original),
        data_dir, 1024 * 1024,
    )
    photo, _ = upload_photo(
        session, property_.id, user.id, "photo.jpg", io.BytesIO(original),
        data_dir, 1024 * 1024,
    )
    stored = library.resolve(photo.rel_path, data_dir / "library")

    from app.services.documents import delete_document

    delete_document(session, document, data_dir)
    assert stored.is_file()
    delete_photo(session, photo, data_dir)
    assert (data_dir / photo.trash_rel_path).is_file()


def test_photo_routes_upload_view_and_dashboard_cover(session, tmp_path, monkeypatch):
    user = create_user(session, "Alice")
    property_ = create_property_for(session, user, "Bien")
    data_dir = tmp_path / "data"
    monkeypatch.setattr(
        web,
        "settings",
        Settings(
            data_dir=data_dir,
            host="127.0.0.1",
            port=8000,
            max_upload_size_bytes=1024 * 1024,
        ),
    )
    test_app = FastAPI()
    test_app.include_router(web.router)
    test_app.mount(
        "/static",
        StaticFiles(directory=str(web.APP_DIR / "static")),
        name="static",
    )

    def override_session():
        yield session

    test_app.dependency_overrides[get_session] = override_session

    original = make_jpeg()
    with TestClient(test_app, follow_redirects=False) as client:
        client.cookies.set("current_user_id", str(user.id))
        page = client.get(f"/properties/{property_.id}/photos")
        assert page.status_code == 200
        assert 'capture multiple' in page.text

        upload_response = client.post(
            f"/properties/{property_.id}/photos/upload",
            data={"room": "living_room", "caption": "Salon"},
            files=[("files", ("photo.jpg", original, "image/jpeg"))],
        )
        assert upload_response.status_code == 200
        photo = session.exec(select(Photo)).one()
        assert "thumbnail" in upload_response.text
        assert photo_derivative_path(data_dir, photo.sha256, "display").name not in upload_response.text

        thumb_response = client.get(
            f"/properties/{property_.id}/photos/{photo.id}/thumbnail"
        )
        assert thumb_response.status_code == 200
        assert thumb_response.headers["content-type"] == "image/jpeg"
        display_response = client.get(
            f"/properties/{property_.id}/photos/{photo.id}/display"
        )
        assert display_response.status_code == 200
        download_response = client.get(
            f"/properties/{property_.id}/photos/{photo.id}/download"
        )
        assert download_response.content == original

        dashboard = client.get("/")
        assert f"/photos/{photo.id}/thumbnail" in dashboard.text
        second, _ = upload_photo(
            session, property_.id, user.id, "second.jpg",
            io.BytesIO(make_jpeg(90, 45)), data_dir, 1024 * 1024,
        )
        cover_response = client.post(
            f"/properties/{property_.id}/photos/{second.id}/cover"
        )
        assert cover_response.status_code == 303
        assert session.get(Photo, photo.id).is_cover is False
        assert session.get(Photo, second.id).is_cover is True
