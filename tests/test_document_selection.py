""""Select all" on the documents page: matching ids across pages."""

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient

from app.db import get_session
from app.models import Document, DocumentCategory
from app.routes import web
from app.services.documents import PAGE_SIZE, list_documents, matching_document_ids
from app.services.folders import create as create_folder
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user


def _setup(session):
    user = create_user(session, "Alice")
    property_ = create_property(
        session, user.id, parse_property_form({"kind": "apartment", "name": "Bien", "address": "Toulouse"}, user, session)
    )
    folder = create_folder(session, property_.id, "Banque")
    documents = []
    for index in range(PAGE_SIZE + 5):
        documents.append(Document(
            property_id=property_.id, folder_id=folder.id if index % 2 else None,
            display_name=f"Facture {index:02d}" if index < PAGE_SIZE else f"Bail {index}",
            original_name=f"doc{index}.pdf", sha256=f"{index:064d}", mime="application/pdf",
            size_bytes=1, category=DocumentCategory.OTHER, uploaded_by=user.id,
        ))
    session.add_all(documents)
    session.commit()
    return user, property_, folder, documents


def test_matching_ids_follow_the_filters(session):
    _user, property_, folder, documents = _setup(session)
    assert len(matching_document_ids(session, property_.id)) == PAGE_SIZE + 5
    facture_ids = matching_document_ids(session, property_.id, search="Facture", sort="name", page=3)
    assert facture_ids == sorted(item.id for item in documents if item.display_name.startswith("Facture"))
    in_folder = matching_document_ids(session, property_.id, folder_ids=[folder.id])
    assert in_folder == sorted(item.id for item in documents if item.folder_id == folder.id)


def test_unclassified_folder_lists_documents_without_folder(session):
    _user, property_, _folder, documents = _setup(session)
    listed, total = list_documents(session, property_.id, unclassified=True)
    expected = [item for item in documents if item.folder_id is None]
    assert total == len(expected) and all(item.folder_id is None for item in listed)


def test_documents_page_offers_select_all(session):
    user, property_, _folder, documents = _setup(session)
    app = FastAPI()
    app.include_router(web.router)
    app.mount("/static", StaticFiles(directory=str(web.APP_DIR / "static")), name="static")
    app.dependency_overrides[get_session] = lambda: (yield session)
    client = TestClient(app)
    client.cookies.set("current_user_id", str(user.id))

    page = client.get(f"/properties/{property_.id}/documents")
    assert 'data-select-all="document_ids"' in page.text
    assert f"Sélectionner les {PAGE_SIZE + 5} documents de la liste" in page.text
    extra = page.text.split('data-extra-ids="')[1].split('"')[0].split(",")
    assert len(extra) == 5  # the documents of page 2

    filtered = client.get(f"/properties/{property_.id}/documents?search=Bail")
    assert "data-select-all-banner" not in filtered.text  # one page only: the header box is enough
    assert 'data-select-all="document_ids"' in filtered.text
    filtered = client.get(f"/properties/{property_.id}/documents?search=Facture&sort=name")
    assert f"Sélectionner les {PAGE_SIZE} documents" not in filtered.text  # exactly one page
