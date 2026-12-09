from app.db import MIGRATIONS
import io
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from sqlalchemy import event
import pytest
from sqlmodel import select

from app.db import create_db_engine, get_session, initialize_database
from app.models import (
    Document,
    DocumentCategory,
    DocumentTag,
    Folder,
    Property,
    PropertyKind,
    Tag,
    User,
)
from app.routes import web
from app.services.folders import (
    apply_template,
    create,
    delete,
    get_tree,
    move,
    move_documents,
)
from app.services.documents import list_documents, upload_document
from app.services.library import resolve
from app.services.properties import create_property


def make_property(session, kind=PropertyKind.OTHER):
    property_ = Property(kind=kind, name="Bien", address="Toulouse")
    session.add(property_)
    session.commit()
    property_.library_dir = f"Bien-{property_.id}"
    session.add(property_)
    session.commit()
    session.refresh(property_)
    return property_


def make_document(session, property_, user, name="document.pdf"):
    document = Document(
        property_id=property_.id,
        display_name=name,
        original_name=name,
        sha256=(f"{name:0<64}")[:64],
        mime="application/pdf",
        size_bytes=10,
        category=DocumentCategory.OTHER,
        uploaded_by=user.id,
    )
    session.add(document)
    session.commit()
    session.refresh(document)
    return document


def test_folder_normalization_tree_counts_and_two_queries(session):
    property_ = make_property(session)
    user = User(name="Alice")
    session.add(user)
    session.commit()
    root = create(session, property_.id, "Été d’AG")
    child = create(session, property_.id, "Procès-verbaux", root.id)
    create(session, property_.id, "Archives")
    root_document = make_document(session, property_, user, "one.pdf")
    root_document.folder_id = root.id
    session.add(root_document)
    first = make_document(session, property_, user, "two.pdf")
    first.folder_id = child.id
    session.add(first)
    session.commit()

    with pytest.raises(ValueError, match="même nom"):
        create(session, property_.id, "ete d'AG")

    statements = []
    listener = lambda *_args: statements.append(1)
    event.listen(session.bind, "before_cursor_execute", listener)
    tree = get_tree(session, property_.id)
    event.remove(session.bind, "before_cursor_execute", listener)
    assert len(tree) == 2
    assert tree[0]["folder"].name == "Été d’AG"
    assert tree[0]["count"] == 2
    assert tree[0]["children"][0]["count"] == 1
    assert len(statements) == 2


def test_sensitive_toggle_route_marks_and_clears_the_flag(session, client_for):
    from app.models import MemberRole, PropertyMember

    property_ = make_property(session)
    user = User(name="Alice")
    session.add(user)
    session.commit()
    session.add(PropertyMember(user_id=user.id, property_id=property_.id, role=MemberRole.OWNER))
    session.commit()
    document = make_document(session, property_, user)
    client = client_for(user)
    url = f"/properties/{property_.id}/documents/{document.id}/sensitive"
    assert client.post(url, data={"is_sensitive": "true"}, follow_redirects=False).status_code == 303
    session.refresh(document)
    assert document.is_sensitive is True
    client.post(url, data={"is_sensitive": "false"}, follow_redirects=False)
    session.refresh(document)
    assert document.is_sensitive is False
    assert client.post(url, data={"is_sensitive": "maybe"}).status_code == 400


def test_move_applies_nearest_defaults_and_never_clears_sensitive(session):
    property_ = make_property(session)
    user = User(name="Alice")
    session.add(user)
    session.commit()
    protected = create(
        session, property_.id, "Financement",
        default_category=DocumentCategory.FINANCING,
        sensitive_default=True,
    )
    child = create(session, property_.id, "Relevés", protected.id)
    ordinary = create(session, property_.id, "Divers")
    document = make_document(session, property_, user)
    original_hash = document.sha256

    move_documents(session, [document.id], child.id)
    assert document.category == DocumentCategory.FINANCING
    assert document.is_sensitive is True
    move_documents(session, [document.id], ordinary.id)
    assert document.is_sensitive is True
    document.is_sensitive = False
    session.add(document)
    session.commit()
    move_documents(session, [document.id], child.id)
    assert document.is_sensitive is True
    assert document.sha256 == original_hash


def test_upload_and_move_keep_one_hash_stored_file(session, tmp_path):
    property_ = make_property(session)
    user = User(name="Alice")
    session.add(user)
    session.commit()
    folder = create(
        session, property_.id, "Financement",
        default_category=DocumentCategory.FINANCING,
        sensitive_default=True,
    )
    document, _message = upload_document(
        session,
        property_.id,
        user.id,
        "offre.pdf",
        io.BytesIO(b"%PDF-1.7\ncontent"),
        tmp_path,
        1024,
        folder_id=folder.id,
    )
    source_path = resolve(document.rel_path, tmp_path / "library")
    assert source_path.is_file()
    original_hash = document.sha256
    target = create(session, property_.id, "Archives")

    move_documents(session, [document.id], target.id, tmp_path / "library")
    assert document.sha256 == original_hash
    assert not source_path.exists()
    assert resolve(document.rel_path, tmp_path / "library").is_file()


