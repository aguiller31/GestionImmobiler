import io
import zipfile

from fastapi import FastAPI
from fastapi.testclient import TestClient
from fastapi.staticfiles import StaticFiles
from PIL import Image
from sqlmodel import select

from app.config import Settings
from app.db import get_session
from app.models import Document, DocumentCategory
from app.routes import web
from app.services.documents import (
    create_zip,
    delete_document,
    invoices_by_year,
    list_document_tags,
    list_documents,
    safe_display_name,
    update_document,
    upload_document,
)
from app.services import library
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user


def create_property_for(session, user, name):
    values = parse_property_form(
        {
            "kind": "apartment",
            "name": name,
            "address": f"{name}, Toulouse",
        },
        user,
        session,
    )
    return create_property(session, user.id, values)


def upload(session, property_, user, data_dir, filename, content=b"%PDF-1.7\nsample"):
    return upload_document(
        session,
        property_.id,
        user.id,
        filename,
        io.BytesIO(content),
        data_dir,
        100 * 1024 * 1024,
    )


def test_streamed_upload_hashes_and_never_uses_user_filename_as_path(session, tmp_path):
    user = create_user(session, "Alice")
    property_ = create_property_for(session, user, "Bien")
    data_dir = tmp_path / "data"
    original = "école d'été .pdf.pdf"
    document, message = upload(
        session,
        property_,
        user,
        data_dir=data_dir,
        filename=f"..\\dossier\\{original}",
    )

    assert document.display_name == original
    assert message == f"{original} ajouté"
    stored_path = library.resolve(document.rel_path, data_dir / "library")
    assert stored_path.name == original
    assert stored_path == data_dir / "library" / property_.library_dir / "_Non classés" / original
    assert stored_path.read_bytes() == b"%PDF-1.7\nsample"
    assert safe_display_name("C:\\fakepath\\école d'été .pdf.pdf") == original


def test_duplicate_is_suppressed_per_property_but_shared_between_properties(
    session, tmp_path
):
    user = create_user(session, "Alice")
    first_property = create_property_for(session, user, "Bien 1")
    second_property = create_property_for(session, user, "Bien 2")
    data_dir = tmp_path / "data"
    content = b"%PDF-1.7\nsame file"

    first, _ = upload(session, first_property, user, data_dir, "contrat.pdf", content)
    duplicate, duplicate_message = upload(
        session, first_property, user, data_dir, "autre nom.pdf", content
    )
    shared, shared_message = upload(
        session, second_property, user, data_dir, "copie.pdf", content
    )

    assert duplicate is None
    assert duplicate_message == "déjà présent : contrat.pdf"
    assert shared.sha256 == first.sha256
    assert "autre bien" in shared_message
    assert library.resolve(first.rel_path, data_dir / "library").is_file()
    assert library.resolve(shared.rel_path, data_dir / "library").is_file()
    assert library.resolve(first.rel_path, data_dir / "library") != library.resolve(
        shared.rel_path, data_dir / "library"
    )


def test_deletion_moves_each_document_to_trash(session, tmp_path):
    user = create_user(session, "Alice")
    first_property = create_property_for(session, user, "Bien 1")
    second_property = create_property_for(session, user, "Bien 2")
    data_dir = tmp_path / "data"
    first, _ = upload(session, first_property, user, data_dir, "one.pdf")
    second, _ = upload(session, second_property, user, data_dir, "two.pdf")
    first_path = library.resolve(first.rel_path, data_dir / "library")
    second_path = library.resolve(second.rel_path, data_dir / "library")

    delete_document(session, first, data_dir)
    assert not first_path.exists()
    assert (data_dir / first.trash_rel_path).is_file()
    delete_document(session, second, data_dir)
    assert not second_path.exists()
    assert (data_dir / second.trash_rel_path).is_file()


