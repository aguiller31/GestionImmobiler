import zipfile

from sqlmodel import select

from app.models import (
    ApplicationDocument,
    ChecklistItem,
    Document,
    DocumentCategory,
    LoanApplication,
    Property,
    PropertyKind,
    User,
)
from app.services.applications import (
    approximate_total_cost,
    attach_document,
    checklist_progress,
    compare,
    create_application,
    create_application_zip,
    detach_document,
    get_or_create_section,
)
from app.services.library import resolve


def test_template_application_attach_progress_and_uniqueness(session):
    user = User(name="Alice")
    session.add(user)
    property_ = Property(kind=PropertyKind.APARTMENT, name="Appartement", address="Paris")
    session.add(property_)
    session.commit()
    property_.library_dir = "Appartement"
    session.add(property_)
    session.commit()
    application = create_application(session, property_.id, "Casden", template=True)
    assert checklist_progress(session, application)["total"] == 16

    document = Document(property_id=property_.id, display_name="RIB.pdf", original_name="RIB.pdf",
                        sha256="a" * 64, mime="application/pdf", size_bytes=12,
                        category=DocumentCategory.FINANCING, uploaded_by=user.id)
    session.add(document)
    session.commit()
    section = get_or_create_section(session, application, "Justificatifs bancaires")
    link = attach_document(session, application, document, section)
    assert link.id is not None
    attach_document(session, application, document, section)
    assert len(session.exec(select(ApplicationDocument).where(ApplicationDocument.application_id == application.id)).all()) == 1
    assert detach_document(session, application, document)


def test_waived_and_multiple_documents_progress(session):
    user = User(name="Alice")
    session.add(user)
    property_ = Property(kind=PropertyKind.APARTMENT, name="Appartement", address="Paris")
    session.add(property_)
    session.commit()
    application = create_application(session, property_.id, "LCL", template=True)
    item = session.exec(select(ChecklistItem).where(ChecklistItem.application_id == application.id)).first()
    item.waived = True
    session.add(item)
    session.commit()
    progress = checklist_progress(session, application)
    assert progress["done"] >= 1


def test_document_deletion_cascades_application_link(session, tmp_path):
    user = User(name="Alice")
    session.add(user)
    property_ = Property(kind=PropertyKind.APARTMENT, name="Appartement", address="Paris")
    session.add(property_)
    session.commit()
    application = create_application(session, property_.id, "Boursorama", template=False)
    document = Document(property_id=property_.id, display_name="Identite.pdf", original_name="Identite.pdf",
                        sha256="b" * 64, mime="application/pdf", size_bytes=12,
                        category=DocumentCategory.FINANCING, uploaded_by=user.id)
    session.add(document)
    session.commit()
    attach_document(session, application, document)
    session.delete(document)
    session.commit()
    assert session.exec(select(ApplicationDocument).where(ApplicationDocument.application_id == application.id)).first() is None


def test_comparison_uses_integer_arithmetic(session):
    property_ = Property(kind=PropertyKind.APARTMENT, name="Appartement", address="Paris")
    session.add(property_)
    session.commit()
    application = LoanApplication(property_id=property_.id, bank_name="Casden", amount_cents=200_000,
                                  monthly_payment_cents=1_000, insurance_monthly_cents=100,
                                  duration_months=120)
    session.add(application)
    session.commit()
    assert approximate_total_cost(application) == -68_000
    rows = compare(session, property_.id)
    assert rows[0]["total_cost_cents"] == -68_000


def test_zip_layout_sensitive_toggle_and_collision(session, tmp_path):
    user = User(name="Alice")
    session.add(user)
    property_ = Property(kind=PropertyKind.APARTMENT, name="Appartement", address="Paris")
    session.add(property_)
    session.commit()
    property_.library_dir = "Appartement"
    session.add(property_)
    session.commit()
    application = create_application(session, property_.id, "Crédit Mutuel", template=True)
    section = get_or_create_section(session, application, "Identité")
    for index, sha in enumerate(("c" * 64, "d" * 64)):
        filename = f"RIB-{index}.pdf"
        rel_path = f"{property_.library_dir}/_Non classés/{filename}"
        document = Document(property_id=property_.id, display_name="RIB.pdf", original_name=filename,
                            sha256=sha, mime="application/pdf", size_bytes=12,
                            rel_path=rel_path,
                            file_status="ok",
                            category=DocumentCategory.FINANCING, uploaded_by=user.id,
                            is_sensitive=(index == 0))
        session.add(document)
        session.commit()
        path = resolve(rel_path, tmp_path / "library")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"pdf")
        attach_document(session, application, document, section)
    zip_path, sensitive_count = create_application_zip(
        session, application, tmp_path, False, library_root=tmp_path / "library"
    )
    assert sensitive_count == 0
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
        assert "SOMMAIRE.txt" in names
        assert any(name.startswith("Identité/") for name in names)
