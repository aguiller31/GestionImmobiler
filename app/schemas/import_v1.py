from datetime import date as Date
from decimal import Decimal
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.services.inventory_import import InventoryItemData, InventoryRoomData, example as inventory_example


class ImportModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    @field_validator("*")
    @classmethod
    def validate_decimal_range(cls, value):
        if isinstance(value, Decimal) and (
            not value.is_finite() or value.copy_abs() >= Decimal("1e17")
        ):
            raise ValueError("numeric value is out of range")
        if isinstance(value, str) and len(value) > 10_000:
            raise ValueError("text value is too long")
        if isinstance(value, list) and any(
            isinstance(item, str) and len(item) > 10_000 for item in value
        ):
            raise ValueError("text value is too long")
        return value


def _parse_date(value):
    if value in (None, ""):
        return None
    if isinstance(value, Date):
        return value
    if not isinstance(value, str):
        raise ValueError("invalid date")
    value = value.strip()
    try:
        return Date.fromisoformat(value)
    except ValueError:
        pass
    match = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", value)
    if match:
        try:
            return Date(int(match.group(3)), int(match.group(2)), int(match.group(1)))
        except ValueError as exc:
            raise ValueError("invalid date") from exc
    raise ValueError("invalid date")


class RoleAssignment(ImportModel):
    role: Literal["notary", "seller", "buyer", "tenant", "former_tenant", "syndic", "insurer", "bank", "broker", "agency", "contractor", "diagnostician", "parking_manager", "utility", "family", "candidate", "guarantor", "other"] = Field(default="other", description="Database contact role value.")
    start_date: Date | None = Field(default=None, description="Role start date (YYYY-MM-DD).")
    end_date: Date | None = Field(default=None, description="Role end date (YYYY-MM-DD).")
    former: bool = Field(default=False, description="True when the contact no longer holds this role (e.g. a former syndic or parking manager).")

    _dates = field_validator("start_date", "end_date", mode="before")(_parse_date)


class AppearsIn(ImportModel):
    file_name: str = Field(default="", description="Original document file name.")
    document_id: int | None = Field(default=None, description="Existing document ID when known.")
    role: Literal["", "notary", "seller", "buyer", "tenant", "former_tenant", "syndic", "insurer", "bank", "broker", "agency", "contractor", "diagnostician", "parking_manager", "utility", "family", "candidate", "guarantor", "other"] = Field(default="", description="The person's role in this document.")
    page: int | None = Field(default=None, ge=1, description="Page number when known.")
    note: str = Field(default="", description="Short explanation.")


class PropertyData(ImportModel):
    name: str | None = Field(default=None, description="Property name.")
    kind: Literal["apartment", "parking", "cellar", "other"] | None = Field(default="apartment", description="Property kind: apartment, parking, cellar, other.")
    address: str | None = Field(default=None, description="Street address.")
    lot: str | None = Field(default=None, description="Lot number.")
    surface_m2: Decimal | None = Field(default=None, description="Surface area in square metres.")
    floor: str | None = Field(default=None, description="Floor.")
    purchase_price_eur: Decimal | None = Field(default=None, description="Purchase price in decimal euros.")
    purchase_date: Date | None = Field(default=None, description="Purchase date (YYYY-MM-DD).")
    notes: str | None = Field(default=None, description="Additional notes.")

    _dates = field_validator("purchase_date", mode="before")(_parse_date)


class KeyInfoData(ImportModel):
    label: str = Field(default="", description="Information label.")
    value: str = Field(default="", description="Information value.")
    source: str = Field(default="", description="Evidence: file name, page and short quote.")
    confidence: Literal["high", "medium", "low"] = Field(default="high", description="Extraction confidence.")


class TenantData(ImportModel):
    name: str = Field(default="", description="Tenant name.")
    phone: str | None = Field(default=None, description="Phone number.")
    email: str | None = Field(default=None, description="Email address.")
    rent_eur: Decimal | None = Field(default=None, description="Rent in decimal euros.")
    charges_eur: Decimal | None = Field(default=None, description="Charges in decimal euros.")
    deposit_eur: Decimal | None = Field(default=None, description="Deposit in decimal euros.")
    lease_start: Date | None = Field(default=None, description="Lease start date (YYYY-MM-DD).")
    lease_end: Date | None = Field(default=None, description="Lease end date (YYYY-MM-DD).")
    notice_date: Date | None = Field(default=None, description="Notice date (YYYY-MM-DD).")
    notes: str | None = Field(default=None, description="Additional notes.")
    source: str = Field(default="", description="Evidence: file name, page and short quote.")
    confidence: Literal["high", "medium", "low"] = Field(default="high", description="Extraction confidence.")

    _dates = field_validator("lease_start", "lease_end", "notice_date", mode="before")(_parse_date)