def test_rename_metadata_and_tags(session, tmp_path):
    user = create_user(session, "Alice")
    property_ = create_property_for(session, user, "Bien")
    data_dir = tmp_path / "data"
    document, _ = upload(
        session, property_, user, data_dir, "facture.pdf"
    )

    update_document(
        session,
        document,
        "Facture électricité 'été.pdf.pdf",
        DocumentCategory.INVOICES_WORKS.value,
        "2025-03-17",
        "125,50",
        "Fournisseur",
        "Réparation du tableau",
        "électricité, annuel",
        library_root=data_dir / "library",
    )

    assert document.display_name == "Facture électricité 'été.pdf.pdf"
    assert document.category == DocumentCategory.INVOICES_WORKS
    assert document.amount_cents == 12_550
    assert document.doc_date.isoformat() == "2025-03-17"
    assert list_document_tags(session, document.id) == ["annuel", "électricité"]


def test_document_filters_and_invoice_totals(session, tmp_path):
    user = create_user(session, "Alice")
    property_ = create_property_for(session, user, "Bien")
    data_dir = tmp_path / "data"
    invoice, _ = upload(
        session, property_, user, data_dir, "Chauffage facture.pdf"
    )
    diagnostic, _ = upload(
        session, property_, user, data_dir, "Diagnostic.pdf", b"%PDF-1.7\ndiagnostic"
    )
    update_document(
        session,
        invoice,
        invoice.display_name,
        DocumentCategory.INVOICES_WORKS.value,
        "2025-02-14",
        "12.50",
        "Chauffagiste",
        "",
        "travaux, chauffage",
    )
    update_document(
        session,
        diagnostic,
        diagnostic.display_name,
        DocumentCategory.DIAGNOSTICS.value,
        "2025-02-15",
        "",
        "",
        "",
        "",
    )

    documents, total = list_documents(
        session,
        property_.id,
        category=DocumentCategory.INVOICES_WORKS.value,
        tag="travaux",
        year="2025",
        search="Chauffage",
        sort="name",
    )

    assert total == 1
    assert documents[0].id == invoice.id
    assert invoices_by_year(session, property_.id) == {2025: 1_250}


def test_search_finds_every_word_in_name_tags_supplier_notes_category_ignoring_case_and_accents(
    session, tmp_path, client_for, monkeypatch
):
    from app.services.documents import list_user_documents

    user = create_user(session, "Alice")
    home = create_property_for(session, user, "Appartement Capitole")
    garage = create_property_for(session, user, "Garage Balma")
    data_dir = tmp_path / "data"
    bill, _ = upload(session, home, user, data_dir, "scan_0042.pdf", b"%PDF-1.7\nedf")
    tax, _ = upload(session, home, user, data_dir, "Avis 2024.pdf", b"%PDF-1.7\ntax")
    other, _ = upload(session, garage, user, data_dir, "Contrat.pdf", b"%PDF-1.7\ngarage")
    update_document(session, bill, "Facture énergie", DocumentCategory.UTILITY_BILLS.value, "2024-03-01", "",
                    "EDF Électricité", "Relevé du compteur d’hiver", "Électricité, Annuel",
                    library_root=data_dir / "library")
    update_document(session, tax, "Avis 2024", DocumentCategory.TAXES.value, "2024-10-15", "", "", "", "taxe foncière",
                    library_root=data_dir / "library")
    update_document(session, other, "Contrat", DocumentCategory.INSURANCE.value, "", "", "", "", "",
                    library_root=data_dir / "library")

    def found(search, **filters):
        documents, _ = list_documents(session, home.id, search=search, **filters)
        return {document.id for document in documents}

    assert found("electricite") == {bill.id}            # tag and supplier, without accents
    assert found("ELECTRICITÉ annuel") == {bill.id}     # every word, any case
    assert found("annuel facture") == {bill.id}         # words in any order, name + tag
    assert found("compteur") == {bill.id}               # notes
    assert found("energie") == {bill.id}                # display name, without accents
    assert found("fonciere 2024") == {tax.id}           # tag + name
    assert found("impots") == {tax.id}                  # category label
    assert found("facture taxe") == set()               # all the words are needed
    assert found("") == {bill.id, tax.id}
    # All the properties at once: the property's name is searched too, and a tag can be chosen.
    rows, total = list_user_documents(session, [home.id, garage.id], search="balma")
    assert total == 1 and rows[0][0].id == other.id
    rows, total = list_user_documents(session, [home.id, garage.id], tag="taxe foncière")
    assert [row[0].id for row in rows] == [tax.id]
    client = client_for(user)
    page = client.get("/documents", params={"search": "électricité"}).text
    assert "Facture énergie" in page and "Avis 2024" not in page and '<option value="taxe foncière"' in page
    assert "Avis 2024" in client.get("/documents", params={"tag": "taxe foncière"}).text
    assert "Facture énergie" in client.get(f"/properties/{home.id}/documents", params={"search": "edf"}).text
    # The global search finds documents by name and tags even when their text is not indexed.
    monkeypatch.setattr(web, "text_index_status", lambda *_args: {"enabled": False})
    results = client.get("/search", params={"query": "fonciere"}).text
    assert "Avis 2024 — Appartement Capitole" in results and "Par nom, tag, fournisseur ou catégorie (1)" in results


