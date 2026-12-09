import json

from app.services.contacts import create_contact
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, select
from starlette.staticfiles import StaticFiles

from app.db import get_session
from app.models import (
    Contact,
    ContactEmail,
    ContactKind,
    ContactPhone,
    ContactProperty,
    ContactRole,
    Document,
    DocumentCategory,
    DocumentContact,
    DocumentContactSource,
    Folder,
    Event,
    ImportBatch,
    KeyInfo,
    LoanApplication,
    MemberRole,
    Property,
    PropertyMember,
    Tenant,
    User,
)
from app.routes.imports import router
from app.services.json_import import euros_to_cents, parse_import, percent_to_basis_points


def test_parser_accepts_bom_fences_and_french_dates_and_skips_invalid_items():
    raw = (
        "\ufeff```json\n"
        '{"schema":"gestion-locative/1","tenants":['
        '{"name":"Locataire","lease_start":"31/12/2024","rent_eur":1.23,"charges_eur":0,"deposit_eur":100},'
        '{"name":"Invalide","lease_start":"31/02/2024"}]}'
        "\n```"
    )
    parsed = parse_import(raw)

    assert parsed.data["tenants"][0]["lease_start"].isoformat() == "2024-12-31"
    assert parsed.data["tenants"][0]["rent_eur"] == Decimal("1.23")
    assert parsed.errors == ["tenants[1].lease_start: invalid date"]


def test_money_and_rate_conversion_are_decimal_exact():
    assert euros_to_cents(Decimal("1.005")) == 101
    assert percent_to_basis_points(Decimal("3.455")) == 346


def test_template_schema_and_uploaded_fenced_json(session, database_engine):
    user = User(name="Owner")
    session.add(user)
    session.commit()
    session.refresh(user)
    client = _client(database_engine, session, user)

    template = client.get("/import/template?scope=events")
    schema = client.get("/import/schema")
    preview = client.post(
        "/imports/preview",
        data={"scope": "events"},
        files={"file": ("event.json", b'\xef\xbb\xbf```json\n{"schema":"gestion-locative/1","events":[{"kind":"works","date":"2025-01-01","title":"Test"}]}\n```', "application/json")},
    )
    assert template.status_code == 200
    assert template.json()["events"][0]["kind"] == "works"
    assert schema.status_code == 200
    assert "schema" in schema.json()["properties"]
    assert preview.status_code == 200
    assert "Test" in preview.text


def _client(database_engine, session, user):
    app = FastAPI()
    app.include_router(router)
    app.mount(
        "/static",
        StaticFiles(directory=str(Path(__file__).parent.parent / "app" / "static")),
        name="static",
    )

    def override_session():
        with Session(database_engine) as request_session:
            yield request_session

    app.dependency_overrides[get_session] = override_session
    client = TestClient(app, follow_redirects=False)
    client.cookies.set("current_user_id", str(user.id))
    return client


def test_preview_apply_and_undo_are_atomic_and_round_money(session, database_engine):
    user = User(name="Owner")
    session.add(user)
    session.commit()
    session.refresh(user)
    client = _client(database_engine, session, user)
    payload = {
        "schema": "gestion-locative/1",
        "property": {"name": "Bien test", "kind": "apartment", "address": "Toulouse"},
        "key_infos": [{"label": "Syndic", "value": "Agence", "confidence": "high"}],
        "tenants": [{
            "name": "Alice", "rent_eur": 850.25, "charges_eur": 50,
            "deposit_eur": 850.25, "lease_start": "01/01/2025",
        }],
        "events": [{"kind": "works", "date": "2025-02-01", "title": "Peinture"}],
        "loan_applications": [{
            "bank_name": "Banque", "status": "offer", "amount_eur": 123456.78,
            "rate_percent": 3.45,
        }],
        "contacts": [{
            "kind": "person", "display_name": "Alice", "aliases": ["A. Locataire"],
            "roles": [{"role": "tenant", "start_date": "2025-01-01"}],
        }],
    }
    raw = json.dumps(payload)
    selected = [
        "property:0", "key_infos:0", "tenants:0", "events:0",
        "loan_applications:0", "contacts:0",
    ]
    response = client.post(
        "/imports/apply",
        data={
            "raw_json": raw, "scope": "bundle", "policy": "fill_empty_only",
            "selected": selected,
        },
    )
    assert response.status_code == 303

    property_ = session.exec(select(Property).where(Property.name == "Bien test")).one()
    assert session.exec(select(KeyInfo).where(KeyInfo.property_id == property_.id)).one().value == "Agence"
    assert session.exec(select(Tenant).where(Tenant.property_id == property_.id)).one().rent_cents == 85025
    loan = session.exec(select(LoanApplication).where(LoanApplication.property_id == property_.id)).one()
    assert loan.amount_cents == 12345678
    assert loan.rate_bp == 345
    assert session.exec(select(Event).where(Event.property_id == property_.id)).one().title == "Peinture"
    assert session.exec(select(Contact).where(Contact.display_name == "Alice")).one()
    membership = session.get(PropertyMember, (user.id, property_.id))
    assert membership.role == MemberRole.OWNER

    batch = session.exec(select(ImportBatch)).one()
    undone = client.post(f"/imports/{batch.id}/undo", data={})
    assert undone.status_code == 303
    session.expire_all()
    assert session.exec(select(Property).where(Property.name == "Bien test")).first() is None