class EventData(ImportModel):
    kind: Literal["works", "notice", "assembly", "inspection", "other"] | None = Field(default="works", description="Database event kind: works, notice, assembly, inspection, other.")
    date: Date | None = Field(default=None, description="Event date (YYYY-MM-DD).")
    title: str = Field(default="", description="Short event title.")
    description: str | None = Field(default=None, description="Event details.")
    source: str = Field(default="", description="Evidence: file name, page and short quote.")
    confidence: Literal["high", "medium", "low"] = Field(default="high", description="Extraction confidence.")

    _dates = field_validator("date", mode="before")(_parse_date)


class DocumentMatch(ImportModel):
    document_id: int | None = Field(default=None, description="Existing document ID when known.")
    file_name: str = Field(default="", description="Original file name.")


class DocumentData(ImportModel):
    match: DocumentMatch = Field(default_factory=DocumentMatch, description="How to identify an existing document.")
    display_name: str | None = Field(default=None, description="Display name.")
    category: Literal["Acquisition", "Diagnostics", "Copropriété", "Bail & locataires", "Factures & travaux", "Factures courantes", "Assurance", "Attestations", "Financement", "Impôts", "Parking", "Autre"] | None = Field(default=None, description="Database document category.")
    folder: str | None = Field(default=None, description="Existing virtual folder path.")
    doc_date: Date | None = Field(default=None, description="Document date (YYYY-MM-DD).")
    supplier: str | None = Field(default=None, description="Supplier or issuer.")
    amount_eur: Decimal | None = Field(default=None, description="Amount in decimal euros.")
    tags: list[str] = Field(default_factory=list, description="Tags to add; existing tags are retained.")
    sensitive: bool | None = Field(default=None, description="True flags this document as sensitive; false never clears the flag.")
    notes: str | None = Field(default=None, description="Additional notes.")
    source: str = Field(default="", description="Evidence: file name, page and short quote.")
    confidence: Literal["high", "medium", "low"] = Field(default="high", description="Extraction confidence.")

    _dates = field_validator("doc_date", mode="before")(_parse_date)

    @field_validator("folder")
    @classmethod
    def validate_folder_path(cls, value):
        if value is None or value == "":
            return value
        parts = value.split("/")
        if "\\" in value or len(parts) > 4 or any(
            not part.strip() or part.strip() in {".", ".."} or len(part.strip()) > 100
            for part in parts
        ):
            raise ValueError("invalid folder path")
        return value

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, value):
        if any(not tag.strip() or len(tag) > 100 for tag in value):
            raise ValueError("tag must contain 1 to 100 characters")
        return value


class PhotoMatch(ImportModel):
    photo_id: int | None = Field(default=None, description="Existing photo ID when known.")
    file_name: str = Field(default="", description="Original file name.")


class PhotoData(ImportModel):
    match: PhotoMatch = Field(default_factory=PhotoMatch, description="How to identify an existing photo.")
    room: str | None = Field(default=None, description="Room.")
    caption: str | None = Field(default=None, description="Photo caption.")
    taken_at: Date | None = Field(default=None, description="Capture date (YYYY-MM-DD).")

    _dates = field_validator("taken_at", mode="before")(_parse_date)


class LoanApplicationData(ImportModel):
    bank_name: str = Field(default="", description="Bank name; reuse an exact listed value when possible.")
    status: Literal["draft", "submitted", "agreement", "offer", "accepted", "refused", "withdrawn"] | None = Field(default=None, description="Database loan status: draft, submitted, agreement, offer, accepted, refused, withdrawn.")
    amount_eur: Decimal | None = Field(default=None, description="Loan amount in decimal euros.")
    rate_percent: Decimal | None = Field(default=None, description="Interest rate as a percentage number (3.45 means 3.45%).")
    duration_months: int | None = Field(default=None, description="Loan duration in months.")
    monthly_payment_eur: Decimal | None = Field(default=None, description="Monthly payment in decimal euros.")
    insurance_monthly_eur: Decimal | None = Field(default=None, description="Fixed monthly insurance in decimal euros (when no insurance rate is given).")
    insurance_rate_percent: Decimal | None = Field(default=None, description="Yearly borrower insurance rate as a percentage number (0.19 means 0.19%).")
    insurance_basis: Literal["remaining", "initial"] | None = Field(default=None, description="Insurance rate applied to the remaining capital (decreasing, the usual bank table) or to the initial capital (fixed).")
    fees_eur: Decimal | None = Field(default=None, description="Application and guarantee fees in decimal euros, paid at the release of funds.")
    applied_on: Date | None = Field(default=None, description="Application date (YYYY-MM-DD).")
    decided_on: Date | None = Field(default=None, description="Decision date (YYYY-MM-DD).")
    disbursed_on: Date | None = Field(default=None, description="Release of funds (YYYY-MM-DD): start of the first, broken interest period.")
    first_payment_on: Date | None = Field(default=None, description="Date of the first installment (YYYY-MM-DD).")
    notes: str | None = Field(default=None, description="Additional notes.")
    source: str = Field(default="", description="Evidence: file name, page and short quote.")
    confidence: Literal["high", "medium", "low"] = Field(default="high", description="Extraction confidence.")

    _dates = field_validator("applied_on", "decided_on", "disbursed_on", "first_payment_on", mode="before")(_parse_date)


