"""The contact card is the reference for the people of a lease: a tenant (Tenant), a guarantor of
the lease (LeaseGuarantee) and a candidate keep a copy of the name, e-mail, phone and address for
the documents, kept in step with their contact both ways.

- an edit of the contact reaches every copy linked to it (``from_contact``);
- an edit of the lease's tenant or guarantor reaches the contact (``to_contact``), whose edit then
  reaches the other copies (the same guarantor on another lease, the candidate…)."""

from sqlmodel import Session, select

from app.models import Candidate, Contact, ContactProperty, ContactRole, LeaseGuarantee, Tenant
from app.services.text import normalize


def _same(a: str | None, b: str | None) -> bool:
    return normalize(a or "") == normalize(b or "")


def mirror(session: Session, contact: Contact, old_name: str | None = None) -> None:
    """Copy the contact's details onto the leases' guarantors and the candidates linked to it
    (the tenants' e-mail and phone are copied by contacts._mirror_on_leases). A guarantor row
    describes one person: it takes the contact's name; a candidate is renamed when it showed the
    old name. Not committed."""
    if contact.id is None:
        return
    for row in session.exec(select(LeaseGuarantee).where(LeaseGuarantee.contact_id == contact.id)).all():
        values = {"name": contact.display_name[:150], "email": contact.email, "phone": contact.phone,
                  "address": (contact.address or "")[:300] or row.address}
        if any(getattr(row, key) != value for key, value in values.items()):
            for key, value in values.items():
                setattr(row, key, value)
            session.add(row)
    for candidate in session.exec(select(Candidate).where(Candidate.contact_id == contact.id)).all():
        changed = False
        if old_name is not None and _same(candidate.name, old_name) and not _same(candidate.name, contact.display_name):
            candidate.name, changed = contact.display_name[:150], True
        if (contact.email and candidate.email != contact.email) or (contact.phone and candidate.phone != contact.phone):
            candidate.email = contact.email or candidate.email
            candidate.phone = contact.phone or candidate.phone
            changed = True
        if changed:
            session.add(candidate)


def link_guarantees(session: Session, contact: Contact) -> int:
    """Link to this contact the guarantors of the leases left without one, on the properties where
    the contact is a guarantor, when they have its name or e-mail. Not committed."""
    if contact.id is None:
        return 0
    property_ids = list(session.exec(select(ContactProperty.property_id).where(
        ContactProperty.contact_id == contact.id, ContactProperty.role == ContactRole.GUARANTOR)).all())
    if not property_ids:
        return 0
    rows = session.exec(
        select(LeaseGuarantee).join(Tenant, Tenant.id == LeaseGuarantee.tenant_id)
        .where(Tenant.property_id.in_(property_ids), LeaseGuarantee.kind == "person",
               LeaseGuarantee.contact_id.is_(None))).all()
    linked = 0
    for row in rows:
        if _same(row.name, contact.display_name) or (row.email and contact.email
                                                     and row.email.lower() == contact.email.lower()):
            row.contact_id = contact.id
            session.add(row)
            linked += 1
    return linked


def from_contact(session: Session, contact: Contact, old_name: str) -> None:
    """After the contact's form was saved: its guarantor rows and candidates follow. Not committed."""
    link_guarantees(session, contact)
    mirror(session, contact, old_name)


def to_contact(session: Session, contact_id: int | None, user_id: int, *, name: str | None,
               old_name: str | None, email: str | None, phone: str | None, address: str | None = None,
               same_person: bool = False) -> None:
    """After a tenant or a guarantor of the lease was edited: its linked contact (if the user's)
    takes the new name (when it showed the old one, or always for ``same_person``: a guarantor row
    is the contact), e-mail, phone (the previous ones kept as
    secondary values) and address; every other copy follows. Committed."""
    from app.services.contacts import _mirror_on_leases, rename_on_leases, sync_tenant_points  # noqa: PLC0415

    contact = session.get(Contact, contact_id) if contact_id else None
    if contact is None or (contact.user_id is not None and contact.user_id != user_id):
        return
    previous = contact.display_name
    renamed = name and old_name is not None and not _same(name, old_name)
    if renamed and (same_person or _same(contact.display_name, old_name)):
        contact.display_name = name[:200]
    if address and address != contact.address:
        contact.address = address[:500]
    session.add(contact)
    session.flush()
    rename_on_leases(session, contact, previous)
    sync_tenant_points(session, contact.id, phone, email)  # commits
    session.refresh(contact)
    _mirror_on_leases(session, contact)
    mirror(session, contact, previous)
    session.commit()
