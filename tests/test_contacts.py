from dataclasses import replace
from datetime import date

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import select
from starlette.staticfiles import StaticFiles

from app.db import get_session
from app.models import (
    ApplicationDocument,
    Contact,
    ContactAlias,
    ContactKind,
    ContactProperty,
    ContactRole,
    Document,
    DocumentCategory,
    DocumentContact,
    DocumentContactSource,
    DocumentContactStatus,
    Folder,
    LoanApplication,
    MemberRole,
    Property,
    PropertyKind,
    PropertyMember,
    Tenant,
    User,
)
from app.routes import contacts as contacts_routes
from app.routes import web
from app.services import contacts as contacts_service
from app.services.applications import create_application
from app.services.library import resolve
from app.services.contacts import (
    list_contacts_for_property,
    add_alias,
    contact_is_visible,
    create_contact,
    find_candidates,
    link_application_documents,
    link_document,
    link_folder_documents,
    link_property,
    merge_contacts,
    suggest_document_links,
)
from app.services.tenancy import parse_tenant_form, save_tenant


def _property(session, user, name="Appartement"):
    property_ = Property(
        kind=PropertyKind.APARTMENT,
        name=name,
        address=f"{name}, Toulouse",
    )
    session.add(property_)
    session.commit()
    property_.library_dir = f"{name}-{property_.id}"
    session.add(property_)
    session.commit()
    session.add(
        PropertyMember(
            user_id=user.id,
            property_id=property_.id,
            role=MemberRole.OWNER,
        )
    )
    session.commit()
    return property_


def _document(session, property_, user, name="Document.pdf", folder_id=None):
    document = Document(
        property_id=property_.id,
        folder_id=folder_id,
        display_name=name,
        original_name=name,
        sha256=f"{name.encode().hex():0<64}"[:64],
        mime="application/pdf",
        size_bytes=10,
        category=DocumentCategory.OTHER,
        uploaded_by=user.id,
    )
    session.add(document)
    session.commit()
    return document


def test_candidate_matching_prioritizes_email_phone_then_normalized_alias(session):
    email_a = create_contact(
        session, ContactKind.PERSON, "A Person", None, email="Shared-Email@Example.test"
    )
    email_b = create_contact(
        session, ContactKind.PERSON, "Another Person", None, email="shared-email@example.test"
    )
    phone_match = create_contact(
        session, ContactKind.PERSON, "Phone Owner", None, phone="+33 6 12 34 56 78"
    )
    seller = create_contact(session, "person", "Vendeur", None)
    add_alias(session, seller.id, "M-Rendier")

    assert find_candidates(
        session, "unrelated", " shared-email@example.test ", "0612345678"
    ) == [email_a, email_b]
    assert find_candidates(session, "unrelated", "shared_email@example.test", None) == []
    assert find_candidates(session, "unrelated", "missing@example.test", "+33 6 12 34 56 78") == [
        phone_match
    ]
    assert find_candidates(session, "M Rendier", None, None) == [seller]
    assert session.exec(
        select(ContactAlias).where(ContactAlias.contact_id == seller.id)
    ).one().alias_norm == "m rendier"


def test_contacts_are_private_to_their_owner(session):
    member = User(name="Member")
    creator = User(name="Creator")
    outsider = User(name="Outsider")
    session.add_all([member, creator, outsider])
    session.commit()
    property_ = _property(session, member)
    linked = create_contact(session, "organization", "Syndic", creator.id)
    own = create_contact(session, "person", "Private draft", outsider.id)
    link_property(session, linked.id, property_.id, ContactRole.SYNDIC)

    assert linked.user_id == creator.id
    # Being a member of a linked property no longer reveals someone else's contact.
    assert not contact_is_visible(session, linked.id, member.id)
    assert contact_is_visible(session, linked.id, creator.id)
    assert not contact_is_visible(session, linked.id, outsider.id)
    assert contact_is_visible(session, own.id, outsider.id)
    assert not contact_is_visible(session, own.id, member.id)
    assert list_contacts_for_property(session, property_.id, member.id) == []
    assert [c.id for c in list_contacts_for_property(session, property_.id, creator.id)] == [linked.id]