def test_viewer_cannot_preview_imports(session, database_engine):
    owner = User(name="Owner")
    viewer = User(name="Viewer")
    session.add_all([owner, viewer])
    session.commit()
    session.refresh(owner)
    session.refresh(viewer)
    property_ = Property(kind="apartment", name="Private", address="Somewhere")
    session.add(property_)
    session.commit()
    session.refresh(property_)
    session.add(PropertyMember(user_id=owner.id, property_id=property_.id, role=MemberRole.OWNER))
    session.add(PropertyMember(user_id=viewer.id, property_id=property_.id, role=MemberRole.VIEWER))
    session.commit()

    client = _client(database_engine, session, viewer)
    response = client.post(
        "/imports/preview",
        data={
            "scope": "bundle", "property_id": str(property_.id),
            "raw_json": '{"schema":"gestion-locative/1"}',
        },
    )
    assert response.status_code == 404


def test_sensitive_documents_are_excluded_from_manifest_and_prompt(session, database_engine):
    user = User(name="Owner")
    session.add(user)
    session.commit()
    session.refresh(user)
    property_ = Property(kind="apartment", name="Bien", address="Toulouse")
    session.add(property_)
    session.commit()
    session.refresh(property_)
    session.add(PropertyMember(user_id=user.id, property_id=property_.id, role=MemberRole.OWNER))
    folder = Folder(property_id=property_.id, name="Copropriété", name_norm="copropriete")
    session.add(folder)
    session.commit()
    session.refresh(folder)
    session.add_all([
        Document(
            property_id=property_.id, display_name="PV", original_name="pv.pdf",
            sha256="1" * 64, mime="application/pdf", size_bytes=1,
            category=DocumentCategory.COPROPRIETE, uploaded_by=user.id, folder_id=folder.id,
        ),
        Document(
            property_id=property_.id, display_name="Relevé", original_name="releve-bancaire.pdf",
            sha256="2" * 64, mime="application/pdf", size_bytes=1,
            category=DocumentCategory.FINANCING, uploaded_by=user.id, is_sensitive=True,
        ),
    ])
    session.commit()
    client = _client(database_engine, session, user)

    manifest = client.get(f"/properties/{property_.id}/manifest.json")
    prompt = client.get(f"/import/ai-prompt?scope=bundle&property_id={property_.id}")
    assert manifest.status_code == 200
    assert "pv.pdf" in manifest.text
    assert "releve-bancaire.pdf" not in manifest.text
    assert "releve-bancaire.pdf" not in prompt.text
    assert "Copropriété" in prompt.text
    sensitive_doc = session.exec(select(Document).where(Document.is_sensitive.is_(True))).one()
    metadata = {
        "schema": "gestion-locative/1",
        "documents": [{
            "match": {"document_id": sensitive_doc.id, "file_name": sensitive_doc.original_name},
            "sensitive": False, "folder": "Nouveau/Sous-dossier",
        }],
    }
    preview = client.post(
        "/imports/preview",
        data={
            "scope": "documents", "property_id": str(property_.id),
            "raw_json": json.dumps(metadata),
        },
    )
    assert "Document sensible" in preview.text
    assert "Créer le dossier" in preview.text
    applied = client.post(
        "/imports/apply",
        data={
            "scope": "documents", "property_id": str(property_.id),
            "policy": "fill_empty_only", "selected": "documents:0",
            "raw_json": json.dumps(metadata),
        },
    )
    assert applied.status_code == 303
    session.expire_all()
    assert session.get(Document, sensitive_doc.id).is_sensitive is True