def test_zip_contains_selected_files_without_compression(session, tmp_path):
    user = create_user(session, "Alice")
    property_ = create_property_for(session, user, "Bien")
    data_dir = tmp_path / "data"
    first_content = b"%PDF-1.7\nfirst"
    second_content = b"%PDF-1.7\nsecond"
    first, _ = upload(
        session, property_, user, data_dir, "été.pdf.pdf", first_content
    )
    second, _ = upload(
        session, property_, user, data_dir, "other.pdf", second_content
    )

    archive_path = create_zip(
        session, property_.id, [first.id, second.id], data_dir
    )
    try:
        with zipfile.ZipFile(archive_path) as archive:
            assert archive.namelist() == ["été.pdf.pdf", "other.pdf"]
            assert archive.read("été.pdf.pdf") == first_content
            assert archive.read("other.pdf") == second_content
            assert all(item.compress_type == zipfile.ZIP_STORED for item in archive.infolist())
    finally:
        archive_path.unlink()


def test_upload_enforces_size_limit_and_cleans_partial_files(session, tmp_path):
    user = create_user(session, "Alice")
    property_ = create_property_for(session, user, "Bien")
    data_dir = tmp_path / "data"

    try:
        upload_document(
            session,
            property_.id,
            user.id,
            "large.pdf",
            io.BytesIO(b"%PDF-1.7\nlarge"),
            data_dir,
            4,
        )
    except ValueError as exc:
        assert "taille maximale" in str(exc)
    else:
        raise AssertionError("Expected the configured size limit to be enforced")

    assert not list((data_dir / "library").rglob("*.part"))
    assert not list((data_dir / "library").rglob("large.pdf"))


def test_image_thumbnail_is_cached_at_320_pixels_and_wrong_pdf_is_rejected(
    session, tmp_path
):
    user = create_user(session, "Alice")
    property_ = create_property_for(session, user, "Bien")
    data_dir = tmp_path / "data"
    image_buffer = io.BytesIO()
    Image.new("RGB", (640, 320), "blue").save(image_buffer, format="JPEG")

    image_document, _ = upload(
        session,
        property_,
        user,
        data_dir,
        "photo.jpg",
        image_buffer.getvalue(),
    )
    thumbnail = data_dir / "thumbs" / f"{image_document.sha256}.jpg"
    with Image.open(thumbnail) as image:
        assert image.size == (320, 160)

    try:
        upload(session, property_, user, data_dir, "fake.pdf", b"not a PDF")
    except ValueError as exc:
        assert "contenu ne correspond pas" in str(exc)
    else:
        raise AssertionError("Expected mismatched MIME content to be rejected")


