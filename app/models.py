from datetime import date, datetime

from app.timeutil import utcnow
from enum import Enum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlmodel import Field, SQLModel

from app.inventory_enums import InventoryCategory, InventoryCondition


class PropertyKind(str, Enum):
    APARTMENT = "apartment"
    PARKING = "parking"
    CELLAR = "cellar"
    OTHER = "other"


class MemberRole(str, Enum):
    OWNER = "owner"  # everything, including sharing and merging
    MANAGER = "manager"  # edits everything except sharing
    VIEWER = "viewer"  # read only


class DocumentCategory(str, Enum):
    ACQUISITION = "Acquisition"
    DIAGNOSTICS = "Diagnostics"
    COPROPRIETE = "Copropriété"
    LEASE_TENANTS = "Bail & locataires"
    INVOICES_WORKS = "Factures & travaux"
    # Recurring bills: electricity, gas, water, internet, insurance premiums…
    UTILITY_BILLS = "Factures courantes"
    INSURANCE = "Assurance"
    CERTIFICATES = "Attestations"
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


class InspectionKind(str, Enum):
    ENTRY = "entry"
    EXIT = "exit"


class InspectionStatus(str, Enum):
    DRAFT = "draft"
    FINALIZED = "finalized"


class InspectionMeterKind(str, Enum):
    ELECTRICITY = "electricity"
    WATER_COLD = "water_cold"
    WATER_HOT = "water_hot"
    GAS = "gas"
    OTHER = "other"


class InspectionIssueSeverity(str, Enum):
    MINOR = "minor"
    MODERATE = "moderate"
    MAJOR = "major"


class InspectionIssueResponsibility(str, Enum):
    TENANT = "tenant"
    OWNER = "owner"
    WEAR = "wear"
    UNKNOWN = "unknown"


class InspectionIssueStatus(str, Enum):
    OPEN = "open"
    RESOLVED = "resolved"
    DEDUCTED = "deducted"
    DISMISSED = "dismissed"


class LoanStatus(str, Enum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    AGREEMENT = "agreement"
    OFFER = "offer"
    ACCEPTED = "accepted"
    REFUSED = "refused"
    WITHDRAWN = "withdrawn"


class ContactKind(str, Enum):
    PERSON = "person"
    ORGANIZATION = "organization"


class ContactRole(str, Enum):
    NOTARY = "notary"
    SELLER = "seller"
    BUYER = "buyer"
    TENANT = "tenant"
    FORMER_TENANT = "former_tenant"
    SYNDIC = "syndic"
    INSURER = "insurer"
    BANK = "bank"
    BROKER = "broker"
    AGENCY = "agency"
    CONTRACTOR = "contractor"
    DIAGNOSTICIAN = "diagnostician"
    PARKING_MANAGER = "parking_manager"
    UTILITY = "utility"
    FAMILY = "family"
    CANDIDATE = "candidate"
    GUARANTOR = "guarantor"
    OTHER = "other"


class DocumentContactStatus(str, Enum):
    CONFIRMED = "confirmed"
    SUGGESTED = "suggested"
    REJECTED = "rejected"


class DocumentContactSource(str, Enum):
    MANUAL = "manual"
    AI_IMPORT = "ai_import"
    TEXT_MATCH = "text_match"


class User(SQLModel, table=True):
    __tablename__ = "users"

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(min_length=1, max_length=100)
    # Per-user phone-calls folder (synced from the phone). Empty = call features hidden.
    call_import_dir: str | None = Field(default=None, max_length=500)
    # Landlord postal address printed on rent receipts (quittances).
    postal_address: str | None = Field(default=None, max_length=300)
    # A handwritten signature is saved (user_signatures): known without loading the image, so
    # every page can offer « Avec ma signature » without a query (services/signature.py).
    has_signature: bool = Field(default=False)
    # Profile printed on documents (receipts, leases, letters): « Prénom Nom », phone, e-mail.
    first_name: str | None = Field(default=None, max_length=100)
    last_name: str | None = Field(default=None, max_length=100)
    phone: str | None = Field(default=None, max_length=50)
    email: str | None = Field(default=None, max_length=254)
    # Sign-in (optional): once any user has a password, every page asks to sign in.
    password_hash: str | None = Field(default=None, max_length=300)
    # Base32 secret of the authenticator app (6-digit codes); None = no second factor.
    totp_secret: str | None = Field(default=None, max_length=64)
    # Documents asked of rental candidates and of their guarantor (services/candidate_docs.py).
    # None = the default list.
    candidate_docs_tenant: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    candidate_docs_guarantor: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    # « Mes modèles » (services/user_templates.py): the lease's suggestions and clauses, the
    # letters' defaults and phrases, as this user changed them. None = as the application offers.
    template_prefs: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    # Weekly e-mail summary (services/digest.py): unpaid rents and the week's deadlines, on Mondays.
    weekly_digest: bool = Field(default=False)
    # Agenda reminder to answer a candidate after so many days without news from us (0: none).
    candidate_reply_days: int = Field(default=7)


class Contact(SQLModel, table=True):
    __tablename__ = "contacts"

    id: int | None = Field(default=None, primary_key=True)
    kind: ContactKind = Field(
        sa_column=Column(
            SAEnum(
                ContactKind,
                values_callable=lambda enum: [item.value for item in enum],
                name="contact_kind",
            ),
            nullable=False,
        )
    )
    display_name: str = Field(max_length=200, index=True)
    first_name: str | None = Field(default=None, max_length=100)
    last_name: str | None = Field(default=None, max_length=100)
    # female, male, other or unknown (services/civility.py): « Madame », « Monsieur » in letters.
    gender: str = Field(default="unknown", sa_column=Column(String(10), nullable=False, server_default="unknown"))
    organization_name: str | None = Field(default=None, max_length=200)
    email: str | None = Field(default=None, max_length=254, index=True)
    phone: str | None = Field(default=None, max_length=50)
    address: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=10000)
    # Owner: contacts are private, a user only sees the contacts they own.
    user_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    created_by: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime, nullable=False),
    )
    # Created for a rental candidate (services/candidate_contacts.py): deleted with the candidate
    # unless they become a tenant.
    temporary: bool = Field(default=False, sa_column=Column(Boolean, nullable=False, server_default=text("0")))
    # Last sent to the owner's Nextcloud address book (services/carddav.py).
    carddav_sent_at: datetime | None = Field(default=None)