def test_conflict_policies_empty_values_and_item_exclusion(session, database_engine):
    user = User(name="Owner")
    session.add(user)
    session.commit()
    session.refresh(user)
    property_ = Property(kind="apartment", name="Bien", address="Toulouse")
    session.add(property_)
    session.commit()
    session.refresh(property_)
    session.add(PropertyMember(user_id=user.id, property_id=property_.id, role=MemberRole.OWNER))
    key_info = KeyInfo(property_id=property_.id, label="Syndic", value="Initial")
    session.add(key_info)
    session.commit()
    client = _client(database_engine, session, user)

    def apply(value, policy, selected="key_infos:0"):
        payload = {"schema": "gestion-locative/1", "key_infos": [{"label": "Syndic", "value": value}]}
        return client.post(
            "/imports/apply",
            data={
                "raw_json": json.dumps(payload), "scope": "key_infos",
                "property_id": str(property_.id), "policy": policy, "selected": selected,
            },
        )

    assert apply("Fill", "fill_empty_only").status_code == 303
    session.expire_all()
    assert session.get(KeyInfo, key_info.id).value == "Initial"
    assert apply("", "overwrite").status_code == 303
    session.expire_all()
    assert session.get(KeyInfo, key_info.id).value == "Initial"
    assert apply("Overwrite", "overwrite").status_code == 303
    session.expire_all()
    assert session.get(KeyInfo, key_info.id).value == "Overwrite"
    assert apply("Skipped", "skip_existing").status_code == 303
    session.expire_all()
    assert session.get(KeyInfo, key_info.id).value == "Overwrite"
    assert apply("Excluded", "overwrite", selected="").status_code == 303
    session.expire_all()
    assert session.get(KeyInfo, key_info.id).value == "Overwrite"


def test_export_reimport_is_idempotent(session, database_engine):
    user = User(name="Owner")
    session.add(user)
    session.commit()
    session.refresh(user)
    client = _client(database_engine, session, user)
    payload = {
        "schema": "gestion-locative/1",
        "property": {"name": "Round-trip", "kind": "apartment", "address": "Toulouse"},
        "key_infos": [{"label": "Accès", "value": "Code 123"}],
        "tenants": [{
            "name": "Locataire", "rent_eur": 700, "charges_eur": 40,
            "deposit_eur": 700, "lease_start": "2025-01-01",
        }],
        "events": [{"kind": "works", "date": "2025-01-02", "title": "Peinture"}],
        "loan_applications": [{"bank_name": "Banque", "status": "offer", "rate_percent": 3.45}],
        "contacts": [{"kind": "organization", "display_name": "Syndic", "roles": [{"role": "syndic"}]}],
    }
    selected = ["property:0", "key_infos:0", "tenants:0", "events:0", "loan_applications:0", "contacts:0"]
    raw = json.dumps(payload)
    response = client.post("/imports/apply", data={"raw_json": raw, "scope": "bundle", "selected": selected})
    assert response.status_code == 303
    property_ = session.exec(select(Property).where(Property.name == "Round-trip")).one()
    exported = client.get(f"/properties/{property_.id}/export.json")
    assert exported.status_code == 200
    preview = client.post(
        "/imports/preview",
        data={
            "raw_json": exported.text, "scope": "bundle",
            "property_id": str(property_.id), "policy": "fill_empty_only",
        },
    )
    assert preview.status_code == 200
    assert preview.text.count("unchanged") >= 6
    repeated = client.post(
        "/imports/apply",
        data={
            "raw_json": exported.text, "scope": "bundle", "property_id": str(property_.id),
            "selected": ["property:0", "key_infos:0", "tenants:0", "events:0", "loan_applications:0", "contacts:0"],
        },
    )
    assert repeated.status_code == 303
    session.expire_all()
    assert len(session.exec(select(KeyInfo).where(KeyInfo.property_id == property_.id)).all()) == 1
    assert len(session.exec(select(Tenant).where(Tenant.property_id == property_.id)).all()) == 1


