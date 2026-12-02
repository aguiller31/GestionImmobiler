from datetime import date, datetime
from enum import Enum

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlmodel import Field, SQLModel


class PropertyKind(str, Enum):
    APARTMENT = "apartment"
    PARKING = "parking"
    CELLAR = "cellar"
    OTHER = "other"


class MemberRole(str, Enum):
    OWNER = "owner"
    VIEWER = "viewer"


class DocumentCategory(str, Enum):
    ACQUISITION = "Acquisition"
    DIAGNOSTICS = "Diagnostics"
    COPROPRIETE = "Copropriété"
    LEASE_TENANTS = "Bail & locataires"
    INVOICES_WORKS = "Factures & travaux"
    INSURANCE = "Assurance"
    FINANCING = "Financement"
    TAXES = "Impôts"
    PARKING = "Parking"
    OTHER = "Autre"


class EventKind(str, Enum):
    WORKS = "works"
    NOTICE = "notice"
    ASSEMBLY = "assembly"
    INSPECTION = "inspection"
    OTHER = "other"


class LoanStatus(str, Enum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    AGREEMENT = "agreement"
    OFFER = "offer"
    ACCEPTED = "accepted"
    REFUSED = "refused"
    WITHDRAWN = "withdrawn"


class User(SQLModel, table=True):
    __tablename__ = "users"

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(min_length=1, max_length=100)


class Property(SQLModel, table=True):
    __tablename__ = "properties"

    id: int | None = Field(default=None, primary_key=True)
    kind: PropertyKind = Field(
        sa_column=Column(
            SAEnum(
                PropertyKind,
                values_callable=lambda enum: [item.value for item in enum],
                name="property_kind",
            ),
            nullable=False,
        )
    )
    name: str = Field(max_length=150)
    address: str = Field(max_length=300)
    lot: str | None = Field(default=None, max_length=100)
    surface_m2: float | None = Field(default=None)
    floor: str | None = Field(default=None, max_length=50)
    purchase_price_cents: int | None = Field(default=None)
    purchase_date: date | None = Field(default=None)
    notes: str | None = Field(default=None)
    parent_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("properties.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    archived: bool = Field(default=False, index=True)


class Photo(SQLModel, table=True):
    __tablename__ = "photos"

    id: int | None = Field(default=None, primary_key=True)
    property_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("properties.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    room: str = Field(max_length=50)
    caption: str = Field(default="", max_length=500)
    taken_at: datetime | None = Field(default=None)
    sha256: str = Field(max_length=64, index=True)
    mime: str = Field(max_length=50)
    width: int
    height: int
    uploaded_by: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        )
    )
    is_cover: bool = Field(default=False, index=True)


class PropertyMember(SQLModel, table=True):
    __tablename__ = "property_members"

    user_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        )
    )
    property_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("properties.id", ondelete="CASCADE"),
            primary_key=True,
        )
    )
    role: MemberRole = Field(
        sa_column=Column(
            SAEnum(
                MemberRole,
                values_callable=lambda enum: [item.value for item in enum],
                name="member_role",
            ),
            nullable=False,
        )
    )


class KeyInfo(SQLModel, table=True):
    __tablename__ = "key_infos"

    id: int | None = Field(default=None, primary_key=True)
    property_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("properties.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    label: str = Field(max_length=100)
    value: str = Field(max_length=500)
    sort_order: int = Field(default=0)


class Tenant(SQLModel, table=True):
    __tablename__ = "tenants"

    id: int | None = Field(default=None, primary_key=True)
    property_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("properties.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    name: str = Field(max_length=150)
    phone: str | None = Field(default=None, max_length=50)
    email: str | None = Field(default=None, max_length=254)
    rent_cents: int
    charges_cents: int
    deposit_cents: int
    lease_start: date
    lease_end: date | None = Field(default=None)
    notice_date: date | None = Field(default=None)
    notes: str | None = Field(default=None)


class Event(SQLModel, table=True):
    __tablename__ = "events"

    id: int | None = Field(default=None, primary_key=True)
    property_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("properties.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    kind: EventKind = Field(
        sa_column=Column(
            SAEnum(
                EventKind,
                values_callable=lambda enum: [item.value for item in enum],
                name="event_kind",
            ),
            nullable=False,
        )
    )
    date: date
    title: str = Field(max_length=150)
    description: str | None = Field(default=None, max_length=5000)


class Document(SQLModel, table=True):
    __tablename__ = "documents"

    id: int | None = Field(default=None, primary_key=True)
    property_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("properties.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    folder_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("folders.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    display_name: str = Field(max_length=200)
    original_name: str = Field(max_length=255)
    sha256: str = Field(max_length=64, index=True)
    mime: str = Field(max_length=150)
    size_bytes: int
    category: DocumentCategory = Field(
        sa_column=Column(
            SAEnum(
                DocumentCategory,
                values_callable=lambda enum: [item.value for item in enum],
                name="document_category",
            ),
            nullable=False,
        )
    )
    doc_date: date | None = Field(default=None)
    amount_cents: int | None = Field(default=None)
    supplier: str | None = Field(default=None, max_length=200)
    uploaded_by: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        )
    )
    uploaded_at: datetime = Field(
        default_factory=datetime.utcnow,
        sa_column=Column(DateTime, nullable=False),
    )
    notes: str | None = Field(default=None)
    is_sensitive: bool = Field(default=False)


class DocumentText(SQLModel, table=True):
    __tablename__ = "document_text"
    __table_args__ = (
        CheckConstraint("status IN ('ok', 'no_text', 'skipped', 'error')"),
    )

    document_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("documents.id", ondelete="CASCADE"),
            primary_key=True,
        )
    )
    indexed_at: datetime = Field(sa_column=Column(DateTime, nullable=False))
    status: str = Field(max_length=10)