def test_merge_moves_references_and_deduplicates_nullable_document_roles(session):
    user = User(name="Alice")
    session.add(user)
    session.commit()
    property_ = _property(session, user)
    keep = create_contact(session, "person", "Rendier", user.id)
    drop = create_contact(session, "person", "M. Rendier", user.id)
    add_alias(session, drop.id, "RENDIER")
    link_property(
        session,
        keep.id,
        property_.id,
        ContactRole.SELLER,
        start_date=date(2020, 1, 1),
    )
    link_property(
        session,
        drop.id,
        property_.id,
        ContactRole.SELLER,
        start_date=date(2019, 1, 1),
    )
    document_a = _document(session, property_, user, "A.pdf")
    document_b = _document(session, property_, user, "B.pdf")
    keep_link = link_document(session, document_a.id, keep.id)
    drop_duplicate = link_document(
        session,
        document_a.id,
        drop.id,
        source=DocumentContactSource.TEXT_MATCH,
        status=DocumentContactStatus.SUGGESTED,
    )
    moved = link_document(
        session,
        document_b.id,
        drop.id,
        role=ContactRole.SELLER,
    )
    tenant = Tenant(
        property_id=property_.id,
        contact_id=drop.id,
        name="M. Rendier",
        rent_cents=0,
        charges_cents=0,
        deposit_cents=0,
        lease_start=date(2020, 1, 1),
    )
    application = create_application(
        session, property_.id, "Banque de test", template=False, bank_contact_id=drop.id
    )
    session.add(tenant)
    session.commit()

    merge_contacts(session, keep.id, drop.id)

    links = session.exec(
        select(DocumentContact).where(DocumentContact.contact_id == keep.id)
    ).all()
    assert len(links) == 2
    merged_duplicate = next(link for link in links if link.document_id == document_a.id)
    assert merged_duplicate.id == keep_link.id
    assert merged_duplicate.status == DocumentContactStatus.CONFIRMED
    assert session.get(DocumentContact, drop_duplicate.id) is None
    assert session.get(DocumentContact, moved.id).contact_id == keep.id
    assert session.get(Tenant, tenant.id).contact_id == keep.id
    assert session.get(LoanApplication, application.id).bank_contact_id == keep.id
    associations = session.exec(
        select(ContactProperty).where(
            ContactProperty.contact_id == keep.id,
            ContactProperty.property_id == property_.id,
            ContactProperty.role == ContactRole.SELLER,
        )
    ).all()
    assert len(associations) == 1
    assert associations[0].start_date == date(2019, 1, 1)
    assert session.get(Contact, drop.id) is None
    assert find_candidates(session, "M. Rendier", None, None) == [keep]


def test_folder_bulk_link_and_application_and_tenant_contact_references(session):
    user = User(name="Alice")
    session.add(user)
    session.commit()
    property_ = _property(session, user)
    contact = create_contact(session, "organization", "Banque", user.id)
    folder = Folder(property_id=property_.id, name="Financement", name_norm="financement")
    session.add(folder)
    session.commit()
    first = _document(session, property_, user, "Dossier.pdf", folder.id)
    second = _document(session, property_, user, "Autre.pdf", folder.id)
    assert link_folder_documents(session, contact.id, folder.id) == 2
    assert link_folder_documents(session, contact.id, folder.id) == 2
    folder_links = session.exec(
        select(DocumentContact).where(
            DocumentContact.contact_id == contact.id,
            DocumentContact.source == DocumentContactSource.MANUAL,
        )
    ).all()
    assert len(folder_links) == 2
    assert all(link.status == DocumentContactStatus.CONFIRMED for link in folder_links)

    application = create_application(
        session, property_.id, "Banque", template=False, bank_contact_id=contact.id
    )
    application_document = _document(session, property_, user, "RIB.pdf")
    session.add(
        ApplicationDocument(
            application_id=application.id, document_id=application_document.id
        )
    )
    session.commit()
    assert link_application_documents(session, contact.id, application.id) == 1

    tenant_values = parse_tenant_form(
        {
            "name": "Locataire",
            "phone": "",
            "email": "",
            "rent": "900",
            "charges": "50",
            "deposit": "900",
            "lease_start": date.today().isoformat(),
            "lease_end": "",
            "notice_date": "",
            "notes": "",
            "contact_id": str(contact.id),
        }
    )
    tenant = save_tenant(session, property_.id, tenant_values)
    assert tenant.contact_id == contact.id
    assert first.id != second.id