def test_ambiguous_documents_and_contacts_are_never_guessed(session, database_engine):
    user = User(name="Owner")
    session.add(user)
    session.commit()
    session.refresh(user)
    property_ = Property(kind="apartment", name="Bien", address="Toulouse")
    session.add(property_)
    session.commit()
    session.refresh(property_)
    session.add(PropertyMember(user_id=user.id, property_id=property_.id, role=MemberRole.OWNER))
    for suffix in ("1", "2"):
        session.add(Document(
            property_id=property_.id, display_name=f"Document {suffix}", original_name="same.pdf",
            sha256=suffix * 64, mime="application/pdf", size_bytes=1,
            category=DocumentCategory.OTHER, uploaded_by=user.id,
        ))
    session.commit()
    for suffix in ("1", "2"):
        create_contact(session, ContactKind.PERSON, f"Person {suffix}", user.id, email="same@example.test")
    client = _client(database_engine, session, user)
    raw = json.dumps({
        "schema": "gestion-locative/1",
        "documents": [{"match": {"file_name": "same.pdf"}, "notes": "Ambiguous"}],
        "contacts": [{"display_name": "No exact name", "email": "same@example.test"}],
    })
    preview = client.post(
        "/imports/preview",
        data={"scope": "bundle", "property_id": str(property_.id), "raw_json": raw},
    )
    assert preview.status_code == 200
    assert "documents[0]: ambiguous match" in preview.text
    assert "contacts[0]: ambiguous match" in preview.text
    assert "Créer un nouveau contact" in preview.text
    applied = client.post(
        "/imports/apply",
        data={
            "scope": "bundle", "property_id": str(property_.id),
            "policy": "fill_empty_only", "selected": "contacts:0",
            "resolution_contacts:0": "create", "raw_json": raw,
        },
    )
    assert applied.status_code == 303
    assert session.exec(select(Contact).where(Contact.display_name == "No exact name")).one()


def test_contact_import_links_property_role_and_document_source(session, database_engine):
    user = User(name="Owner")
    session.add(user)
    session.commit()
    session.refresh(user)
    property_ = Property(kind="apartment", name="Bien", address="Toulouse")
    session.add(property_)
    session.commit()
    session.refresh(property_)
    session.add(PropertyMember(user_id=user.id, property_id=property_.id, role=MemberRole.OWNER))
    document = Document(
        property_id=property_.id, display_name="Bail", original_name="bail.pdf",
        sha256="3" * 64, mime="application/pdf", size_bytes=1,
        category=DocumentCategory.LEASE_TENANTS, uploaded_by=user.id,
    )
    session.add(document)
    session.commit()
    session.refresh(document)
    client = _client(database_engine, session, user)
    raw = json.dumps({
        "schema": "gestion-locative/1",
        "contacts": [{
            "kind": "person", "display_name": "Locataire",
            "roles": [{"role": "tenant", "start_date": "2025-01-01"}],
            "appears_in": [{
                "file_name": "bail.pdf", "role": "tenant", "page": 1,
                "note": "Signataire",
            }],
        }],
    })
    response = client.post(
        "/imports/apply",
        data={
            "scope": "contacts", "property_id": str(property_.id),
            "policy": "fill_empty_only", "selected": "contacts:0", "raw_json": raw,
        },
    )
    assert response.status_code == 303
    link = session.exec(select(DocumentContact)).one()
    assert link.source == DocumentContactSource.AI_IMPORT
    assert link.page_hint == 1


def test_imported_new_property_gets_library_folder_and_filing_folders(session, database_engine):
    """A property created by an import must accept documents like one created by hand."""
    user = User(name="Owner")
    session.add(user)
    session.commit()
    session.refresh(user)
    client = _client(database_engine, session, user)
    raw = json.dumps({
        "schema": "gestion-locative/1",
        "property": {"name": "Bien importé", "kind": "apartment", "address": "Toulouse"},
    })
    response = client.post(
        "/imports/apply",
        data={"raw_json": raw, "scope": "bundle", "policy": "fill_empty_only", "selected": ["property:0"]},
    )
    assert response.status_code == 303

    property_ = session.exec(select(Property).where(Property.name == "Bien importé")).one()
    assert property_.library_dir
    folders = session.exec(select(Folder).where(Folder.property_id == property_.id)).all()
    assert folders, "the filing folder template must be applied"
    property_id = property_.id

    batch = session.exec(select(ImportBatch)).one()
    assert client.post(f"/imports/{batch.id}/undo", data={}).status_code == 303
    session.expire_all()
    assert session.exec(select(Property).where(Property.name == "Bien importé")).first() is None
    assert session.exec(select(Folder).where(Folder.property_id == property_id)).first() is None