def test_delete_moves_contents_without_deleting_documents(session):
    property_ = make_property(session)
    user = User(name="Alice")
    session.add(user)
    session.commit()
    parent = create(session, property_.id, "Parent")
    folder = create(session, property_.id, "À supprimer", parent.id)
    child = create(session, property_.id, "Enfant", folder.id)
    document = make_document(session, property_, user)
    document.folder_id = folder.id
    session.add(document)
    session.commit()

    with pytest.raises(ValueError, match="n’est pas vide"):
        delete(session, folder)
    delete(session, folder, move_contents=True)
    session.refresh(document)
    session.refresh(child)
    assert document.folder_id == parent.id
    assert child.parent_id == parent.id
    assert session.get(Document, document.id) is not None


def test_cycle_and_depth_are_rejected(session):
    property_ = make_property(session)
    a = create(session, property_.id, "A")
    b = create(session, property_.id, "B", a.id)
    c = create(session, property_.id, "C", b.id)
    d = create(session, property_.id, "D", c.id)
    with pytest.raises(ValueError, match="profondeur maximale"):
        create(session, property_.id, "E", d.id)
    with pytest.raises(ValueError, match="descendants"):
        move(session, a, d.id)


def test_apartment_template_is_applied_and_idempotent(session):
    property_ = make_property(session, PropertyKind.APARTMENT)
    assert apply_template(session, property_) == 19
    assert apply_template(session, property_) == 0
    folders = session.exec(select(Folder).where(Folder.property_id == property_.id)).all()
    sensitive = next(folder for folder in folders if folder.name == "Justificatifs personnels")
    assert sensitive.default_category == DocumentCategory.FINANCING
    assert sensitive.sensitive_default is True


def test_new_property_gets_template_and_tag_filters_use_and_logic(session):
    user = User(name="Alice")
    session.add(user)
    session.commit()
    property_ = create_property(
        session,
        user.id,
        {"kind": PropertyKind.APARTMENT, "name": "Bien", "address": "Toulouse"},
    )
    assert len(session.exec(select(Folder).where(Folder.property_id == property_.id)).all()) == 19
    first = make_document(session, property_, user, "first.pdf")
    second = make_document(session, property_, user, "second.pdf")
    avant_achat = Tag(name="Avant achat")
    notaire = Tag(name="Notaire")
    session.add_all((avant_achat, notaire))
    session.commit()
    session.add_all(
        (
            DocumentTag(document_id=first.id, tag_id=avant_achat.id),
            DocumentTag(document_id=first.id, tag_id=notaire.id),
            DocumentTag(document_id=second.id, tag_id=avant_achat.id),
        )
    )
    session.commit()

    documents, total = list_documents(
        session, property_.id, tags=["Avant achat", "Notaire"]
    )
    assert total == 1
    assert [document.id for document in documents] == [first.id]


def test_bulk_move_and_documents_page_query_count_is_constant(session, tmp_path):
    user = User(name="Alice")
    session.add(user)
    session.commit()
    property_ = create_property(
        session,
        user.id,
        {
            "kind": PropertyKind.APARTMENT,
            "name": "Bien",
            "address": "Toulouse",
        },
    )
    folders = session.exec(select(Folder).where(Folder.property_id == property_.id)).all()
    for index in range(20):
        create(session, property_.id, f"Extra {index}")
    destination = create(session, property_.id, "Destination")
    docs = [
        Document(
            property_id=property_.id,
            display_name=f"{index}.pdf",
            original_name=f"{index}.pdf",
            sha256=f"{index:064x}",
            mime="application/pdf",
            size_bytes=10,
            category=DocumentCategory.OTHER,
            uploaded_by=user.id,
        )
        for index in range(500)
    ]
    session.add_all(docs)
    session.commit()
    move_documents(session, [docs[0].id, docs[1].id], destination.id)
    assert all(session.get(Document, item.id).folder_id == destination.id for item in docs[:2])

    test_app = FastAPI()
    test_app.include_router(web.router)
    test_app.mount("/static", StaticFiles(directory=str(web.APP_DIR / "static")), name="static")

    def override_session():
        yield session

    test_app.dependency_overrides[get_session] = override_session
    query_count = []
    listener = lambda *_args: query_count.append(1)
    event.listen(session.bind, "before_cursor_execute", listener)
    with TestClient(test_app) as client:
        client.cookies.set("current_user_id", str(user.id))
        response = client.get(f"/properties/{property_.id}/documents")
        event.remove(session.bind, "before_cursor_execute", listener)
        for document in session.exec(select(Document).order_by(Document.id).offset(20)).all():
            session.delete(document)
        session.commit()
        small_query_count = []
        small_listener = lambda *_args: small_query_count.append(1)
        event.listen(session.bind, "before_cursor_execute", small_listener)
        small_response = client.get(f"/properties/{property_.id}/documents")
        event.remove(session.bind, "before_cursor_execute", small_listener)
    assert response.status_code == 200
    assert small_response.status_code == 200
    assert "Documents" in response.text
    # One extra query when the list has several pages: the ids of every
    # matching document, for "select all".
    assert len(small_query_count) == 15  # 12 + the viewer’s role (sharing) + the Gmail address + the sidebar’s properties
    assert len(query_count) == len(small_query_count) + 1
    print(
        "Documents page SQL queries: "
        f"{len(query_count)} with 500 documents and {len(folders) + 21} folders; "
        f"{len(small_query_count)} with 20 documents"
    )