def test_document_routes_upload_preview_range_rename_and_zip(
    session, tmp_path, monkeypatch
):
    user = create_user(session, "Alice")
    property_ = create_property_for(session, user, "Bien")
    monkeypatch.setattr(
        web,
        "settings",
        Settings(
            data_dir=tmp_path / "data",
            host="127.0.0.1",
            port=8000,
            max_upload_size_bytes=100 * 1024 * 1024,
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
    with TestClient(test_app) as client:
        client.cookies.set("current_user_id", str(user.id))
        page = client.get(f"/properties/{property_.id}/documents")
        assert page.status_code == 200
        assert "Ajouter des documents" in page.text

        payload = b"%PDF-1.7\n0123456789"
        upload_response = client.post(
            f"/properties/{property_.id}/documents/upload",
            headers={"HX-Request": "true"},
            files=[("files", ("école d'été .pdf.pdf", payload, "application/pdf"))],
        )
        assert upload_response.status_code == 200
        assert "école d&#39;été .pdf.pdf ajouté" in upload_response.text
        assert "already present" not in upload_response.text

        document = session.exec(select(Document)).one()
        preview_page = client.get(
            f"/properties/{property_.id}/documents/{document.id}/preview"
        )
        assert preview_page.status_code == 200
        assert "<iframe" in preview_page.text
        assert f"/documents/{document.id}/download" in preview_page.text  # « Télécharger » on the page
        listing = client.get(f"/properties/{property_.id}/documents").text
        # The name opens the preview; the actions keep « Télécharger ».
        assert f'href="/properties/{property_.id}/documents/{document.id}/preview" title="Ouvrir l’aperçu"' in listing
        download = client.get(
            f"/properties/{property_.id}/documents/{document.id}/download"
        )
        assert download.status_code == 200
        assert download.content == payload
        assert (
            "filename*=UTF-8''%C3%A9cole%20d%27%C3%A9t%C3%A9%20.pdf.pdf"
            in download.headers["content-disposition"]
        )
        preview = client.get(
            f"/properties/{property_.id}/documents/{document.id}/preview/content",
            headers={"Range": "bytes=0-4"},
        )
        assert preview.status_code == 206
        assert preview.content == b"%PDF-"
        assert preview.headers["content-range"] == f"bytes 0-4/{len(payload)}"

        duplicate_response = client.post(
            f"/properties/{property_.id}/documents/upload",
            headers={"HX-Request": "true"},
            files=[("files", ("autre.pdf", payload, "application/pdf"))],
        )
        assert "déjà présent" in duplicate_response.text
        assert len(session.exec(select(Document)).all()) == 1

        rename_response = client.post(
            f"/properties/{property_.id}/documents/{document.id}/edit",
            headers={
                "HX-Request": "true",
                "Referer": f"http://testserver/properties/{property_.id}/documents",
            },
            data={
                "display_name": "Renommé é.pdf.pdf",
                "category": DocumentCategory.INVOICES_WORKS.value,
                "doc_date": "2026-01-03",
                "amount": "30.25",
                "supplier": "EDF",
                "notes": "",
                "tags": "",
            },
        )
        assert rename_response.status_code == 200
        assert "Renommé é.pdf.pdf" in rename_response.text

        zip_response = client.post(
            f"/properties/{property_.id}/documents/zip",
            data={"document_ids": str(document.id)},
        )
        assert zip_response.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zip_response.content)) as archive:
            assert archive.namelist() == ["Renommé é.pdf.pdf"]
            assert archive.read(archive.namelist()[0]) == payload

        sheet = client.post(
            f"/properties/{property_.id}/documents/upload",
            headers={"HX-Request": "true"},
            files=[("files", ("loyers.csv", b"mois;montant\n", "text/csv"))],
        )
        assert sheet.status_code == 200
        sheet_doc = session.exec(select(Document).where(Document.display_name == "loyers.csv")).one()
        sheet_page = client.get(f"/properties/{property_.id}/documents/{sheet_doc.id}/preview")
        assert sheet_page.status_code == 200 and "Pas d’aperçu pour ce type de fichier" in sheet_page.text