def test_rejected_suggestion_stays_rejected_after_rescan(session, monkeypatch):
    user = User(name="Alice")
    session.add(user)
    session.commit()
    property_ = _property(session, user)
    contact = create_contact(session, "person", "Alice Example", user.id)
    document = _document(session, property_, user)
    monkeypatch.setattr(
        "app.services.text_index.text_index_available", lambda: True
    )
    calls = []

    def fake_search(_session, _user_id, _query, **kwargs):
        calls.append(kwargs)
        return [{"document_id": document.id, "snippet": "Alice Example"}]

    monkeypatch.setattr(contacts_service, "search_document_text", fake_search)
    assert suggest_document_links(session, contact.id, user.id)["created"] == 1
    suggested = session.exec(
        select(DocumentContact).where(
            DocumentContact.contact_id == contact.id,
            DocumentContact.document_id == document.id,
        )
    ).one()
    suggested.status = DocumentContactStatus.REJECTED
    session.add(suggested)
    session.commit()

    assert suggest_document_links(session, contact.id, user.id)["created"] == 0
    assert suggested.status == DocumentContactStatus.REJECTED
    assert calls and all(call["index_sensitive"] is False for call in calls)


def test_contacts_pages_show_member_contacts_and_emergency_numbers(session):
    user = User(name="Alice")
    session.add(user)
    session.commit()
    property_ = _property(session, user)
    contact = create_contact(
        session, "organization", "Syndic", user.id, phone="+33123456789"
    )
    link_property(session, contact.id, property_.id, ContactRole.SYNDIC)
    test_app = FastAPI()
    test_app.include_router(web.router)
    test_app.include_router(contacts_routes.router)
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
        contact_list = client.get("/contacts")
        contact_detail = client.get(f"/contacts/{contact.id}")
        property_page = client.get(f"/properties/{property_.id}")
        emergency = client.get(f"/properties/{property_.id}/emergency")
        assert contact_list.status_code == contact_detail.status_code == 200
        assert "Syndic" in contact_list.text
        # Dense list: one table row per contact, no "0 document(s)" noise.
        assert 'class="contact-table"' in contact_list.text
        assert "document(s)" not in contact_list.text and "0 document" not in contact_list.text
        assert "1 contact<" in contact_list.text
        assert "Apparaît dans" in contact_detail.text
        assert "Contacts" in property_page.text
        assert "Fournisseur" not in emergency.text
        assert "+33123456789" in emergency.text