class ContactData(ImportModel):
    kind: Literal["person", "organization"] = Field(default="person", description="Database contact kind: person or organization.")
    display_name: str = Field(default="", description="Contact display name.")
    first_name: str | None = Field(default=None, description="First name.")
    last_name: str | None = Field(default=None, description="Last name.")
    organization_name: str | None = Field(default=None, description="Organization name.")
    email: str | None = Field(default=None, description="Email address.")
    phone: str | None = Field(default=None, description="Phone number.")
    address: str | None = Field(default=None, description="Postal address.")
    gender: Literal["female", "male", "other", "unknown"] | None = Field(
        default=None, description="Gender, for « Madame » / « Monsieur » in letters: female, male, other or unknown.")
    aliases: list[str] = Field(default_factory=list, description="Name variants.")
    roles: list[RoleAssignment] = Field(default_factory=list, description="Roles associated with this property.")
    appears_in: list[AppearsIn] = Field(default_factory=list, description="Documents where this contact appears.")
    notes: str | None = Field(default=None, description="Additional notes.")
    source: str = Field(default="", description="Evidence: file name, page and short quote.")
    confidence: Literal["high", "medium", "low"] = Field(default="high", description="Extraction confidence.")

    @field_validator("aliases")
    @classmethod
    def validate_aliases(cls, value):
        if any(not alias.strip() or len(alias) > 200 for alias in value):
            raise ValueError("alias must contain 1 to 200 characters")
        return value


class ImportEnvelope(ImportModel):
    schema_version: Literal["gestion-locative/1"] = Field(
        alias="schema", serialization_alias="schema",
        description="Versioned import format identifier.",
    )
    property: PropertyData | None = Field(default=None, description="Property values.")
    key_infos: list[KeyInfoData] = Field(default_factory=list, description="Practical information.")
    tenants: list[TenantData] = Field(default_factory=list, description="Current and former tenants.")
    events: list[EventData] = Field(default_factory=list, description="Property timeline.")
    documents: list[DocumentData] = Field(default_factory=list, description="Existing document metadata.")
    photos: list[PhotoData] = Field(default_factory=list, description="Existing photo metadata.")
    loan_applications: list[LoanApplicationData] = Field(default_factory=list, description="Loan applications.")
    contacts: list[ContactData] = Field(default_factory=list, description="People and organizations.")
    inventory: list[InventoryRoomData] = Field(
        default_factory=list,
        description="Furnished inventory: rooms and their objects. Whether it completes or replaces the "
                    "current inventory is chosen when importing.",
    )


SECTION_MODELS = {
    "property": PropertyData,
    "key_infos": KeyInfoData,
    "tenants": TenantData,
    "events": EventData,
    "documents": DocumentData,
    "photos": PhotoData,
    "loan_applications": LoanApplicationData,
    "contacts": ContactData,
    "inventory": InventoryRoomData,
}
# Sections whose items cannot be built empty: the template shows an example.
NESTED_FIELD_MODELS = {"inventory": ("items", InventoryItemData)}


def _empty_section_item(section: str) -> dict:
    if section == "inventory":
        return inventory_example()[0]
    return SECTION_MODELS[section]().model_dump(mode="json", exclude_none=False)


def template_dict(scope: str = "bundle") -> dict:
    if scope == "bundle":
        return {
            "schema": "gestion-locative/1",
            "property": PropertyData().model_dump(mode="json", exclude_none=False),
            "key_infos": [KeyInfoData().model_dump(mode="json", exclude_none=False)],
            "tenants": [TenantData().model_dump(mode="json", exclude_none=False)],
            "events": [EventData().model_dump(mode="json", exclude_none=False)],
            "documents": [DocumentData().model_dump(mode="json", exclude_none=False)],
            "photos": [PhotoData().model_dump(mode="json", exclude_none=False)],
            "loan_applications": [LoanApplicationData().model_dump(mode="json", exclude_none=False)],
            "contacts": [ContactData().model_dump(mode="json", exclude_none=False)],
            "inventory": [_empty_section_item("inventory")],
        }
    if scope not in SECTION_MODELS:
        raise ValueError("Unknown import scope.")
    return {
        "schema": "gestion-locative/1",
        scope: [_empty_section_item(scope)]
        if scope != "property"
        else SECTION_MODELS[scope]().model_dump(mode="json", exclude_none=False),
    }