class ContactAlias(SQLModel, table=True):
    __tablename__ = "contact_aliases"
    __table_args__ = (
        UniqueConstraint("contact_id", "alias_norm", name="uq_contact_alias_norm"),
    )

    id: int | None = Field(default=None, primary_key=True)
    contact_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("contacts.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    alias: str = Field(max_length=200)
    alias_norm: str = Field(max_length=200, index=True)


class ContactProperty(SQLModel, table=True):
    __tablename__ = "contact_properties"
    __table_args__ = (
        UniqueConstraint(
            "contact_id", "property_id", "role", name="uq_contact_property_role"
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    contact_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("contacts.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    property_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("properties.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    role: ContactRole = Field(
        sa_column=Column(
            SAEnum(
                ContactRole,
                values_callable=lambda enum: [item.value for item in enum],
                name="contact_role",
            ),
            nullable=False,
        )
    )
    start_date: date | None = Field(default=None)
    end_date: date | None = Field(default=None)
    notes: str | None = Field(default=None, max_length=2000)
    # The contact no longer holds this role (« ancien syndic »): see services/contact_roles.py.
    former: bool = Field(default=False)


class ContactDocumentRule(SQLModel, table=True):
    """A search of the documents saved on a contact: the documents it finds, now and later, are
    linked to the contact (services/contact_rules.py)."""

    __tablename__ = "contact_document_rules"

    id: int | None = Field(default=None, primary_key=True)
    contact_id: int = Field(
        sa_column=Column(Integer, ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    user_id: int = Field(
        sa_column=Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    # The search, as the fields of the page of all documents (JSON object of non-empty values).
    filters: str = Field(default="{}")
    role: str | None = Field(default=None, max_length=40)
    created_at: datetime = Field(default_factory=utcnow, sa_column=Column(DateTime, nullable=False))


class DocumentContact(SQLModel, table=True):
    __tablename__ = "document_contacts"
    __table_args__ = (
        UniqueConstraint(
            "document_id", "contact_id", "role", name="uq_document_contact_role"
        ),
        Index(
            "uq_document_contact_without_role",
            "document_id",
            "contact_id",
            unique=True,
            sqlite_where=text("role IS NULL"),
        ),
        CheckConstraint(
            "status IN ('confirmed', 'suggested', 'rejected')",
            name="ck_document_contact_status",
        ),
        CheckConstraint(
            "source IN ('manual', 'ai_import', 'text_match')",
            name="ck_document_contact_source",
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    document_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    contact_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("contacts.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    role: ContactRole | None = Field(
        default=None,
        sa_column=Column(
            SAEnum(
                ContactRole,
                values_callable=lambda enum: [item.value for item in enum],
                name="document_contact_role",
            ),
            nullable=True,
        ),
    )
    status: DocumentContactStatus = Field(
        default=DocumentContactStatus.CONFIRMED,
        sa_column=Column(
            SAEnum(
                DocumentContactStatus,
                values_callable=lambda enum: [item.value for item in enum],
                name="document_contact_status",
            ),
            nullable=False,
            default=DocumentContactStatus.CONFIRMED,
        ),
    )
    source: DocumentContactSource = Field(
        default=DocumentContactSource.MANUAL,
        sa_column=Column(
            SAEnum(
                DocumentContactSource,
                values_callable=lambda enum: [item.value for item in enum],
                name="document_contact_source",
            ),
            nullable=False,
            default=DocumentContactSource.MANUAL,
        ),
    )
    page_hint: int | None = Field(default=None, ge=1)
    note: str | None = Field(default=None, max_length=2000)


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
    library_dir: str | None = Field(default=None, max_length=120, unique=True)
    address: str = Field(max_length=300)
    lot: str | None = Field(default=None, max_length=100)
    surface_m2: float | None = Field(default=None)
    floor: str | None = Field(default=None, max_length=50)
    purchase_price_cents: int | None = Field(default=None)
    # Notary fees (« frais de notaire »): an amount, or a share of the price in basis points
    # (750 = 7,5 %); see services/properties.notary_fees.
    notary_fees_cents: int | None = Field(default=None)
    notary_fees_bp: int | None = Field(default=None)
    purchase_date: date | None = Field(default=None)
    is_furnished: bool | None = Field(default=None)
    # Description of the home for its leases (habitat, heating, annexes, equipment… as JSON, with
    # the suggestions ticked): typed once here, it fills every lease (services/lease_doc.py).
    lease_details: str | None = Field(default=None)
    # A parking space closed by walls and a door (« box »): it then has an inventory and check-in reports.
    enclosed: bool = Field(default=False)
    # Rent control (encadrement des loyers), monthly rent per m² excluding charges, in cents.
    rent_reference_cents: int | None = Field(default=None)
    rent_reference_max_cents: int | None = Field(default=None)
    # Legal owner (SCI, indivision…); None: the users personally.
    entity_id: int | None = Field(
        default=None,
        sa_column=Column(Integer, ForeignKey("entities.id", ondelete="SET NULL"), nullable=True),
    )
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


class InventoryRoom(SQLModel, table=True):
    __tablename__ = "inventory_rooms"
    __table_args__ = (
        UniqueConstraint("property_id", "name_norm", name="uq_inventory_room_name"),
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
    name: str = Field(max_length=50)
    name_norm: str = Field(max_length=50)
    sort_order: int = Field(default=0)


class InventoryItem(SQLModel, table=True):
    __tablename__ = "inventory_items"
    __table_args__ = (
        CheckConstraint("quantity >= 0", name="ck_inventory_item_quantity_nonnegative"),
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
    room_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("inventory_rooms.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    label: str = Field(max_length=200)
    label_norm: str = Field(max_length=200)
    category: InventoryCategory = Field(
        sa_column=Column(
            SAEnum(
                InventoryCategory,
                values_callable=lambda enum: [item.value for item in enum],
                name="inventory_category",
            ),
            nullable=False,
        )
    )
    quantity: int = Field(default=1, ge=0)
    brand_model: str | None = Field(default=None, max_length=200)
    condition: InventoryCondition = Field(
        sa_column=Column(
            SAEnum(
                InventoryCondition,
                values_callable=lambda enum: [item.value for item in enum],
                name="inventory_condition",
            ),
            nullable=False,
        )
    )
    purchase_date: date | None = Field(default=None)
    purchase_price_cents: int | None = Field(default=None, ge=0)
    purchase_document_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("documents.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    notes: str | None = Field(default=None, max_length=5000)
    is_active: bool = Field(default=True)
    sort_order: int = Field(default=0)


class InventoryItemPhoto(SQLModel, table=True):
    __tablename__ = "inventory_item_photos"
    __table_args__ = (
        UniqueConstraint("item_id", "photo_id", name="uq_inventory_item_photo"),
    )

    id: int | None = Field(default=None, primary_key=True)
    item_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("inventory_items.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    photo_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("photos.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    sort_order: int = Field(default=0)
    # Crop and drawing for this item (JSON, services/photo_edits.py): the photo file is untouched.
    edits: str | None = Field(default=None)


class Inspection(SQLModel, table=True):
    __tablename__ = "inspections"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('entry', 'exit')", name="ck_inspection_kind"
        ),
        CheckConstraint(
            "status IN ('draft', 'finalized')", name="ck_inspection_status"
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
    tenant_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("tenants.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    kind: InspectionKind = Field(
        sa_column=Column(
            SAEnum(
                InspectionKind,
                values_callable=lambda enum: [item.value for item in enum],
                name="inspection_kind",
            ),
            nullable=False,
        )
    )
    inspection_date: date
    status: InspectionStatus = Field(
        default=InspectionStatus.DRAFT,
        sa_column=Column(
            SAEnum(
                InspectionStatus,
                values_callable=lambda enum: [item.value for item in enum],
                name="inspection_status",
            ),
            nullable=False,
            default=InspectionStatus.DRAFT,
        ),
    )
    is_furnished: bool = Field(default=False)
    linked_entry_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("inspections.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    present_people: str | None = Field(
        default=None, sa_column=Column(Text, nullable=True)
    )
    keys_count: int | None = Field(default=None, ge=0)
    keys_notes: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    general_notes: str | None = Field(
        default=None, sa_column=Column(Text, nullable=True)
    )
    finalized_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=True)
    )
    source_document_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("documents.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    created_by: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime, nullable=False),
    )


class InspectionMeter(SQLModel, table=True):
    __tablename__ = "inspection_meters"

    id: int | None = Field(default=None, primary_key=True)
    inspection_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("inspections.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    kind: InspectionMeterKind = Field(
        sa_column=Column(
            SAEnum(
                InspectionMeterKind,
                values_callable=lambda enum: [item.value for item in enum],
                name="inspection_meter_kind",
            ),
            nullable=False,
        )
    )
    label: str = Field(max_length=100)
    reading: str = Field(sa_column=Column(Text, nullable=False))
    unit: str = Field(default="", max_length=30)


class InspectionRoom(SQLModel, table=True):
    __tablename__ = "inspection_rooms"
    __table_args__ = (
        UniqueConstraint("inspection_id", "name_norm", name="uq_inspection_room_name"),
    )

    id: int | None = Field(default=None, primary_key=True)
    inspection_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("inspections.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    name: str = Field(max_length=100)
    name_norm: str = Field(max_length=100)
    sort_order: int = Field(default=0)
    general_condition: InventoryCondition | None = Field(
        default=None,
        sa_column=Column(
            SAEnum(
                InventoryCondition,
                values_callable=lambda enum: [item.value for item in enum],
                name="inspection_room_condition",
            ),
            nullable=True,
        ),
    )
    notes: str | None = Field(default=None, sa_column=Column(Text, nullable=True))


class InspectionItem(SQLModel, table=True):
    __tablename__ = "inspection_items"
    __table_args__ = (
        CheckConstraint("quantity >= 0", name="ck_inspection_item_quantity"),
    )

    id: int | None = Field(default=None, primary_key=True)
    inspection_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("inspections.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    room_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("inspection_rooms.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    inventory_item_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("inventory_items.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    reference_item_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("inspection_items.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    label: str = Field(max_length=200)
    category: InventoryCategory = Field(
        sa_column=Column(
            SAEnum(
                InventoryCategory,
                values_callable=lambda enum: [item.value for item in enum],
                name="inspection_item_category",
            ),
            nullable=False,
        )
    )
    quantity: int = Field(default=1, ge=0)
    condition: InventoryCondition | None = Field(
        default=None,
        sa_column=Column(
            SAEnum(
                InventoryCondition,
                values_callable=lambda enum: [item.value for item in enum],
                name="inspection_item_condition",
            ),
            nullable=True,
        ),
    )
    checked: bool = Field(default=False)
    comment: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    sort_order: int = Field(default=0)


class InspectionIssue(SQLModel, table=True):
    __tablename__ = "inspection_issues"

    id: int | None = Field(default=None, primary_key=True)
    inspection_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("inspections.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    room_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("inspection_rooms.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    item_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("inspection_items.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    description: str = Field(sa_column=Column(Text, nullable=False))
    severity: InspectionIssueSeverity = Field(
        default=InspectionIssueSeverity.MINOR,
        sa_column=Column(
            SAEnum(
                InspectionIssueSeverity,
                values_callable=lambda enum: [item.value for item in enum],
                name="inspection_issue_severity",
            ),
            nullable=False,
        ),
    )
    responsibility: InspectionIssueResponsibility = Field(
        default=InspectionIssueResponsibility.UNKNOWN,
        sa_column=Column(
            SAEnum(
                InspectionIssueResponsibility,
                values_callable=lambda enum: [item.value for item in enum],
                name="inspection_issue_responsibility",
            ),
            nullable=False,
        ),
    )
    estimated_cost_cents: int | None = Field(default=None, ge=0)
    status: InspectionIssueStatus = Field(
        default=InspectionIssueStatus.OPEN,
        sa_column=Column(
            SAEnum(
                InspectionIssueStatus,
                values_callable=lambda enum: [item.value for item in enum],
                name="inspection_issue_status",
            ),
            nullable=False,
        ),
    )
    note: str | None = Field(default=None, sa_column=Column(Text, nullable=True))


class InspectionPhoto(SQLModel, table=True):
    __tablename__ = "inspection_photos"
    __table_args__ = (
        UniqueConstraint(
            "inspection_id", "room_id", "item_id", "issue_id", "photo_id",
            name="uq_inspection_photo_link",
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    inspection_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("inspections.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    room_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("inspection_rooms.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    item_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("inspection_items.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    issue_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("inspection_issues.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    photo_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("photos.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    caption: str = Field(default="", max_length=500)


class Photo(SQLModel, table=True):
    __tablename__ = "photos"
    __table_args__ = (
        Index(
            "uq_photos_rel_path",
            "rel_path",
            unique=True,
            sqlite_where=text("rel_path IS NOT NULL"),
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
    room: str = Field(max_length=50)
    caption: str = Field(default="", max_length=500)
    taken_at: datetime | None = Field(default=None)
    sha256: str = Field(max_length=64, index=True)
    original_name: str = Field(default="", max_length=255)
    rel_path: str | None = Field(default=None, max_length=1000)
    file_status: str = Field(default="ok", max_length=16)
    size_bytes: int = Field(default=0, ge=0)
    mtime_ns: int | None = Field(default=None)
    trashed_at: datetime | None = Field(default=None, index=True)
    trash_rel_path: str | None = Field(default=None, max_length=1000)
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
    contact_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("contacts.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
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
    # Rent expected by this day of each month (1-31, clamped to short months).
    # None: no payment tracking, no overdue warning.
    rent_due_day: int | None = Field(default=None, ge=1, le=31)
    # First tracked month (first day of it): months before are never flagged.
    rent_tracking_since: date | None = Field(default=None)
    # Revision day set in the lease (only day and month count); None = the lease anniversary.
    revision_date: date | None = Field(default=None)
    # Date of the last rent revision (IRL); None = never revised since lease start.
    last_rent_revision: date | None = Field(default=None)
    # Anniversary on which the landlord chose not to revise the rent.
    revision_skipped_on: date | None = Field(default=None)
    # Day the tenant's home insurance certificate was last received (asked again a year later).
    insurance_checked_on: date | None = Field(default=None)
    # Send by e-mail, automatically, the payment notice before each due date and the receipt
    # once the month is paid.
    auto_notice: bool = Field(default=False)
    auto_receipt: bool = Field(default=False)
    # Return of the deposit: deductions as JSON [{label, cents}], whether the exit inspection
    # matched the entry one, keys handed back, and the day the deposit was paid back.
    deposit_deductions: str | None = Field(default=None)
    deposit_conform: bool = Field(default=True)
    deposit_keys_returned: date | None = Field(default=None)
    deposit_returned_on: date | None = Field(default=None)
    # Tenant portal (« Espace locataire »): SHA-256 of the secret link's token.
    portal_token_hash: str | None = Field(default=None, max_length=64, index=True)
    # The values of the last lease form (JSON): the draft and the lease to sign say the same thing.
    lease_options: str | None = Field(default=None, sa_column=Column(Text, nullable=True))


class RentPayment(SQLModel, table=True):
    """One month of rent for one tenant: checked off by hand when it arrives."""

    __tablename__ = "rent_payments"
    __table_args__ = (
        UniqueConstraint("tenant_id", "month", name="uq_rent_payment_month"),
    )

    id: int | None = Field(default=None, primary_key=True)
    tenant_id: int = Field(
        sa_column=Column(
            Integer, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    month: str = Field(max_length=7)  # "YYYY-MM"
    is_paid: bool = Field(default=False)
    paid_at: datetime | None = Field(default=None)  # naive UTC
    marked_by: int | None = Field(
        default=None,
        sa_column=Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    # Amounts due for the month, copied from the lease when a payment is
    # recorded (receipts and yearly totals stay right after a rent revision).
    # None on rows from before v9: the lease amounts are used.
    rent_cents: int | None = Field(default=None)
    charges_cents: int | None = Field(default=None)
    # Total received for the month (several transfers add up). The month is
    # paid (is_paid) once it reaches rent + charges. None on rows from before
    # v10: a paid month counts as fully received.
    received_cents: int | None = Field(default=None, ge=0)
    # The security deposit asked with the first month of a lease (paid at signing with the
    # rent of the first days); never counted as rent.
    deposit_cents: int | None = Field(default=None, ge=0)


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
    # Optional details: times « HH:MM » (local), where, and who takes part.
    start_time: str | None = Field(default=None, max_length=5)
    end_time: str | None = Field(default=None, max_length=5)
    location: str | None = Field(default=None, max_length=200)
    people: str | None = Field(default=None, max_length=300)


class Document(SQLModel, table=True):
    __tablename__ = "documents"
    __table_args__ = (
        Index(
            "uq_documents_rel_path",
            "rel_path",
            unique=True,
            sqlite_where=text("rel_path IS NOT NULL"),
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
    rel_path: str | None = Field(default=None, max_length=1000)
    file_status: str = Field(default="ok", max_length=16)
    mime: str = Field(max_length=150)
    size_bytes: int
    mtime_ns: int | None = Field(default=None)
    trashed_at: datetime | None = Field(default=None, index=True)
    trash_rel_path: str | None = Field(default=None, max_length=1000)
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
    # True while doc_date is only the import date put in by default (no date was given).
    date_is_default: bool = Field(default=False)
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
        default_factory=utcnow,
        sa_column=Column(DateTime, nullable=False),
    )
    notes: str | None = Field(default=None)
    is_sensitive: bool = Field(default=False)


@event.listens_for(Document, "before_insert")
def _default_document_date(_mapper, _connection, document: Document) -> None:
    """A document imported without a date is dated by its import day, marked as a default."""
    if document.doc_date is None:
        document.doc_date = date.today()
        document.date_is_default = True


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
    bank_contact_id: int | None = Field(default=None, sa_column=Column(Integer, ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True, index=True))
    bank_name: str = Field(max_length=150)
    status: LoanStatus = Field(sa_column=Column(SAEnum(LoanStatus, values_callable=lambda enum: [item.value for item in enum], name="loan_status"), nullable=False, default=LoanStatus.DRAFT))
    amount_cents: int | None = Field(default=None)
    rate_bp: int | None = Field(default=None)
    duration_months: int | None = Field(default=None)
    monthly_payment_cents: int | None = Field(default=None)
    insurance_monthly_cents: int | None = Field(default=None)
    # Borrower insurance as a yearly rate, in thousandths of a percent (0,19 % → 190), either on the
    # remaining capital (decreasing, included in a constant installment) or on the initial capital.
    insurance_rate_mpct: int | None = Field(default=None)
    insurance_on_remaining: bool = Field(default=True)
    disbursed_on: date | None = Field(default=None)  # release of funds: interest of the first, broken period
    fees_cents: int | None = Field(default=None)  # application and guarantee fees, paid at release
    applied_on: date | None = Field(default=None)
    decided_on: date | None = Field(default=None)
    first_payment_on: date | None = Field(default=None)
    notes: str | None = Field(default=None, max_length=10000)
    archived: bool = Field(default=False)


class ListingStatus(str, Enum):
    DRAFT = "draft"
    ONLINE = "online"
    CLOSED = "closed"


class ListingOutcome(str, Enum):
    NONE = "none"
    RENTED = "rented"
    WITHDRAWN = "withdrawn"
    EXPIRED = "expired"


class Listing(SQLModel, table=True):
    __tablename__ = "listings"
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'online', 'closed')", name="ck_listing_status"),
    )

    id: int | None = Field(default=None, primary_key=True)
    property_id: int = Field(sa_column=Column(Integer, ForeignKey("properties.id", ondelete="CASCADE"), nullable=False, index=True))
    platform: str = Field(default="leboncoin", max_length=50)
    name: str = Field(max_length=150)
    title: str = Field(default="", max_length=300)
    description: str = Field(default="", sa_column=Column(Text, nullable=False))
    rent_cents: int | None = Field(default=None, ge=0)
    charges_cents: int | None = Field(default=None, ge=0)
    charges_included: bool = Field(default=False)
    deposit_cents: int | None = Field(default=None, ge=0)
    agency_fees_cents: int | None = Field(default=None, ge=0)
    furnished: bool = Field(default=False)
    surface_m2: float | None = Field(default=None, ge=0)
    rooms_count: int | None = Field(default=None, ge=0)
    bedrooms_count: int | None = Field(default=None, ge=0)
    floor: str | None = Field(default=None, max_length=50)
    energy_class: str | None = Field(default=None, max_length=10)
    ges_class: str | None = Field(default=None, max_length=10)
    available_from: date | None = Field(default=None)
    public_location: str = Field(default="", max_length=200)
    attributes: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    status: ListingStatus = Field(
        default=ListingStatus.DRAFT,
        sa_column=Column(SAEnum(ListingStatus, values_callable=lambda enum: [item.value for item in enum], name="listing_status"), nullable=False, default=ListingStatus.DRAFT),
    )
    based_on_id: int | None = Field(default=None, sa_column=Column(Integer, ForeignKey("listings.id", ondelete="SET NULL"), nullable=True, index=True))
    notes: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    created_by: int | None = Field(default=None, sa_column=Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True))
    created_at: datetime = Field(default_factory=utcnow, sa_column=Column(DateTime, nullable=False))
    updated_at: datetime = Field(default_factory=utcnow, sa_column=Column(DateTime, nullable=False, onupdate=utcnow))


class ListingPhoto(SQLModel, table=True):
    __tablename__ = "listing_photos"
    __table_args__ = (
        UniqueConstraint("listing_id", "photo_id", name="uq_listing_photo"),
        UniqueConstraint("listing_id", "sort_order", name="uq_listing_photo_order"),
    )

    id: int | None = Field(default=None, primary_key=True)
    listing_id: int = Field(sa_column=Column(Integer, ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True))
    photo_id: int = Field(sa_column=Column(Integer, ForeignKey("photos.id", ondelete="CASCADE"), nullable=False, index=True))
    sort_order: int = Field(default=0, ge=0)


class ListingPublication(SQLModel, table=True):
    __tablename__ = "listing_publications"

    id: int | None = Field(default=None, primary_key=True)
    listing_id: int = Field(sa_column=Column(Integer, ForeignKey("listings.id", ondelete="CASCADE"), nullable=False, index=True))
    published_on: date
    ended_on: date | None = Field(default=None)
    external_url: str | None = Field(default=None, max_length=1000)
    rent_cents_at_publication: int = Field(ge=0)
    outcome: ListingOutcome = Field(
        default=ListingOutcome.NONE,
        sa_column=Column(SAEnum(ListingOutcome, values_callable=lambda enum: [item.value for item in enum], name="listing_outcome"), nullable=False, default=ListingOutcome.NONE),
    )
    contacts_count: int | None = Field(default=None, ge=0)
    notes: str | None = Field(default=None, sa_column=Column(Text, nullable=True))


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
    depth_exceeded: bool = Field(default=False)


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


class ImportBatch(SQLModel, table=True):
    __tablename__ = "import_batches"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int | None = Field(
        default=None,
        sa_column=Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    property_id: int | None = Field(
        default=None,
        sa_column=Column(Integer, ForeignKey("properties.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    scope: str = Field(max_length=40)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime, nullable=False, index=True),
    )
    status: str = Field(default="applied", max_length=20)
    raw_json: str = Field(sa_column=Column(Text, nullable=False))
    summary: str = Field(default="", max_length=2000)
    changes: str = Field(default="[]", sa_column=Column(Text, nullable=False))


class InteractionKind(str, Enum):
    CALL = "call"
    EMAIL = "email"
    SMS = "sms"
    VISIT = "visit"
    LETTER = "letter"
    NOTE = "note"


class InteractionDirection(str, Enum):
    INCOMING = "incoming"
    OUTGOING = "outgoing"
    MISSED = "missed"
    NONE = "none"


class InteractionSource(str, Enum):
    MANUAL = "manual"
    CALL_IMPORT = "call_import"
    GMAIL = "gmail"


def _fk(target: str, ondelete: str, *, nullable: bool, index: bool = True) -> Column:
    return Column(
        Integer, ForeignKey(target, ondelete=ondelete), nullable=nullable, index=index
    )


class ContactEmail(SQLModel, table=True):
    __tablename__ = "contact_emails"
    __table_args__ = (
        UniqueConstraint("contact_id", "email_norm", name="uq_contact_email_norm"),
    )

    id: int | None = Field(default=None, primary_key=True)
    contact_id: int = Field(sa_column=_fk("contacts.id", "CASCADE", nullable=False))
    email: str = Field(max_length=254)
    email_norm: str = Field(max_length=254, index=True)


class ContactPhone(SQLModel, table=True):
    __tablename__ = "contact_phones"
    __table_args__ = (
        UniqueConstraint("contact_id", "phone_norm", name="uq_contact_phone_norm"),
    )

    id: int | None = Field(default=None, primary_key=True)
    contact_id: int = Field(sa_column=_fk("contacts.id", "CASCADE", nullable=False))
    phone: str = Field(max_length=50)
    phone_norm: str = Field(max_length=32, index=True)


class Interaction(SQLModel, table=True):
    __tablename__ = "interactions"
    __table_args__ = (
        Index(
            "uq_interaction_external",
            "source",
            "external_id",
            "contact_id",
            unique=True,
            sqlite_where=text("external_id IS NOT NULL"),
        ),
        Index("ix_interactions_contact_date", "contact_id", "occurred_at"),
        Index("ix_interactions_property_date", "property_id", "occurred_at"),
        CheckConstraint(
            "kind IN ('call', 'email', 'sms', 'visit', 'letter', 'note')",
            name="ck_interaction_kind",
        ),
        CheckConstraint(
            "direction IN ('incoming', 'outgoing', 'missed', 'none')",
            name="ck_interaction_direction",
        ),
        CheckConstraint(
            "source IN ('manual', 'call_import', 'gmail')",
            name="ck_interaction_source",
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    contact_id: int = Field(sa_column=_fk("contacts.id", "CASCADE", nullable=False))
    property_id: int | None = Field(
        default=None,
        sa_column=_fk("properties.id", "SET NULL", nullable=True, index=False),
    )
    kind: str = Field(sa_column=Column(String(16), nullable=False))
    direction: str = Field(
        default="none", sa_column=Column(String(16), nullable=False, default="none")
    )
    occurred_at: datetime = Field(sa_column=Column(DateTime, nullable=False))
    duration_seconds: int | None = Field(default=None)
    subject: str | None = Field(default=None, max_length=500)
    summary: str | None = Field(default=None, max_length=10000)
    source: str = Field(
        default="manual", sa_column=Column(String(16), nullable=False, default="manual")
    )
    external_id: str | None = Field(default=None, max_length=998)
    thread_ref: str | None = Field(default=None, max_length=64)
    has_attachments: bool = Field(default=False)
    mail_account_id: int | None = Field(
        default=None,
        sa_column=_fk("mail_accounts.id", "SET NULL", nullable=True, index=False),
    )
    created_by: int | None = Field(
        default=None, sa_column=_fk("users.id", "SET NULL", nullable=True, index=False)
    )
    created_at: datetime = Field(default_factory=utcnow)


class InteractionDocument(SQLModel, table=True):
    __tablename__ = "interaction_documents"

    interaction_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("interactions.id", ondelete="CASCADE"),
            primary_key=True,
        )
    )
    document_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("documents.id", ondelete="CASCADE"),
            primary_key=True,
            index=True,
        )
    )


class MailAccount(SQLModel, table=True):
    """IMAP account settings of one user. The Gmail app password is either stored
    here (entered by the user, never displayed back) or read from the environment
    variable whose NAME is in ``password_env``."""

    __tablename__ = "mail_accounts"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(sa_column=_fk("users.id", "CASCADE", nullable=False))
    label: str = Field(max_length=100)
    imap_host: str = Field(default="imap.gmail.com", max_length=255)
    username: str = Field(max_length=254)
    password_env: str = Field(default="", max_length=100)
    app_password: str | None = Field(default=None, max_length=200)
    folder: str = Field(default="[Gmail]/All Mail", max_length=255)
    smtp_host: str | None = Field(default=None, max_length=255)  # "host[:port]"; empty = from imap_host
    auto_sync: bool = Field(default=True)
    last_sync_at: datetime | None = Field(default=None)
    last_error: str | None = Field(default=None, max_length=500)
    last_error_at: datetime | None = Field(default=None)


class ActivityLog(SQLModel, table=True):
    """What a user did on a property (upload, edit, delete...), for the timeline."""

    __tablename__ = "activity_log"
    __table_args__ = (Index("ix_activity_log_property_date", "property_id", "occurred_at"),)

    id: int | None = Field(default=None, primary_key=True)
    property_id: int = Field(sa_column=_fk("properties.id", "CASCADE", nullable=False, index=False))
    user_id: int | None = Field(
        default=None, sa_column=_fk("users.id", "SET NULL", nullable=True, index=False)
    )
    occurred_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime, nullable=False)
    )
    action: str = Field(max_length=32)
    label: str = Field(max_length=300)
    target_type: str | None = Field(default=None, max_length=20)
    target_id: int | None = Field(default=None)


class RentRevision(SQLModel, table=True):
    """Annual rent revision of a lease, based on the IRL index (INSEE)."""

    __tablename__ = "rent_revisions"

    id: int | None = Field(default=None, primary_key=True)
    tenant_id: int = Field(sa_column=_fk("tenants.id", "CASCADE", nullable=False))
    effective_date: date
    old_rent_cents: int
    new_rent_cents: int
    irl_old: float | None = Field(default=None)
    irl_new: float | None = Field(default=None)
    # Quarter (1-4) and year of the new index, and the charges then: printed on the letter.
    irl_quarter: int | None = Field(default=None)
    irl_year: int | None = Field(default=None)
    charges_cents: int | None = Field(default=None)
    created_by: int | None = Field(
        default=None, sa_column=_fk("users.id", "SET NULL", nullable=True, index=False)
    )


class ExpenseCategory(str, Enum):
    WORKS = "works"
    CONDO_FEES = "condo_fees"
    PROPERTY_TAX = "property_tax"
    INSURANCE = "insurance"
    UTILITIES = "utilities"
    LOAN_INTEREST = "loan_interest"
    MANAGEMENT = "management"
    OTHER = "other"


class Expense(SQLModel, table=True):
    """Money spent on a property (works, condo fees, taxes...), for the yearly summary."""

    __tablename__ = "expenses"
    __table_args__ = (Index("ix_expenses_property_date", "property_id", "spent_on"),)

    id: int | None = Field(default=None, primary_key=True)
    property_id: int = Field(sa_column=_fk("properties.id", "CASCADE", nullable=False, index=False))
    spent_on: date
    category: ExpenseCategory = Field(
        sa_column=Column(
            SAEnum(
                ExpenseCategory,
                values_callable=lambda enum: [item.value for item in enum],
                name="expense_category",
            ),
            nullable=False,
        )
    )
    label: str = Field(max_length=200)
    amount_cents: int = Field(ge=0)
    # Charges the landlord can ask back from the tenant (charges récupérables).
    recoverable: bool = Field(default=False)
    # Deductible share in basis points (10 000 = 100 %); None: automatic, from the category and
    # the property's regime (services/deductibility.py).
    deductible_bp: int | None = Field(default=None)
    company: str | None = Field(default=None, max_length=200)
    company_address: str | None = Field(default=None, max_length=300)
    notes: str | None = Field(default=None)
    document_id: int | None = Field(
        default=None, sa_column=_fk("documents.id", "SET NULL", nullable=True, index=False)
    )
    # A payment recorded from an insurance or subscription of the property.
    contract_id: int | None = Field(
        default=None, sa_column=_fk("property_contracts.id", "SET NULL", nullable=True, index=False)
    )
    created_by: int | None = Field(
        default=None, sa_column=_fk("users.id", "SET NULL", nullable=True, index=False)
    )


# Documents that are bills: listed on « Factures » and offered as expenses.
INVOICE_CATEGORIES = (DocumentCategory.INVOICES_WORKS, DocumentCategory.UTILITY_BILLS)


class Task(SQLModel, table=True):
    """Something to do about a property ("faire ramoner", "relancer le syndic"...)."""

    __tablename__ = "tasks"

    id: int | None = Field(default=None, primary_key=True)
    property_id: int = Field(sa_column=_fk("properties.id", "CASCADE", nullable=False))
    title: str = Field(max_length=200)
    due_date: date | None = Field(default=None)
    due_time: str | None = Field(default=None, max_length=5)  # « HH:MM », local
    location: str | None = Field(default=None, max_length=200)
    people: str | None = Field(default=None, max_length=300)
    notes: str | None = Field(default=None, max_length=2000)
    done_at: datetime | None = Field(default=None)  # naive UTC
    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime, nullable=False)
    )
    created_by: int | None = Field(
        default=None, sa_column=_fk("users.id", "SET NULL", nullable=True, index=False)
    )


class ChargeSettlement(SQLModel, table=True):
    """Yearly regularisation of the recoverable charges of one lease: the
    tenant's share of the actual charges minus the provisions paid.
    Positive balance: the tenant owes it; negative: the landlord refunds it."""

    __tablename__ = "charge_settlements"
    __table_args__ = (UniqueConstraint("tenant_id", "year", name="uq_charge_settlement_year"),)

    id: int | None = Field(default=None, primary_key=True)
    tenant_id: int = Field(sa_column=_fk("tenants.id", "CASCADE", nullable=False))
    year: int
    charges_share_cents: int
    provisions_cents: int
    balance_cents: int
    settled_at: datetime | None = Field(default=None)  # naive UTC, when paid/refunded
    created_by: int | None = Field(
        default=None, sa_column=_fk("users.id", "SET NULL", nullable=True, index=False)
    )
    # The first (partial) year of a lease left to the next year's regularisation, which then
    # covers both (services/charges.py): no amount is kept on this row.
    deferred: bool = Field(default=False, sa_column=Column(Boolean, nullable=False, server_default="0"))


class CalendarAccount(SQLModel, table=True):
    """Nextcloud (CalDAV) calendar of one user: events, deadlines and tasks of
    the user's properties are copied there. The app password is never shown
    back once saved."""

    __tablename__ = "calendar_accounts"
    __table_args__ = (UniqueConstraint("user_id", name="uq_calendar_account_user"),)

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(sa_column=_fk("users.id", "CASCADE", nullable=False))
    server_url: str = Field(max_length=500)
    username: str = Field(max_length=254)
    app_password: str | None = Field(default=None, max_length=200)
    events_calendar: str = Field(default="Gestion immobilière", max_length=100)
    tasks_calendar: str = Field(default="Gestion immobilière", max_length=100)
    events_href: str | None = Field(default=None, max_length=1000)  # resolved by the sync
    tasks_href: str | None = Field(default=None, max_length=1000)
    sync_events: bool = Field(default=True)
    sync_deadlines: bool = Field(default=True)
    sync_tasks: bool = Field(default=True)
    # Accept a self-signed / unknown HTTPS certificate (local servers).
    allow_insecure_tls: bool = Field(default=False)
    app_url: str | None = Field(default=None, max_length=500)  # links back to the app
    # Address book contacts are sent to (services/carddav.py); None: Nextcloud's « Contacts ».
    contacts_addressbook: str | None = Field(default=None, max_length=100)
    contacts_href: str | None = Field(default=None, max_length=1000)  # resolved when first sending
    last_sync_at: datetime | None = Field(default=None)
    last_error: str | None = Field(default=None, max_length=500)
    last_error_at: datetime | None = Field(default=None)


class CalendarItem(SQLModel, table=True):
    """One event or task copied to a user's Nextcloud calendar, to update or
    remove it later and to notice changes made in Nextcloud (etag)."""

    __tablename__ = "calendar_items"
    __table_args__ = (UniqueConstraint("account_id", "uid", name="uq_calendar_item_uid"),)

    id: int | None = Field(default=None, primary_key=True)
    account_id: int = Field(sa_column=_fk("calendar_accounts.id", "CASCADE", nullable=False))
    uid: str = Field(max_length=200)
    kind: str = Field(max_length=20)  # event, deadline, task
    href: str = Field(max_length=1000)
    etag: str | None = Field(default=None, max_length=200)
    content_hash: str = Field(max_length=64)
    synced_at: datetime | None = Field(default=None)


class UserSession(SQLModel, table=True):
    """A signed-in browser or phone. Only a hash of the cookie token is stored."""

    __tablename__ = "user_sessions"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(sa_column=_fk("users.id", "CASCADE", nullable=False))
    token_hash: str = Field(max_length=64, unique=True, index=True)
    device: str | None = Field(default=None, max_length=200)
    created_at: datetime = Field(default_factory=utcnow)  # naive UTC
    last_seen_at: datetime = Field(default_factory=utcnow)


class Passkey(SQLModel, table=True):
    """A passkey (WebAuthn credential) that signs a user in without a password."""

    __tablename__ = "passkeys"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(sa_column=_fk("users.id", "CASCADE", nullable=False))
    credential_id: str = Field(max_length=700, unique=True, index=True)  # base64url
    public_key: str = Field(max_length=1200)  # PEM
    sign_count: int = 0
    name: str = Field(default="Clé d’accès", max_length=100)
    created_at: datetime = Field(default_factory=utcnow)  # naive UTC
    last_used_at: datetime | None = None


class RentMailing(SQLModel, table=True):
    """A payment notice or a receipt sent by e-mail (history, and no double sending)."""

    __tablename__ = "rent_mailings"
    __table_args__ = (Index("ix_rent_mailings_tenant_month", "tenant_id", "month", "kind"),)

    id: int | None = Field(default=None, primary_key=True)
    tenant_id: int = Field(sa_column=_fk("tenants.id", "CASCADE", nullable=False, index=False))
    month: str = Field(max_length=7)  # YYYY-MM
    kind: str = Field(max_length=10)  # notice, receipt, reminder
    recipient: str = Field(max_length=254)
    sent_at: datetime = Field(default_factory=utcnow)  # naive UTC
    sent_by: int | None = Field(default=None, sa_column=_fk("users.id", "SET NULL", nullable=True, index=False))
    automatic: bool = Field(default=False)


class PushSubscription(SQLModel, table=True):
    """A browser (phone or computer) that accepted notifications for a user."""

    __tablename__ = "push_subscriptions"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(sa_column=_fk("users.id", "CASCADE", nullable=False))
    endpoint: str = Field(max_length=1000, unique=True, index=True)
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)
    device: str | None = Field(default=None, max_length=200)
    created_at: datetime = Field(default_factory=utcnow)  # naive UTC
    last_used_at: datetime | None = None


class BankTransaction(SQLModel, table=True):
    """A bank statement credit recorded as a rent payment (to never record it twice)."""

    __tablename__ = "bank_transactions"
    __table_args__ = (UniqueConstraint("user_id", "fingerprint", name="uq_bank_transaction"),)

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(sa_column=_fk("users.id", "CASCADE", nullable=False))
    fingerprint: str = Field(max_length=64)
    booked_on: date
    amount_cents: int
    label: str = Field(max_length=300)
    tenant_id: int | None = Field(default=None, sa_column=_fk("tenants.id", "SET NULL", nullable=True, index=False))
    month: str = Field(max_length=7)
    recorded_at: datetime = Field(default_factory=utcnow)


class LeaseGuarantee(SQLModel, table=True):
    """What secures a lease: a guarantor (caution solidaire), a Visale visa, or an unpaid-rent
    insurance (GLI)."""

    __tablename__ = "lease_guarantees"

    id: int | None = Field(default=None, primary_key=True)
    tenant_id: int = Field(sa_column=_fk("tenants.id", "CASCADE", nullable=False))
    kind: str = Field(max_length=10)  # person, visale, gli
    name: str = Field(max_length=150)  # guarantor, or insurer
    reference: str | None = Field(default=None, max_length=100)  # visa or policy number
    email: str | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, max_length=50)
    address: str | None = Field(default=None, max_length=300)
    limit_cents: int | None = Field(default=None)  # amount guaranteed, if limited
    ends_on: date | None = Field(default=None)
    notes: str | None = Field(default=None, max_length=1000)
    # The guarantor's contact (made when a candidate becomes the tenant), for their exchanges.
    contact_id: int | None = Field(default=None, sa_column=_fk("contacts.id", "SET NULL", nullable=True, index=False))


class Candidate(SQLModel, table=True):
    """Someone applying to rent a property (no document stored: see services/candidates.py)."""

    __tablename__ = "candidates"

    id: int | None = Field(default=None, primary_key=True)
    property_id: int = Field(sa_column=_fk("properties.id", "CASCADE", nullable=False))
    name: str = Field(max_length=150)
    email: str | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, max_length=50)
    status: str = Field(default="new", max_length=12)
    visit_at: datetime | None = Field(default=None)
    income_cents: int | None = Field(default=None)
    # Key of services/candidate_docs.OCCUPATIONS (student, CDD…): adapts the e-mails.
    occupation: str | None = Field(default=None, max_length=120)  # comma-separated situations
    guarantee: str | None = Field(default=None, max_length=10)
    dossier_url: str | None = Field(default=None, max_length=300)
    # JSON list of the documents checked, as keys of services/candidate_docs.py (no file stored).
    checklist: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    notes: str | None = Field(default=None, max_length=2000)
    # The lease created when the candidate was retained.
    tenant_id: int | None = Field(default=None, sa_column=_fk("tenants.id", "SET NULL", nullable=True, index=False))
    # Their contact, for the e-mails and calls of « Échanges » (services/candidate_contacts.py).
    contact_id: int | None = Field(default=None, sa_column=_fk("contacts.id", "SET NULL", nullable=True, index=False))
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class CandidateGuarantor(SQLModel, table=True):
    """A guarantor (caution personne physique) offered by a rental candidate: the documents
    stay with the candidate, only these details and the checks are kept."""

    __tablename__ = "candidate_guarantors"

    id: int | None = Field(default=None, primary_key=True)
    candidate_id: int = Field(sa_column=_fk("candidates.id", "CASCADE", nullable=False))
    name: str = Field(max_length=150)
    relation: str | None = Field(default=None, max_length=60)  # « mère », « oncle »…
    income_cents: int | None = Field(default=None)  # net monthly income
    email: str | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, max_length=50)


class CoTenant(SQLModel, table=True):
    """A co-tenant on a shared lease (colocation), with their share of the rent."""

    __tablename__ = "cotenants"

    id: int | None = Field(default=None, primary_key=True)
    tenant_id: int = Field(sa_column=_fk("tenants.id", "CASCADE", nullable=False))
    name: str = Field(max_length=150)
    email: str | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, max_length=50)
    share_bp: int | None = Field(default=None)  # share of rent + charges, basis points
    joined_on: date | None = Field(default=None)
    left_on: date | None = Field(default=None)


class Booking(SQLModel, table=True):
    """A short-term stay (Airbnb, Booking.com, direct…)."""

    __tablename__ = "bookings"

    id: int | None = Field(default=None, primary_key=True)
    property_id: int = Field(sa_column=_fk("properties.id", "CASCADE", nullable=False))
    guest: str = Field(max_length=150)
    platform: str = Field(default="Direct", max_length=30)
    check_in: date
    check_out: date
    guests: int | None = Field(default=None)
    amount_cents: int  # paid by the guest
    fees_cents: int | None = Field(default=None)  # platform commission
    tourist_tax_cents: int | None = Field(default=None)
    notes: str | None = Field(default=None, max_length=1000)


class Diagnostic(SQLModel, table=True):
    """A technical diagnostic of a property (DPE, electricity, gas, ERP…) and its validity."""

    __tablename__ = "diagnostics"

    id: int | None = Field(default=None, primary_key=True)
    property_id: int = Field(sa_column=_fk("properties.id", "CASCADE", nullable=False))
    kind: str = Field(max_length=20)
    done_on: date
    valid_until: date | None = Field(default=None)  # None: no expiry
    dpe_class: str | None = Field(default=None, max_length=1)  # A to G, DPE only
    notes: str | None = Field(default=None, max_length=500)
    # The report among the property's documents.
    document_id: int | None = Field(default=None, sa_column=_fk("documents.id", "SET NULL", nullable=True, index=False))


class MaintenanceContract(SQLModel, table=True):
    """A recurring maintenance (boiler, chimney sweeping, gutters…): the app creates the task
    a month before each due date."""

    __tablename__ = "maintenance_contracts"

    id: int | None = Field(default=None, primary_key=True)
    property_id: int = Field(sa_column=_fk("properties.id", "CASCADE", nullable=False))
    label: str = Field(max_length=150)
    company: str | None = Field(default=None, max_length=150)
    phone: str | None = Field(default=None, max_length=50)
    every_months: int = Field(default=12)
    next_due: date
    cost_cents: int | None = Field(default=None)
    notes: str | None = Field(default=None, max_length=1000)
    last_task_id: int | None = Field(default=None, sa_column=_fk("tasks.id", "SET NULL", nullable=True, index=False))


class InsuranceClaim(SQLModel, table=True):
    """A claim to the property's insurer (water damage, fire, theft…) and its follow-up."""

    __tablename__ = "insurance_claims"

    id: int | None = Field(default=None, primary_key=True)
    property_id: int = Field(sa_column=_fk("properties.id", "CASCADE", nullable=False))
    kind: str = Field(max_length=20)
    title: str = Field(max_length=200)
    occurred_on: date
    declared_on: date | None = Field(default=None)
    insurer: str | None = Field(default=None, max_length=150)
    reference: str | None = Field(default=None, max_length=100)
    status: str = Field(default="open", max_length=20)
    claimed_cents: int | None = Field(default=None)
    paid_cents: int | None = Field(default=None)
    notes: str | None = Field(default=None, max_length=2000)


class ApiToken(SQLModel, table=True):
    """A read-only API key of a user. Only a SHA-256 of the key is stored."""

    __tablename__ = "api_tokens"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(sa_column=_fk("users.id", "CASCADE", nullable=False))
    label: str = Field(max_length=100)
    token_hash: str = Field(max_length=64, unique=True, index=True)
    created_at: datetime = Field(default_factory=utcnow)
    last_used_at: datetime | None = Field(default=None)


class Webhook(SQLModel, table=True):
    """An address the app calls (signed POST) at each change on the user's properties."""

    __tablename__ = "webhooks"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(sa_column=_fk("users.id", "CASCADE", nullable=False))
    url: str = Field(max_length=500)
    secret: str = Field(max_length=64)
    created_at: datetime = Field(default_factory=utcnow)
    last_status: str | None = Field(default=None, max_length=100)


class Entity(SQLModel, table=True):
    """Who legally owns properties: an SCI, an indivision… (none: the user personally)."""

    __tablename__ = "entities"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(sa_column=_fk("users.id", "CASCADE", nullable=False))
    name: str = Field(max_length=150)
    kind: str = Field(default="sci_ir", max_length=20)
    siren: str | None = Field(default=None, max_length=14)
    address: str | None = Field(default=None, max_length=300)


class UserSignature(SQLModel, table=True):
    """Scanned handwritten signature of a user, printed on the documents they generate
    (receipts, notices, leases…). A small JPEG kept apart so pages never load it."""

    __tablename__ = "user_signatures"

    user_id: int = Field(sa_column=Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True))
    jpeg: bytes = Field(sa_column=Column(LargeBinary, nullable=False))
    width: int
    height: int
    updated_at: datetime = Field(default_factory=utcnow)


class BankAccount(SQLModel, table=True):
    """A bank account of a user (services/bank_accounts.py), whose details are given in the
    e-mails asking for a payment, with the RIB document of the bank attached when there is one
    (kept here, small: a PDF or an image)."""

    __tablename__ = "bank_accounts"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(sa_column=_fk("users.id", "CASCADE", nullable=False))
    label: str = Field(max_length=80)
    holder: str = Field(max_length=150)
    iban: str = Field(max_length=34)  # without spaces, upper case
    bic: str | None = Field(default=None, max_length=11)
    bank: str | None = Field(default=None, max_length=120)
    is_default: bool = Field(default=False)
    doc: bytes | None = Field(default=None, sa_column=Column(LargeBinary, nullable=True))
    doc_name: str | None = Field(default=None, max_length=200)
    doc_mime: str | None = Field(default=None, max_length=60)
    created_at: datetime = Field(default_factory=utcnow)


class Checklist(SQLModel, table=True):
    """A user's own list of things to do and to bring for one kind of appointment (lease signing,
    inspections, visits…), in place of the application's list (services/checklists.py)."""

    __tablename__ = "checklists"
    __table_args__ = (UniqueConstraint("user_id", "kind", name="uq_checklist_user_kind"),)

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(sa_column=_fk("users.id", "CASCADE", nullable=False))
    kind: str = Field(max_length=20)
    items: str = Field(sa_column=Column(Text, nullable=False))  # JSON [{"text", "bring"}]
    updated_at: datetime = Field(default_factory=utcnow)


class ChecklistRun(SQLModel, table=True):
    """What a user ticked for one appointment of the agenda (``ref``: its uid, « event-12 »),
    and the list chosen for it when not the one guessed (``kind`` « none »: no list)."""

    __tablename__ = "checklist_runs"
    __table_args__ = (UniqueConstraint("user_id", "ref", name="uq_checklist_run_user_ref"),)

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(sa_column=_fk("users.id", "CASCADE", nullable=False))
    ref: str = Field(max_length=80)
    kind: str | None = Field(default=None, max_length=20)
    done: str | None = Field(default=None, sa_column=Column(Text, nullable=True))  # JSON [text]
    updated_at: datetime = Field(default_factory=utcnow)


class AccessItem(SQLModel, table=True):
    """A key, badge or remote of a property, and who holds it (a tenant, or the landlord)."""

    __tablename__ = "access_items"

    id: int | None = Field(default=None, primary_key=True)
    property_id: int = Field(sa_column=_fk("properties.id", "CASCADE", nullable=False))
    kind: str = Field(default="key", max_length=12)
    label: str | None = Field(default=None, max_length=120)
    quantity: int = Field(default=1, ge=1)
    tenant_id: int | None = Field(default=None, sa_column=_fk("tenants.id", "SET NULL", nullable=True))
    handed_on: date | None = Field(default=None)
    returned_on: date | None = Field(default=None)
    notes: str | None = Field(default=None, max_length=500)


class PropertyContract(SQLModel, table=True):
    """An insurance or a utility subscription of a property (home insurance for the owner,
    unpaid rent, electricity, gas, water, internet…), with its key details and document."""

    __tablename__ = "property_contracts"

    id: int | None = Field(default=None, primary_key=True)
    property_id: int = Field(sa_column=_fk("properties.id", "CASCADE", nullable=False))
    kind: str = Field(max_length=20)
    provider: str = Field(max_length=150)
    contract_number: str | None = Field(default=None, max_length=100)
    start_on: date | None = Field(default=None)
    renewal_on: date | None = Field(default=None)  # yearly due date (échéance)
    end_on: date | None = Field(default=None)  # terminated
    cost_cents: int | None = Field(default=None)
    cost_period: str = Field(default="month", max_length=5)  # month or year
    paid_by: str = Field(default="landlord", max_length=10)  # landlord or tenant
    # Only while the property is empty (subscriptions taken between two tenants).
    vacancy_only: bool = Field(default=False)
    phone: str | None = Field(default=None, max_length=50)
    website: str | None = Field(default=None, max_length=300)
    key_info: str | None = Field(default=None, max_length=2000)  # cover, excess, meter numbers…
    document_id: int | None = Field(default=None, sa_column=_fk("documents.id", "SET NULL", nullable=True, index=False))


class Letter(SQLModel, table=True):
    """A message prepared in « Courriers »: an acceptance or a refusal for a candidate, a notice
    (congé) for a tenant. Its text is generated from the options ticked (JSON); ``subject`` and
    ``body`` hold a text retouched by hand, if any. A template (``is_template``) has no recipient
    and serves as the starting point of new letters; a lease template holds lease form options."""

    __tablename__ = "letters"

    id: int | None = Field(default=None, primary_key=True)
    owner_id: int = Field(sa_column=_fk("users.id", "CASCADE", nullable=False))
    kind: str = Field(max_length=12)  # accept, refuse, received, visit, free, notice, lease
    title: str = Field(max_length=150)
    property_id: int | None = Field(default=None, sa_column=_fk("properties.id", "CASCADE", nullable=True))
    tenant_id: int | None = Field(default=None, sa_column=_fk("tenants.id", "CASCADE", nullable=True))
    # Deleted with the candidate (three months after a refusal, as the CNIL recommends).
    candidate_id: int | None = Field(default=None, sa_column=_fk("candidates.id", "CASCADE", nullable=True))
    # Any other contact (message written from their « Échanges »).
    contact_id: int | None = Field(default=None, sa_column=_fk("contacts.id", "CASCADE", nullable=True))
    # A recipient typed by hand (« Autre »), who is in none of the lists: name (an empty string
    # means « Autre » was chosen but not filled in yet), postal address and e-mail.
    other_name: str | None = Field(default=None, max_length=200)
    other_address: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    other_email: str | None = Field(default=None, max_length=254)
    options: str = Field(default="{}", sa_column=Column(Text, nullable=False, server_default="{}"))
    subject: str | None = Field(default=None, max_length=200)
    body: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    is_template: bool = Field(default=False, index=True)
    status: str = Field(default="draft", max_length=8)  # draft or sent
    sent_on: date | None = Field(default=None)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class TemplateShare(SQLModel, table=True):
    """Templates of « Mes modèles » sent by a user to another one (services/template_sharing.py):
    a copy of the parts chosen when sent (``payload``, JSON), offered to the recipient who adds
    them to their own, replaces theirs or ignores them; the row goes once answered."""

    __tablename__ = "template_shares"

    id: int | None = Field(default=None, primary_key=True)
    from_user_id: int = Field(sa_column=_fk("users.id", "CASCADE", nullable=False))
    to_user_id: int = Field(sa_column=_fk("users.id", "CASCADE", nullable=False))
    payload: str = Field(default="{}", sa_column=Column(Text, nullable=False, server_default="{}"))
    message: str | None = Field(default=None, max_length=500)
    created_at: datetime = Field(default_factory=utcnow)


class InspectionSignature(SQLModel, table=True):
    """A signature of a check-in/out report, drawn on screen on the day (« on_site ») or from the
    signing link sent to the tenant (« remote »). ``report_hash`` is the SHA-256 of the report's
    content when it was signed (services/inspection_signing.py), so that a later change shows."""

    __tablename__ = "inspection_signatures"

    id: int | None = Field(default=None, primary_key=True)
    inspection_id: int = Field(sa_column=_fk("inspections.id", "CASCADE", nullable=False))
    role: str = Field(max_length=10)  # landlord, tenant
    name: str = Field(max_length=200)
    jpeg: bytes = Field(sa_column=Column(LargeBinary, nullable=False))
    width: int
    height: int
    method: str = Field(default="on_site", max_length=10)  # on_site, remote
    report_hash: str = Field(max_length=64)
    ip: str | None = Field(default=None, max_length=45)
    signed_at: datetime = Field(default_factory=utcnow)


class InspectionSigningLink(SQLModel, table=True):
    """A link sent to the tenant to read and sign a report from home. Only the token's SHA-256 is
    kept; the link works once, until it expires."""

    __tablename__ = "inspection_signing_links"

    id: int | None = Field(default=None, primary_key=True)
    inspection_id: int = Field(sa_column=_fk("inspections.id", "CASCADE", nullable=False))
    token_hash: str = Field(max_length=64, index=True)
    name: str = Field(max_length=200)
    email: str | None = Field(default=None, max_length=254)
    created_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime
    used_at: datetime | None = Field(default=None)


class InspectionRemark(SQLModel, table=True):
    """What the tenant asks to add to a signed entry report: within 10 days, or during the first
    month of the heating period for the heating (article 3-2 of the loi du 6 juillet 1989)."""

    __tablename__ = "inspection_remarks"

    id: int | None = Field(default=None, primary_key=True)
    inspection_id: int = Field(sa_column=_fk("inspections.id", "CASCADE", nullable=False))
    author: str = Field(max_length=200)
    text: str = Field(max_length=3000)
    heating: bool = Field(default=False)
    created_at: datetime = Field(default_factory=utcnow)