def test_document_person_panel_and_tenant_application_contact_pickers(
    session, tmp_path, monkeypatch
):
    user = User(name="Alice")
    session.add(user)
    session.commit()
    property_ = _property(session, user)
    existing_contact = create_contact(
        session, "person", "Camille Fictive", user.id, email="camille@example.test"
    )
    link_property(session, existing_contact.id, property_.id, ContactRole.TENANT)
    document = _document(session, property_, user)
    document.rel_path = f"{property_.library_dir}/_Non classés/{document.original_name}"
    document.file_status = "ok"
    path = resolve(document.rel_path, tmp_path / "library")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"%PDF-1.4")
    document.size_bytes = path.stat().st_size
    document.mtime_ns = path.stat().st_mtime_ns
    session.add(document)
    session.commit()
    monkeypatch.setattr(
        web, "settings", replace(web.settings, data_dir=tmp_path, library_dir=tmp_path / "library")
    )
    test_app = FastAPI()
    test_app.include_router(web.router)
    test_app.include_router(contacts_routes.router)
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
        preview = client.get(
            f"/properties/{property_.id}/documents/{document.id}/preview"
        )
        assert preview.status_code == 200
        assert "Personnes" in preview.text
        linked = client.post(
            f"/properties/{property_.id}/documents/{document.id}/contacts",
            data={"contact_id": str(existing_contact.id), "role": "tenant"},
            follow_redirects=True,
        )
        assert linked.status_code == 200
        assert "Camille Fictive" in linked.text

        tenant_response = client.post(
            f"/properties/{property_.id}/tenants",
            data={
                "name": "Camille Fictive",
                "phone": "",
                "email": "",
                "contact_id": str(existing_contact.id),
                "rent": "900",
                "charges": "50",
                "deposit": "900",
                "lease_start": date.today().isoformat(),
                "lease_end": "",
                "notice_date": "",
                "notes": "",
            },
        )
        assert tenant_response.status_code == 200
        tenant = session.exec(
            select(Tenant).where(Tenant.name == "Camille Fictive")
        ).one()
        assert tenant.contact_id == existing_contact.id
        created_tenant_response = client.post(
            f"/properties/{property_.id}/tenants",
            data={
                "name": "Locataire créé",
                "phone": "0600000000",
                "email": "",
                "contact_id": "",
                "create_contact": "on",
                "new_contact_name": "",
                "rent": "800",
                "charges": "40",
                "deposit": "800",
                "lease_start": date.today().isoformat(),
                "lease_end": "",
                "notice_date": "",
                "notes": "",
            },
        )
        assert created_tenant_response.status_code == 200
        created_tenant = session.exec(
            select(Tenant).where(Tenant.name == "Locataire créé")
        ).one()
        assert session.get(Contact, created_tenant.contact_id).display_name == "Locataire créé"

        application_response = client.post(
            f"/properties/{property_.id}/applications/new",
            data={
                "bank_name": "Casden",
                "bank_contact_id": str(existing_contact.id),
                "template": "",
            },
        )
        assert application_response.status_code == 200
        application = session.exec(
            select(LoanApplication).where(LoanApplication.bank_name == "Casden")
        ).one()
        assert application.bank_contact_id == existing_contact.id
        created_application_response = client.post(
            f"/properties/{property_.id}/applications/new",
            data={
                "bank_name": "LCL",
                "bank_contact_id": "",
                "create_bank_contact": "on",
                "new_bank_contact_name": "",
                "template": "",
            },
        )
        assert created_application_response.status_code == 200
        created_application = session.exec(
            select(LoanApplication).where(LoanApplication.bank_name == "LCL")
        ).one()
        assert session.get(Contact, created_application.bank_contact_id).display_name == "LCL"


def test_contact_list_and_detail_query_counts_do_not_scale_with_documents(session):
    user = User(name="Alice")
    session.add(user)
    session.commit()
    property_ = _property(session, user)
    contact = create_contact(session, "person", "Alice Example", user.id)
    link_property(session, contact.id, property_.id, ContactRole.FAMILY)
    for index in range(20):
        document = _document(session, property_, user, f"Document-{index}.pdf")
        link_document(session, document.id, contact.id)

    test_app = FastAPI()
    test_app.include_router(contacts_routes.router)
    test_app.mount(
        "/static",
        StaticFiles(directory=str(web.APP_DIR / "static")),
        name="static",
    )

    def override_session():
        yield session

    test_app.dependency_overrides[get_session] = override_session
    query_counts = []
    with TestClient(test_app) as client:
        client.cookies.set("current_user_id", str(user.id))
        connection = session.connection()

        def count_query(*_args):
            query_counts.append(1)

        event.listen(connection, "before_cursor_execute", count_query)
        assert client.get("/contacts").status_code == 200
        list_count = len(query_counts)
        query_counts.clear()
        assert client.get(f"/contacts/{contact.id}").status_code == 200
        detail_count = len(query_counts)
        event.remove(connection, "before_cursor_execute", count_query)
    assert list_count <= 10
    assert detail_count <= 16  # + the saved searches of the contact (CON-012)


def test_plural_filter_follows_french_rules():
    from app.services.formatting import plural, s

    assert plural(0, "document") == "0 document"
    # Agreement inside generated messages: « 1 objet ajouté », « 3 objets ajoutés ».
    assert [f"{n} objet{s(n)} ajouté{s(n)}" for n in (0, 1, 3)] == ["0 objet ajouté", "1 objet ajouté", "3 objets ajoutés"]
    assert plural(1, "document lié", "documents liés") == "1 document lié"
    assert plural(3, "nouveau message", "nouveaux messages") == "3 nouveaux messages"
    assert plural(2, "fichier") == "2 fichiers"