def test_imported_contact_shows_its_email_and_phone_and_undo_removes_them(session, database_engine):
    """The contact page lists e-mails and phones from their own tables: the import fills them."""
    user = User(name="Owner")
    session.add(user)
    session.commit()
    session.refresh(user)
    property_ = Property(kind="apartment", name="Bien", address="Toulouse")
    session.add(property_)
    session.commit()
    session.refresh(property_)
    session.add(PropertyMember(user_id=user.id, property_id=property_.id, role=MemberRole.OWNER))
    session.commit()
    client = _client(database_engine, session, user)
    raw = json.dumps({
        "schema": "gestion-locative/1",
        "contacts": [{
            "kind": "organization", "display_name": "Plombier", "organization_name": "Plombier",
            "email": "contact@plombier.example", "phone": "05 61 11 22 33",
            "roles": [{"role": "contractor"}],
        }],
    })
    response = client.post(
        "/imports/apply",
        data={
            "scope": "contacts", "property_id": str(property_.id),
            "policy": "fill_empty_only", "selected": "contacts:0", "raw_json": raw,
        },
    )
    assert response.status_code == 303
    assert session.exec(select(Contact).where(Contact.display_name == "Plombier")).one()
    assert [row.email for row in session.exec(select(ContactEmail)).all()] == ["contact@plombier.example"]
    assert [row.phone for row in session.exec(select(ContactPhone)).all()] == ["05 61 11 22 33"]

    batch = session.exec(select(ImportBatch)).one()
    assert client.post(f"/imports/{batch.id}/undo", data={}).status_code == 303
    session.expire_all()
    assert session.exec(select(Contact)).first() is None
    assert session.exec(select(ContactEmail)).first() is None
    assert session.exec(select(ContactPhone)).first() is None


def test_migration_copies_points_of_previously_imported_contacts(database_engine):
    from app.db import _migration_imported_contact_points

    with Session(database_engine) as session:
        contact = Contact(kind=ContactKind.PERSON, display_name="Ancien import",
                          email="ancien@example.org", phone="06 00 00 00 01")
        session.add(contact)
        session.commit()
    with database_engine.begin() as connection:
        _migration_imported_contact_points(connection)
        _migration_imported_contact_points(connection)  # idempotent
    with Session(database_engine) as session:
        assert [row.email for row in session.exec(select(ContactEmail)).all()] == ["ancien@example.org"]
        assert len(session.exec(select(ContactPhone)).all()) == 1


def test_former_role_is_exported_imported_and_undone(session, database_engine):
    user = User(name="Owner")
    session.add(user)
    session.commit()
    session.refresh(user)
    property_ = Property(kind="parking", name="Parking", address="Toulouse")
    session.add(property_)
    session.commit()
    session.refresh(property_)
    session.add(PropertyMember(user_id=user.id, property_id=property_.id, role=MemberRole.OWNER))
    session.commit()
    contact = create_contact(session, ContactKind.ORGANIZATION, "Parkings du Sud", user.id)
    session.add(ContactProperty(contact_id=contact.id, property_id=property_.id,
                                role=ContactRole.PARKING_MANAGER, former=True))
    session.commit()
    client = _client(database_engine, session, user)
    exported = client.get(f"/properties/{property_.id}/export.json").json()
    assert exported["contacts"][0]["roles"][0]["former"] is True
    assert "former" in json.dumps(client.get("/import/schema").json())

    # An existing current role marked former by an import, then undone.
    role = session.exec(select(ContactProperty)).one()
    role.former = False
    session.add(role)
    session.commit()
    raw = json.dumps({"schema": "gestion-locative/1", "contacts": [{
        "kind": "organization", "display_name": "Parkings du Sud",
        "roles": [{"role": "parking_manager", "former": True}],
    }]})
    data = {"scope": "contacts", "property_id": str(property_.id), "policy": "fill_empty_only",
            "selected": "contacts:0", "raw_json": raw}
    assert client.post("/imports/apply", data=data).status_code == 303
    session.refresh(role)
    assert role.former
    batch = session.exec(select(ImportBatch)).one()
    assert client.post(f"/imports/{batch.id}/undo", data={}).status_code == 303
    session.refresh(role)
    assert not role.former


