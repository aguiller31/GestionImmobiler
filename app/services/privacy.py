"""Personal data of tenants and contacts (RGPD): find former tenants kept longer than the
retention period, anonymize them, and export everything known about one person.

Amounts, dates and receipts stay (they are accounting records); only what identifies the
person is cleared: name, phone, e-mail, notes, and the linked contact with its exchanges.
"""

from __future__ import annotations

from datetime import date

from sqlmodel import Session, select

from app.models import (
    Contact,
    ContactAlias,
    ContactEmail,
    ContactPhone,
    ContactProperty,
    Interaction,
    Property,
    PropertyMember,
    RentPayment,
    Tenant,
)

ANONYMOUS = "Ancien locataire"


def retention_limit(today: date, years: int) -> date:
    try:
        return today.replace(year=today.year - years)
    except ValueError:  # 29 February
        return today.replace(year=today.year - years, day=28)


def expired_tenants(session: Session, user_id: int, years: int, today: date | None = None) -> list[tuple[Tenant, Property]]:
    """Tenants of the user's properties whose lease ended more than ``years`` ago and who
    still carry personal data."""
    limit = retention_limit(today or date.today(), years)
    rows = session.exec(
        select(Tenant, Property)
        .join(Property, Property.id == Tenant.property_id)
        .join(PropertyMember, PropertyMember.property_id == Property.id)
        .where(PropertyMember.user_id == user_id, Tenant.lease_end.is_not(None), Tenant.lease_end < limit)
        .order_by(Tenant.lease_end)
    ).all()
    return [(tenant, property_) for tenant, property_ in rows if not is_anonymized(tenant)]


def is_anonymized(tenant: Tenant) -> bool:
    return tenant.name.startswith(ANONYMOUS) and not (tenant.phone or tenant.email or tenant.notes)


def anonymize_contact(session: Session, contact: Contact) -> None:
    contact.display_name = "Contact anonymisé"
    for field in ("first_name", "last_name", "organization_name", "email", "phone", "address", "notes"):
        setattr(contact, field, None)
    session.add(contact)
    for model in (ContactEmail, ContactPhone, ContactAlias):
        for row in session.exec(select(model).where(model.contact_id == contact.id)).all():
            session.delete(row)
    for interaction in session.exec(select(Interaction).where(Interaction.contact_id == contact.id)).all():
        interaction.subject = None
        interaction.summary = None
        session.add(interaction)


def anonymize_tenant(session: Session, tenant: Tenant) -> None:
    """Clear what identifies a former tenant; the linked contact is anonymized too when no
    other lease uses it."""
    start = tenant.lease_start.year
    end = tenant.lease_end.year if tenant.lease_end else ""
    tenant.name = f"{ANONYMOUS} ({start}–{end})"
    tenant.phone = tenant.email = tenant.notes = None
    contact_id, tenant.contact_id = tenant.contact_id, None
    session.add(tenant)
    from app.models import CoTenant, LeaseGuarantee

    for model in (LeaseGuarantee, CoTenant):  # guarantors' and co-tenants' personal data go with the lease
        for row in session.exec(select(model).where(model.tenant_id == tenant.id)).all():
            session.delete(row)
    if contact_id is not None:
        others = session.exec(
            select(Tenant.id).where(Tenant.contact_id == contact_id, Tenant.id != tenant.id)
        ).first()
        contact = session.get(Contact, contact_id)
        if contact is not None and others is None:
            anonymize_contact(session, contact)
    session.commit()


def _row(record, fields: tuple[str, ...]) -> dict:
    return {field: _plain(getattr(record, field)) for field in fields}


def _plain(value):
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if hasattr(value, "value"):
        return value.value
    return value


def person_export(session: Session, contact: Contact) -> dict:
    """Everything the app holds about one contact (right of access / portability)."""
    tenants = session.exec(select(Tenant).where(Tenant.contact_id == contact.id)).all()
    payments = session.exec(
        select(RentPayment).where(RentPayment.tenant_id.in_([t.id for t in tenants]))
    ).all() if tenants else []
    return {
        "contact": _row(contact, ("kind", "display_name", "first_name", "last_name", "organization_name",
                                  "email", "phone", "address", "notes", "created_at")),
        "emails": [row.email for row in session.exec(select(ContactEmail).where(ContactEmail.contact_id == contact.id))],
        "phones": [row.phone for row in session.exec(select(ContactPhone).where(ContactPhone.contact_id == contact.id))],
        "aliases": [row.alias for row in session.exec(select(ContactAlias).where(ContactAlias.contact_id == contact.id))],
        "roles": [
            _row(row, ("property_id", "role", "start_date", "end_date"))
            for row in session.exec(select(ContactProperty).where(ContactProperty.contact_id == contact.id))
        ],
        "leases": [
            _row(t, ("property_id", "name", "phone", "email", "rent_cents", "charges_cents", "deposit_cents",
                     "lease_start", "lease_end", "notes"))
            for t in tenants
        ],
        "rent_payments": [_row(p, ("tenant_id", "month", "is_paid", "received_cents")) for p in payments],
        "exchanges": [
            _row(i, ("kind", "direction", "occurred_at", "subject", "summary", "property_id"))
            for i in session.exec(select(Interaction).where(Interaction.contact_id == contact.id).order_by(Interaction.occurred_at))
        ],
    }