def test_link_one_document_from_the_contact_page_with_a_searchable_picker(session, client_for):
    """« Lier un document » on the contact's page searches the user's documents on the server
    (name, property) and links the chosen one; another user's documents are never offered."""
    user = User(name="Alice")
    other = User(name="Bob")
    session.add_all([user, other])
    session.commit()
    home = _property(session, user, "Studio")
    elsewhere = _property(session, other, "Ailleurs")
    lease = _document(session, home, user, "Bail Martin signé.pdf")
    _document(session, home, user, "Facture chaudière.pdf")
    _document(session, elsewhere, other, "Bail secret.pdf")
    contact = create_contact(session, ContactKind.PERSON, "Léa Martin", user.id)
    client = client_for(user)

    page = client.get(f"/contacts/{contact.id}").text
    assert 'data-search-url="/documents/picker"' in page and "Lier un document" in page
    found = client.get("/documents/picker", params={"q": "bail"}).json()
    assert [item["label"] for item in found] == ["Bail Martin signé.pdf"] and found[0]["hint"].startswith("Studio")
    assert {item["label"] for item in client.get("/documents/picker").json()} == {
        "Bail Martin signé.pdf", "Facture chaudière.pdf"}
    assert client.get("/documents/picker", params={"property_id": elsewhere.id}).status_code == 404

    response = client.post(f"/contacts/{contact.id}/documents", data={"document_id": str(lease.id), "role": ""},
                           follow_redirects=False)
    assert response.status_code == 303 and "linked=1" in response.headers["location"]
    assert "Bail Martin signé.pdf" in client.get(f"/contacts/{contact.id}").text
    secret = session.exec(select(Document).where(Document.display_name == "Bail secret.pdf")).one()
    assert client.post(f"/contacts/{contact.id}/documents", data={"document_id": str(secret.id)}).status_code == 404
    assert client.post(f"/contacts/{contact.id}/documents", data={"document_id": ""}).status_code == 400


def test_documents_of_a_search_linked_at_once_from_the_contact(session, client_for):
    """« Lier en une fois les documents d'une recherche »: the search of the documents page (property,
    folder and its subfolders, words, category, tag, columns) links every document found, on every
    page, and the contact to their property; a search without criteria is refused (CON-011)."""
    from app.models import DocumentContact, DocumentTag, Tag

    user = User(name="Alice")
    session.add(user)
    session.commit()
    property_ = _property(session, user)
    other = _property(session, user, "Garage")
    contact = create_contact(session, "organization", "Plombier Fictif", user.id)
    folder = Folder(property_id=property_.id, name="Travaux", name_norm="travaux")
    session.add(folder)
    session.commit()
    sub = Folder(property_id=property_.id, name="Devis", name_norm="devis", parent_id=folder.id)
    session.add(sub)
    session.commit()
    in_folder = _document(session, property_, user, "Facture plomberie.pdf", folder.id)
    in_sub = _document(session, property_, user, "Devis plomberie.pdf", sub.id)
    _document(session, property_, user, "Taxe foncière.pdf")
    elsewhere = _document(session, other, user, "Facture plomberie garage.pdf")
    tag = Tag(name="fuite")
    session.add(tag)
    session.commit()
    session.add(DocumentTag(document_id=elsewhere.id, tag_id=tag.id))
    session.commit()
    client = client_for(user)

    response = client.post(f"/contacts/{contact.id}/link-search", data={"role": ""}, follow_redirects=False)
    assert "link_error=" in response.headers["location"]
    assert "Choisissez au moins un crit" in client.get(response.headers["location"]).text

    response = client.post(f"/contacts/{contact.id}/link-search", data={"folder": str(folder.id), "search": "plomberie"},
                           follow_redirects=False)
    assert "linked=2#" in response.headers["location"]
    linked = {link.document_id for link in session.exec(
        select(DocumentContact).where(DocumentContact.contact_id == contact.id)).all()}
    assert linked == {in_folder.id, in_sub.id}
    assert session.exec(select(ContactProperty).where(ContactProperty.contact_id == contact.id)).one().property_id == property_.id

    response = client.post(f"/contacts/{contact.id}/link-search", data={"tag": "fuite", "role": "other"},
                           follow_redirects=False)
    assert "linked=1#" in response.headers["location"]
    assert {link.property_id for link in session.exec(
        select(ContactProperty).where(ContactProperty.contact_id == contact.id)).all()} == {property_.id, other.id}
    # Another user's folder or property is refused.
    response = client.post(f"/contacts/{contact.id}/link-search", data={"folder": "99999"}, follow_redirects=False)
    assert "link_error=" in response.headers["location"]
    # « Voir ces documents »: the page of all documents takes the same search, the folder included.
    page = client.get(f"/documents?folder={folder.id}&search=plomberie").text
    assert "Facture plomberie.pdf" in page and "Devis plomberie.pdf" in page and "garage" not in page
    assert "Dossier « Travaux » et ses sous-dossiers" in page
    detail = client.get(f"/contacts/{contact.id}").text
    assert 'action="/contacts/' in detail and "link-search" in detail and "link-folder" not in detail