def test_every_contact_role_can_be_exported(session, database_engine):
    """The export schema lists every role, so a candidate or guarantor never breaks the export."""
    from typing import get_args

    from app.schemas.import_v1 import AppearsIn, RoleAssignment

    every = {r.value for r in ContactRole}
    assert set(get_args(RoleAssignment.model_fields["role"].annotation)) == every
    assert set(get_args(AppearsIn.model_fields["role"].annotation)) == every | {""}
    user = User(name="Owner")
    session.add(user)
    session.commit()
    session.refresh(user)
    property_ = Property(kind="apartment", name="T2", address="Toulouse")
    session.add(property_)
    session.commit()
    session.refresh(property_)
    session.add(PropertyMember(user_id=user.id, property_id=property_.id, role=MemberRole.OWNER))
    for role in (ContactRole.CANDIDATE, ContactRole.GUARANTOR):
        contact = create_contact(session, ContactKind.PERSON, f"Personne {role.value}", user.id)
        session.add(ContactProperty(contact_id=contact.id, property_id=property_.id, role=role))
    session.commit()
    client = _client(database_engine, session, user)
    exported = client.get(f"/properties/{property_.id}/export.json")
    assert exported.status_code == 200
    roles = {r["role"] for c in exported.json()["contacts"] for r in c["roles"]}
    assert roles == {"candidate", "guarantor"}


def test_import_history_shows_property_names_and_french_labels(session, database_engine):
    user = User(name="Owner")
    session.add(user)
    session.commit()
    session.refresh(user)
    property_ = Property(kind="apartment", name="T2 Fictif", address="Toulouse")
    session.add(property_)
    session.commit()
    session.refresh(property_)
    session.add(PropertyMember(user_id=user.id, property_id=property_.id, role=MemberRole.OWNER))
    session.add(ImportBatch(user_id=user.id, property_id=property_.id, scope="bundle", raw_json="{}",
                            summary="3 changement(s)", changes="[]", status="undone"))
    session.commit()
    page = _client(database_engine, session, user).get("/imports").text
    history = page[page.index("Imports déjà faits"):]
    assert "T2 Fictif" in history and "<td>Tout</td>" in history and "3 changements" in history
    assert "bundle" not in history and "undone" not in history and "(s)" not in history
    assert ">annulé<" in history


def test_property_menu_offers_the_json_export_to_owners_only(session, client_for):
    from app.services.properties import create_property, parse_property_form
    from app.services.users import create_user

    owner = create_user(session, "Owner export")
    viewer = create_user(session, "Viewer export")
    values = parse_property_form({"kind": "apartment", "name": "Export", "address": "1 rue A, Toulouse"},
                                 owner, session)
    property_ = create_property(session, owner.id, values)
    session.add(PropertyMember(user_id=viewer.id, property_id=property_.id, role=MemberRole.VIEWER))
    session.commit()
    link = f'href="/properties/{property_.id}/export.json"'
    assert link in client_for(owner).get(f"/properties/{property_.id}").text
    assert link not in client_for(viewer).get(f"/properties/{property_.id}").text
    assert client_for(viewer).get(f"/properties/{property_.id}/export.json").status_code == 404
    assert client_for(owner).get(f"/properties/{property_.id}/export.json").json()["schema"] == "gestion-locative/1"


def test_import_date_put_by_default_counts_as_no_date(session, database_engine):
    """A date that is only the import day is filled by a JSON import that keeps existing values, and
    the bill is still offered in the finances of any year until it is added (DOC-046)."""
    from datetime import date

    from app.services.finances import invoice_candidates

    user = User(name="Owner")
    property_ = Property(kind="apartment", name="Bien", address="Toulouse")
    session.add_all([user, property_])
    session.commit()
    session.add(PropertyMember(user_id=user.id, property_id=property_.id, role=MemberRole.OWNER))
    bill = Document(property_id=property_.id, display_name="Facture", original_name="facture.pdf",
                    sha256="3" * 64, mime="application/pdf", size_bytes=1,
                    category=DocumentCategory.INVOICES_WORKS, uploaded_by=user.id)
    session.add(bill)
    session.commit()
    assert (bill.doc_date, bill.date_is_default) == (date.today(), True)
    last_year = date.today().year - 1
    assert [item["document"].id for item in invoice_candidates(session, property_.id, last_year)] == [bill.id]

    metadata = {"schema": "gestion-locative/1", "documents": [
        {"match": {"document_id": bill.id, "file_name": "facture.pdf"}, "doc_date": f"{last_year}-06-01"}]}
    client = _client(database_engine, session, user)
    applied = client.post("/imports/apply", data={
        "scope": "documents", "property_id": str(property_.id), "policy": "fill_empty_only",
        "selected": "documents:0", "raw_json": json.dumps(metadata)})
    assert applied.status_code == 303
    session.expire_all()
    bill = session.get(Document, bill.id)
    assert (bill.doc_date, bill.date_is_default) == (date(last_year, 6, 1), False)
    assert [item["document"].id for item in invoice_candidates(session, property_.id, last_year)] == [bill.id]
    assert invoice_candidates(session, property_.id, last_year + 1) == []
