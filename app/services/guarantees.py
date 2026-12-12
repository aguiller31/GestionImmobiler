"""What secures a lease against unpaid rent: guarantors (caution solidaire), a Visale visa
(Action Logement) or an unpaid-rent insurance (GLI). Shown on the lease card, listed in the
generated lease, and their end dates appear in the agenda."""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlmodel import Session, select

from app.models import ContactProperty, ContactRole, LeaseGuarantee, Tenant
from app.services.charges import parse_amount

KINDS = {
    "person": "Caution solidaire",
    "visale": "Garantie Visale",
    "gli": "Assurance loyers impayés (GLI)",
}


def for_tenants(session: Session, tenant_ids: list[int]) -> dict[int, list[LeaseGuarantee]]:
    grouped: dict[int, list[LeaseGuarantee]] = defaultdict(list)
    if tenant_ids:
        rows = session.exec(
            select(LeaseGuarantee).where(LeaseGuarantee.tenant_id.in_(tenant_ids)).order_by(LeaseGuarantee.id)
        ).all()
        for row in rows:
            grouped[row.tenant_id].append(row)
    return dict(grouped)


def guarantor_names(session: Session, tenant: Tenant) -> list[str]:
    """For the lease: the guarantors, and Visale (an insurance is not part of the lease)."""
    rows = for_tenants(session, [tenant.id]).get(tenant.id, [])
    return [row.name if row.kind == "person" else f"Visale ({row.reference or 'visa à joindre'})"
            for row in rows if row.kind in ("person", "visale")]


def follow_lease(session: Session, tenant: Tenant, commit: bool = True) -> None:
    """The « Garant » role of each guarantor's contact ends with the lease (it then reads
    « Ancien garant »), or with the last of their leases on the property when they guarantee
    several. One query when the lease has no guarantor contact."""
    contact_ids = {row for row in session.exec(select(LeaseGuarantee.contact_id).where(
        LeaseGuarantee.tenant_id == tenant.id, LeaseGuarantee.contact_id.is_not(None))).all()}
    if not contact_ids:
        return
    ends: dict[int, list] = defaultdict(list)
    for contact_id, lease_end in session.exec(
            select(LeaseGuarantee.contact_id, Tenant.lease_end).join(Tenant, Tenant.id == LeaseGuarantee.tenant_id)
            .where(LeaseGuarantee.contact_id.in_(contact_ids), Tenant.property_id == tenant.property_id)).all():
        ends[contact_id].append(lease_end)
    for role in session.exec(select(ContactProperty).where(
            ContactProperty.contact_id.in_(contact_ids), ContactProperty.property_id == tenant.property_id,
            ContactProperty.role == ContactRole.GUARANTOR)).all():
        dates = ends.get(role.contact_id, [])
        role.end_date = None if not dates or None in dates else max(dates)
        session.add(role)
    if commit:
        session.commit()


def guarantor_contact(session: Session, user_id: int, name: str, *, email: str | None = None,
                      phone: str | None = None, address: str | None = None,
                      note: str | None = None) -> tuple["Contact", bool]:
    """The user's contact for a guarantor: one with the same e-mail address, else with the same
    name, completed with what it lacks (merged); otherwise a new one. Returns (contact, merged)."""
    from sqlalchemy import func  # noqa: PLC0415

    from app.models import Contact, ContactKind  # noqa: PLC0415
    from app.services.candidate_contacts import _existing  # noqa: PLC0415
    from app.services.contacts import _add_email_row, _add_phone_row, create_contact  # noqa: PLC0415

    contact = _existing(session, user_id, email) or session.exec(
        select(Contact).where(Contact.user_id == user_id,
                              func.lower(Contact.display_name) == name.strip().lower()[:200])
        .order_by(Contact.temporary, Contact.id)).first()
    if contact is None:
        return create_contact(session, ContactKind.PERSON, name[:200], user_id, email=email, phone=phone,
                              address=address, notes=note), False
    contact.temporary = False  # a candidate's contact elsewhere: now a lasting one
    contact.email = contact.email or email
    contact.phone = contact.phone or phone
    contact.address = contact.address or address
    if note and note not in (contact.notes or ""):
        contact.notes = f"{contact.notes}\n{note}" if contact.notes else note
    session.add(contact)
    if email:
        _add_email_row(session, contact.id, email)
    if phone:
        _add_phone_row(session, contact.id, phone)
    session.commit()
    return contact, True


def make_contact(session: Session, tenant: Tenant, guarantee_id: int, user_id: int) -> tuple["Contact", bool]:
    """Add a guarantor of the lease to the contacts (merged with an existing one), with the
    « Garant » role on the property for the time of the lease. Returns (contact, merged)."""
    from app.services.contacts import link_property  # noqa: PLC0415

    row = session.get(LeaseGuarantee, guarantee_id)
    if row is None or row.tenant_id != tenant.id:
        raise LookupError("Garantie introuvable.")
    if row.kind != "person":
        raise ValueError("Seul un garant (caution solidaire) devient un contact.")
    contact, merged = guarantor_contact(session, user_id, row.name, email=row.email, phone=row.phone,
                                        address=row.address, note=f"Garant de {tenant.name}.")
    link_property(session, contact.id, tenant.property_id, ContactRole.GUARANTOR, start_date=tenant.lease_start)
    row.contact_id = contact.id
    session.add(row)
    session.commit()
    follow_lease(session, tenant)
    return contact, merged


def _text(form, key: str, limit: int) -> str | None:
    value = str(form.get(key, "")).strip()[:limit]
    return value or None


def _values(form) -> dict:
    kind = str(form.get("kind", ""))
    if kind not in KINDS:
        raise ValueError("Type de garantie inconnu.")
    name = _text(form, "name", 150) or ("Action Logement" if kind == "visale" else None)
    if not name:
        raise ValueError("Indiquez le nom du garant ou de l’assureur.")
    raw_limit = str(form.get("limit", "")).strip()
    raw_end = str(form.get("ends_on", "")).strip()
    limit = parse_amount(raw_limit, "montant garanti") if raw_limit else None
    try:
        ends_on = date.fromisoformat(raw_end) if raw_end else None
    except ValueError as exc:
        raise ValueError("Date de fin invalide.") from exc
    email = _text(form, "email", 254)
    if email and "@" not in email:
        raise ValueError("L’adresse e-mail est invalide.")
    return dict(kind=kind, name=name, reference=_text(form, "reference", 100), email=email,
                phone=_text(form, "phone", 50), address=_text(form, "address", 300), limit_cents=limit,
                ends_on=ends_on, notes=_text(form, "notes", 1000))


def add(session: Session, tenant: Tenant, form) -> LeaseGuarantee:
    row = LeaseGuarantee(tenant_id=tenant.id, **_values(form))
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def update(session: Session, tenant: Tenant, guarantee_id: int, form) -> LeaseGuarantee:
    row = session.get(LeaseGuarantee, guarantee_id)
    if row is None or row.tenant_id != tenant.id:
        raise LookupError("Garantie introuvable.")
    for key, value in _values(form).items():
        setattr(row, key, value)
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def delete(session: Session, tenant: Tenant, guarantee_id: int) -> LeaseGuarantee:
    row = session.get(LeaseGuarantee, guarantee_id)
    if row is None or row.tenant_id != tenant.id:
        raise LookupError("Garantie introuvable.")
    session.delete(row)
    session.commit()
    return row