def test_user_version_migration_adds_folder_contact_and_inventory_columns(tmp_path):
    engine = create_db_engine(str(tmp_path / "legacy.sqlite3"))
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE documents (id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql(
            "CREATE TABLE properties (id INTEGER PRIMARY KEY, name TEXT, library_dir TEXT)"
        )
        connection.exec_driver_sql("CREATE TABLE tenants (id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql(
            "CREATE TABLE loan_applications (id INTEGER PRIMARY KEY)"
        )
    initialize_database(engine)
    initialize_database(engine)
    with engine.connect() as connection:
        columns = {
            row[1] for row in connection.exec_driver_sql("PRAGMA table_info(documents)")
        }
        tenant_columns = {
            row[1] for row in connection.exec_driver_sql("PRAGMA table_info(tenants)")
        }
        application_columns = {
            row[1]
            for row in connection.exec_driver_sql(
                "PRAGMA table_info(loan_applications)"
            )
        }
        property_columns = {
            row[1] for row in connection.exec_driver_sql("PRAGMA table_info(properties)")
        }
        version = connection.exec_driver_sql("PRAGMA user_version").scalar_one()
    engine.dispose()
    assert {"folder_id", "is_sensitive"}.issubset(columns)
    assert "contact_id" in tenant_columns
    assert "bank_contact_id" in application_columns
    assert "is_furnished" in property_columns
    assert version == MIGRATIONS[-1][0]
    with engine.connect() as connection:
        tables = {
            row[0]
            for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert {"listings", "listing_photos", "listing_publications"}.issubset(tables)


def test_actions_on_a_document_go_back_to_the_list_with_its_search(session, client_for):
    """Moving, marking, a bulk action or a folder change go back to the list as it was searched,
    given by the page in « next »; any other address is ignored (DOC-044)."""
    from app.models import MemberRole, PropertyMember

    property_ = make_property(session)
    user = User(name="Alice")
    session.add(user)
    session.commit()
    session.add(PropertyMember(user_id=user.id, property_id=property_.id, role=MemberRole.OWNER))
    session.commit()
    document = make_document(session, property_, user)
    client = client_for(user)
    base = f"/properties/{property_.id}"
    listed = f"{base}/documents?search=facture&tag=eau"
    response = client.post(f"{base}/documents/{document.id}/sensitive",
                           data={"is_sensitive": "true", "next": listed}, follow_redirects=False)
    assert response.headers["location"] == listed
    response = client.post(f"{base}/documents/{document.id}/move",
                           data={"folder_id": "", "next": f"{base}/invoices?year=2026"}, follow_redirects=False)
    assert response.headers["location"] == f"{base}/invoices?year=2026"
    response = client.post(f"{base}/documents/bulk", data={
        "document_ids": [str(document.id)], "action": "not_sensitive", "next": "/documents?search=eau"},
        follow_redirects=False)
    assert response.headers["location"] == "/documents?search=eau"
    response = client.post(f"{base}/folders/create", data={"name": "Eau", "next": listed}, follow_redirects=False)
    assert response.headers["location"] == listed
    for elsewhere in ("https://example.test/documents", "//example.test/documents", "/properties/999/documents",
                      f"{base}/photos", "/settings"):
        response = client.post(f"{base}/documents/{document.id}/sensitive",
                               data={"is_sensitive": "false", "next": elsewhere}, follow_redirects=False)
        assert response.headers["location"] == f"{base}/documents", elsewhere
    preview = Path(web.__file__).parent.parent / "templates" / "document_preview.html"
    assert "data-doc-back" in preview.read_text(encoding="utf-8")
