"""A contact for each rental candidate, so that their e-mails (Gmail synchronisation), calls and
notes show up in « Échanges » like anyone else's.

The contact is *temporary*: it is deleted with the candidate (three months after a refusal or a
withdrawal, services/candidates.py), with the exchanges recorded on it, unless the candidate
becomes the tenant: the contact is then kept as theirs. When the user already has a contact with
the candidate's e-mail address, that contact is used instead and is never deleted here.
"""

from __future__ import annotations

from sqlmodel import Session, select

from app.models import Candidate, Contact, ContactEmail, ContactKind, ContactProperty, ContactRole
from app.services.contact_points import normalize_email
from app.services.contacts import _add_email_row, _add_phone_row


def _existing(session: Session, user_id: int, email: str | None) -> Contact | None:
    norm = normalize_email(email)
    if not norm:
        return None
    return session.exec(
        select(Contact).join(ContactEmail, ContactEmail.contact_id == Contact.id)
        .where(Contact.user_id == user_id, ContactEmail.email_norm == norm)
        .order_by(Contact.temporary, Contact.id)
    ).first()


def _link(session: Session, contact_id: int, property_id: int) -> None:
    found = session.exec(select(ContactProperty.id).where(
        ContactProperty.contact_id == contact_id, ContactProperty.property_id == property_id,
        ContactProperty.role == ContactRole.CANDIDATE)).first()
    if found is None:
        session.add(ContactProperty(contact_id=contact_id, property_id=property_id, role=ContactRole.CANDIDATE))


def sync(session: Session, candidate: Candidate, user_id: int | None, commit: bool = True) -> Contact | None:
    """Create or refresh the candidate's contact (name, e-mail, phone, « Candidat » role)."""
    contact = session.get(Contact, candidate.contact_id) if candidate.contact_id else None
    if contact is None:
        if user_id is None:
            return None
        contact = _existing(session, user_id, candidate.email)
        if contact is None:
            contact = Contact(kind=ContactKind.PERSON, display_name=candidate.name[:200], user_id=user_id,
                              created_by=user_id, temporary=True)
            session.add(contact)
            session.flush()
        candidate.contact_id = contact.id
        session.add(candidate)
    if contact.temporary:  # ours: it follows the candidate's details
        contact.display_name = candidate.name[:200]
        contact.email = candidate.email
        contact.phone = candidate.phone
        session.add(contact)
    if candidate.email:
        _add_email_row(session, contact.id, candidate.email)
    if candidate.phone:
        _add_phone_row(session, contact.id, candidate.phone)
    _link(session, contact.id, candidate.property_id)
    if commit:
        session.commit()
    return contact


def sync_missing(session: Session, property_id: int, user_id: int) -> None:
    """Candidates recorded before contacts existed for them (one query when there are none)."""
    rows = session.exec(select(Candidate).where(Candidate.property_id == property_id,
                                                Candidate.contact_id.is_(None))).all()
    for candidate in rows:
        sync(session, candidate, user_id, commit=False)
    if rows:
        session.commit()


def release(session: Session, candidate: Candidate) -> None:
    """The candidate is deleted: their temporary contact goes too (with its exchanges), unless
    another candidate or a lease still uses it; a contact of the user only loses the role."""
    from app.models import Tenant  # noqa: PLC0415

    if candidate.contact_id is None:
        return
    contact = session.get(Contact, candidate.contact_id)
    if contact is None:
        return
    others = session.exec(select(Candidate.id).where(Candidate.contact_id == contact.id,
                                                     Candidate.id != candidate.id)).first()
    lease = session.exec(select(Tenant.id).where(Tenant.contact_id == contact.id)).first()
    if contact.temporary and others is None and lease is None:
        session.delete(contact)
        return
    same_property = session.exec(select(Candidate.id).where(
        Candidate.contact_id == contact.id, Candidate.id != candidate.id,
        Candidate.property_id == candidate.property_id)).first()
    if same_property is None:
        for row in session.exec(select(ContactProperty).where(
                ContactProperty.contact_id == contact.id, ContactProperty.property_id == candidate.property_id,
                ContactProperty.role == ContactRole.CANDIDATE)).all():
            session.delete(row)


def keep(session: Session, candidate: Candidate, user_id: int | None) -> Contact | None:
    """The candidate becomes the tenant: their contact stays, no longer temporary, and their
    candidate role on the property is replaced by the tenant role (added by the caller)."""
    contact = sync(session, candidate, user_id, commit=False)
    if contact is None:
        return None
    contact.temporary = False
    session.add(contact)
    for row in session.exec(select(ContactProperty).where(
            ContactProperty.contact_id == contact.id, ContactProperty.property_id == candidate.property_id,
            ContactProperty.role == ContactRole.CANDIDATE)).all():
        session.delete(row)
    session.flush()
    return contact


def guarantor(session: Session, person, candidate: Candidate, user_id: int | None,
              start=None) -> Contact | None:
    """A guarantor of the candidate who becomes the tenant: a lasting contact (the user's own
    when one has the same e-mail address), with the « Garant » role on the property."""
    from app.services.contacts import create_contact, link_property  # noqa: PLC0415

    if user_id is None:
        return None
    contact = _existing(session, user_id, person.email)
    if contact is None:
        relation = f" ({person.relation})" if person.relation else ""
        contact = create_contact(session, ContactKind.PERSON, person.name[:200], user_id, email=person.email,
                                 phone=person.phone, notes=f"Garant de {candidate.name}{relation}.")
    else:
        if contact.temporary:  # also a candidate elsewhere: now a lasting contact
            contact.temporary = False
            session.add(contact)
        if person.phone:
            _add_phone_row(session, contact.id, person.phone)
    link_property(session, contact.id, candidate.property_id, ContactRole.GUARANTOR, start_date=start)
    return contact


def purge_orphans(session: Session, user_id: int) -> int:
    """Temporary contacts whose candidate is gone (a property deleted with its candidates):
    deleted, with their exchanges. One query when there are none."""
    from app.models import Tenant  # noqa: PLC0415

    used = select(Candidate.contact_id).where(Candidate.contact_id.is_not(None))
    leased = select(Tenant.contact_id).where(Tenant.contact_id.is_not(None))
    rows = session.exec(select(Contact).where(
        Contact.user_id == user_id, Contact.temporary.is_(True),
        Contact.id.not_in(used), Contact.id.not_in(leased))).all()
    for contact in rows:
        session.delete(contact)
    if rows:
        session.commit()
    return len(rows)