class LoanApplication(SQLModel, table=True):
    __tablename__ = "loan_applications"

    id: int | None = Field(default=None, primary_key=True)
    property_id: int = Field(sa_column=Column(Integer, ForeignKey("properties.id", ondelete="CASCADE"), nullable=False, index=True))
    bank_name: str = Field(max_length=150)
    status: LoanStatus = Field(sa_column=Column(SAEnum(LoanStatus, values_callable=lambda enum: [item.value for item in enum], name="loan_status"), nullable=False, default=LoanStatus.DRAFT))
    amount_cents: int | None = Field(default=None)
    rate_bp: int | None = Field(default=None)
    duration_months: int | None = Field(default=None)
    monthly_payment_cents: int | None = Field(default=None)
    insurance_monthly_cents: int | None = Field(default=None)
    applied_on: date | None = Field(default=None)
    decided_on: date | None = Field(default=None)
    notes: str | None = Field(default=None, max_length=10000)
    archived: bool = Field(default=False)


class ApplicationSection(SQLModel, table=True):
    __tablename__ = "application_sections"
    __table_args__ = (UniqueConstraint("application_id", "name_norm", name="uq_application_section_name"),)

    id: int | None = Field(default=None, primary_key=True)
    application_id: int = Field(sa_column=Column(Integer, ForeignKey("loan_applications.id", ondelete="CASCADE"), nullable=False, index=True))
    name: str = Field(max_length=150)
    name_norm: str = Field(max_length=150, default="")
    sort_order: int = Field(default=0)


class ChecklistItem(SQLModel, table=True):
    __tablename__ = "checklist_items"

    id: int | None = Field(default=None, primary_key=True)
    application_id: int = Field(sa_column=Column(Integer, ForeignKey("loan_applications.id", ondelete="CASCADE"), nullable=False, index=True))
    section_id: int | None = Field(default=None, sa_column=Column(Integer, ForeignKey("application_sections.id", ondelete="SET NULL"), nullable=True, index=True))
    label: str = Field(max_length=300)
    required: bool = Field(default=True)
    waived: bool = Field(default=False)
    sort_order: int = Field(default=0)


class ApplicationDocument(SQLModel, table=True):
    __tablename__ = "application_documents"
    __table_args__ = (UniqueConstraint("application_id", "document_id", name="uq_application_document"),)

    id: int | None = Field(default=None, primary_key=True)
    application_id: int = Field(sa_column=Column(Integer, ForeignKey("loan_applications.id", ondelete="CASCADE"), nullable=False, index=True))
    document_id: int = Field(sa_column=Column(Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True))
    section_id: int | None = Field(default=None, sa_column=Column(Integer, ForeignKey("application_sections.id", ondelete="SET NULL"), nullable=True, index=True))
    checklist_item_id: int | None = Field(default=None, sa_column=Column(Integer, ForeignKey("checklist_items.id", ondelete="SET NULL"), nullable=True, index=True))
    sort_order: int = Field(default=0)


class Folder(SQLModel, table=True):
    __tablename__ = "folders"
    __table_args__ = (
        UniqueConstraint("property_id", "parent_id", "name_norm", name="uq_folder_sibling_name"),
        Index(
            "uq_folder_root_name_norm",
            "property_id",
            "name_norm",
            unique=True,
            sqlite_where=text("parent_id IS NULL"),
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    property_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("properties.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    parent_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("folders.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    name: str = Field(max_length=100)
    name_norm: str = Field(max_length=100)
    sort_order: int = Field(default=0)
    default_category: DocumentCategory | None = Field(
        default=None,
        sa_column=Column(
            SAEnum(
                DocumentCategory,
                values_callable=lambda enum: [item.value for item in enum],
                name="folder_default_category",
            ),
            nullable=True,
        ),
    )
    sensitive_default: bool = Field(default=False)


class Tag(SQLModel, table=True):
    __tablename__ = "tags"

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(max_length=100, unique=True, index=True)


class DocumentTag(SQLModel, table=True):
    __tablename__ = "document_tags"

    document_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("documents.id", ondelete="CASCADE"),
            primary_key=True,
        )
    )
    tag_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("tags.id", ondelete="CASCADE"),
            primary_key=True,
        )
    )