def test_saved_search_links_the_documents_added_or_changed_later(session, client_for, tmp_path):
    """« Garder cette recherche »: the search is saved on the contact (several per contact, shown
    with a link to see them), and each document added or changed later that it finds is linked;
    « Ne plus lier » stops it, the links made stay (CON-012)."""
    import io

    from app.models import ContactDocumentRule, DocumentContact
    from app.services import contact_rules
    from app.services.documents import update_document, upload_document

    user = User(name="Alice")
    session.add(user)
    session.commit()
    property_ = _property(session, user)
    contact = create_contact(session, "organization", "Assureur Fictif", user.id)
    client = client_for(user)
    response = client.post(f"/contacts/{contact.id}/link-search", data={
        "category": "Assurance", "save": "on", "role": "insurer"}, follow_redirects=False)
    assert "rule=saved" in response.headers["location"]
    client.post(f"/contacts/{contact.id}/link-search", data={"search": "sinistre", "save": "on"})
    client.post(f"/contacts/{contact.id}/link-search", data={"search": "sinistre", "save": "on"})  # kept once
    rules = session.exec(select(ContactDocumentRule).where(ContactDocumentRule.contact_id == contact.id)).all()
    assert len(rules) == 2
    page = client.get(f"/contacts/{contact.id}").text
    assert "Recherches enregistrées" in page and "catégorie Assurance" in page and "« sinistre »" in page
    assert "/documents?category=Assurance" in page

    def links():
        return {link.document_id: link.role for link in session.exec(
            select(DocumentContact).where(DocumentContact.contact_id == contact.id)).all()}

    # A new file whose name the search finds is linked as soon as it is added.
    added, _message = upload_document(session, property_.id, user.id, "Déclaration sinistre.pdf",
                                      io.BytesIO(b"%PDF-1.4 sinistre"), tmp_path, 10_000, library_root=tmp_path / "lib")
    assert added.id in links()
    # Another one is linked once classified in « Assurance », with the saved role.
    other, _message = upload_document(session, property_.id, user.id, "Attestation 2027.pdf",
                                      io.BytesIO(b"%PDF-1.4 attestation"), tmp_path, 10_000, library_root=tmp_path / "lib")
    assert other.id not in links()
    update_document(session, other, "Attestation 2027.pdf", "Assurance", "", "", "", "", "",
                    rename_file=False, library_root=tmp_path / "lib")
    assert links()[other.id] == ContactRole.INSURER

    # « Ne plus lier »: later documents are no longer linked, the links made stay.
    for rule in rules:
        client.post(f"/contacts/{contact.id}/link-rules/{rule.id}/delete")
    assert contact_rules.for_contact(session, contact.id, user.id) == []
    late, _message = upload_document(session, property_.id, user.id, "Autre sinistre.pdf",
                                     io.BytesIO(b"%PDF-1.4 autre"), tmp_path, 10_000, library_root=tmp_path / "lib")
    assert late.id not in links() and other.id in links()
    # Someone else's rule cannot be deleted.
    assert client.post(f"/contacts/{contact.id}/link-rules/99999/delete").status_code == 404