def test_document_tables_filter_and_sort_by_column(session, tmp_path, client_for):
    """Each column of the document tables has its filter (name, file type, category, date range,
    supplier, amount range, tag, property) and its title sorts the list; the filters stay in the
    pagination and sort links and an empty result keeps the filter row."""
    from app.services.documents import ColumnFilters, list_user_documents

    user = create_user(session, "Alice")
    home = create_property_for(session, user, "Appartement Capitole")
    garage = create_property_for(session, user, "Garage Balma")
    data_dir = tmp_path / "data"
    picture = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(picture, format="PNG")
    plumber, _ = upload(session, home, user, data_dir, "plombier.pdf", b"%PDF-1.7\nplumber")
    boiler, _ = upload(session, home, user, data_dir, "chaudiere.pdf", b"%PDF-1.7\nboiler")
    photo, _ = upload(session, home, user, data_dir, "compteur.png", picture.getvalue())
    parking, _ = upload(session, garage, user, data_dir, "bail parking.pdf", b"%PDF-1.7\nparking")
    library_root = data_dir / "library"
    update_document(session, plumber, "Facture plombier", DocumentCategory.INVOICES_WORKS.value, "2025-03-10", "120,00",
                    "Plomberie Martin", "", "", library_root=library_root)
    update_document(session, boiler, "Entretien chaudière", DocumentCategory.INVOICES_WORKS.value, "2026-01-20", "480",
                    "Chauffage Durand", "", "Chauffage", library_root=library_root)
    update_document(session, photo, "Relevé compteur", DocumentCategory.OTHER.value, "2026-02-01", "", "", "", "",
                    library_root=library_root)
    update_document(session, parking, "Bail parking", DocumentCategory.LEASE_TENANTS.value, "2025-06-01", "", "", "", "",
                    library_root=library_root)

    def found(**columns):
        documents, _ = list_documents(session, home.id, column_filters=ColumnFilters(**columns))
        return {document.id for document in documents}

    assert found(name="plombier") == {plumber.id}
    assert found(name="CHAUDIERE") == {boiler.id}               # case and accents ignored
    assert found(file_type="image") == {photo.id}
    assert found(file_type="pdf") == {plumber.id, boiler.id}
    assert found(file_type="other") == set()
    assert found(date_from="2026-01-01") == {boiler.id, photo.id}
    assert found(date_from="2025-01-01", date_to="2025-12-31") == {plumber.id}
    assert found(supplier="durand") == {boiler.id}
    assert found(amount_min="200") == {boiler.id}
    assert found(amount_min="100", amount_max="150,5") == {plumber.id}
    for bad in ({"date_from": "10/03/2025"}, {"amount_max": "beaucoup"}, {"file_type": "exe"}):
        try:
            found(**bad)
        except ValueError:
            pass
        else:
            raise AssertionError(bad)
    rows, total = list_user_documents(session, [home.id, garage.id], column_filters=ColumnFilters(date_to="2025-12-31"),
                                      sort="name_desc")
    assert [row[0].id for row in rows] == [plumber.id, parking.id] and total == 2

    client = client_for(user)
    base = f"/properties/{home.id}/documents"
    page = client.get(base, params={"name": "plombier", "sort": "name"}).text
    assert "Facture plombier" in page and "Entretien chaudière" not in page
    assert 'class="column-filters"' in page and 'aria-sort="ascending"' in page
    assert 'href="' + base + '?name=plombier&amp;sort=name_desc"' in page   # a second click reverses
    page = client.get(base, params={"category": DocumentCategory.INVOICES_WORKS.value, "tag": "Chauffage"}).text
    assert "Entretien chaudière" in page and "Facture plombier" not in page
    page = client.get(base, params={"name": "introuvable"}).text
    assert "Aucun document ne correspond à ces critères" in page and 'class="column-filters"' in page
    assert client.get(base, params={"date_to": "hier"}).status_code == 400
    invoices = client.get(f"/properties/{home.id}/invoices", params={"amount_min": "200", "sort": "amount_asc"}).text
    assert "Entretien chaudière" in invoices and "Facture plombier" not in invoices and 'name="supplier"' in invoices
    every = client.get("/documents", params={"property_id": str(garage.id), "file_type": "pdf"}).text
    assert "Bail parking" in every and "Facture plombier" not in every
    every = client.get("/documents", params={"date_from": "2026-01-01", "sort": "date_asc"}).text
    assert every.index("Entretien chaudière") < every.index("Relevé compteur") and "Bail parking" not in every
    assert "/documents?date_from=2026-01-01&amp;sort=name" in every
