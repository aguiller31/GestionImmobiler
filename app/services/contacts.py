import re
import time
from datetime import date

from sqlmodel import Session, select

from app.models import (
    ApplicationDocument,
    Contact,
    ContactAlias,
    ContactEmail,
    ContactKind,
    ContactPhone,
    ContactProperty,
    ContactRole,
    Document,
    DocumentContact,
    DocumentContactSource,
    DocumentContactStatus,
    Folder,
    Interaction,
    LoanApplication,
    Tenant,
)
from app.services.contact_points import normalize_email, normalize_phone
from app.services.text import normalize
from app.services.text_index import search_document_text


def _digits(value: str | None) -> str:
    return normalize_phone(value)


def _email_norm(value: str | None) -> str:
    return normalize_email(value)


def _add_email_row(session: Session, contact_id: int, email: str) -> bool:
    email = email.strip()
    email_norm = normalize_email(email)
    if not email_norm:
        return False
    exists = session.exec(
        select(ContactEmail.id).where(
            ContactEmail.contact_id == contact_id,
            ContactEmail.email_norm == email_norm,
        )
    ).first()
    if exists is not None:
        return False
    session.add(ContactEmail(contact_id=contact_id, email=email, email_norm=email_norm))
    session.flush()
    return True


def _add_phone_row(session: Session, contact_id: int, phone: str) -> bool:
    phone = phone.strip()
    phone_norm = normalize_phone(phone)
    if not phone_norm:
        return False
    exists = session.exec(
        select(ContactPhone.id).where(
            ContactPhone.contact_id == contact_id,
            ContactPhone.phone_norm == phone_norm,
        )
    ).first()
    if exists is not None:
        return False
    session.add(ContactPhone(contact_id=contact_id, phone=phone, phone_norm=phone_norm))
    session.flush()
    return True


def missing_point_rows(session: Session, contact: Contact) -> list[ContactEmail | ContactPhone]:
    """Rows mirroring Contact.email/phone that the multi-value tables lack (not added
    to the session: the caller saves them, e.g. so that an import can undo them)."""
    rows: list[ContactEmail | ContactPhone] = []
    email = (contact.email or "").strip()
    email_norm = normalize_email(email)
    if email_norm and session.exec(select(ContactEmail.id).where(
        ContactEmail.contact_id == contact.id, ContactEmail.email_norm == email_norm
    )).first() is None:
        rows.append(ContactEmail(contact_id=contact.id, email=email, email_norm=email_norm))
    phone = (contact.phone or "").strip()
    phone_norm = normalize_phone(phone)
    if phone_norm and session.exec(select(ContactPhone.id).where(
        ContactPhone.contact_id == contact.id, ContactPhone.phone_norm == phone_norm
    )).first() is None:
        rows.append(ContactPhone(contact_id=contact.id, phone=phone, phone_norm=phone_norm))
    return rows


def refresh_primary_points(session: Session, contact: Contact) -> None:
    """Keep Contact.email/phone equal to the first stored value (display only)."""
    first_email = session.exec(
        select(ContactEmail)
        .where(ContactEmail.contact_id == contact.id)
        .order_by(ContactEmail.id)
    ).first()
    first_phone = session.exec(
        select(ContactPhone)
        .where(ContactPhone.contact_id == contact.id)
        .order_by(ContactPhone.id)
    ).first()
    contact.email = first_email.email if first_email else None
    contact.phone = first_phone.phone if first_phone else None
    session.add(contact)
    _mirror_on_leases(session, contact)


def _mirror_on_leases(session: Session, contact: Contact) -> None:
    """The leases of a contact use its main e-mail and phone (receipts, notices and
    reminders are sent there), so an edit on the contact applies to them too."""
    from app.models import Tenant

    if contact.id is None:
        return
    for tenant in session.exec(select(Tenant).where(Tenant.contact_id == contact.id)).all():
        if tenant.email != contact.email or tenant.phone != contact.phone:
            tenant.email, tenant.phone = contact.email, contact.phone
            session.add(tenant)
    from app.services import contact_sync  # noqa: PLC0415

    contact_sync.mirror(session, contact)  # the guarantors of the leases and the candidates too


_TENANT_ROLES = (ContactRole.TENANT, ContactRole.FORMER_TENANT)


def link_leases(session: Session, contact: Contact) -> int:
    """Link to this contact the leases left without one (an import, a lease typed before the
    contact existed) on the properties where the contact is a tenant or former tenant, when the
    tenant has the contact's name, one of its aliases, e-mail addresses or phone numbers.
    Contact edits then reach those leases. Returns how many were linked (not committed)."""
    if contact.id is None:
        return 0
    property_ids = list(session.exec(select(ContactProperty.property_id).where(
        ContactProperty.contact_id == contact.id, ContactProperty.role.in_(_TENANT_ROLES),
    )).all())
    if not property_ids:
        return 0
    tenants = session.exec(select(Tenant).where(
        Tenant.property_id.in_(property_ids), Tenant.contact_id.is_(None),
    )).all()
    if not tenants:
        return 0
    first, last = contact.first_name or "", contact.last_name or ""
    names = {normalize(name) for name in (contact.display_name, f"{first} {last}", f"{last} {first}")}
    names |= {normalize(alias) for alias in session.exec(
        select(ContactAlias.alias).where(ContactAlias.contact_id == contact.id)).all()}
    names.discard("")
    emails = set(session.exec(select(ContactEmail.email_norm).where(ContactEmail.contact_id == contact.id)).all())
    emails.add(normalize_email(contact.email))
    phones = set(session.exec(select(ContactPhone.phone_norm).where(ContactPhone.contact_id == contact.id)).all())
    phones.add(normalize_phone(contact.phone))
    emails.discard("")
    phones.discard("")
    linked = 0
    for tenant in tenants:
        if (normalize(tenant.name or "") in names or normalize_email(tenant.email) in emails
                or normalize_phone(tenant.phone) in phones):
            tenant.contact_id = contact.id
            session.add(tenant)
            linked += 1
    return linked


def link_all_leases(session: Session) -> int:
    """Startup pass: link the leases without a contact (see link_leases)."""
    contact_ids = set(session.exec(
        select(ContactProperty.contact_id)
        .join(Tenant, (Tenant.property_id == ContactProperty.property_id) & Tenant.contact_id.is_(None))
        .where(ContactProperty.role.in_(_TENANT_ROLES))
    ).all())
    linked = 0
    for contact_id in sorted(contact_ids):
        contact = session.get(Contact, contact_id)
        if contact is not None:
            linked += link_leases(session, contact)
    if linked:
        session.commit()
    return linked


def rename_on_leases(session: Session, contact: Contact, old_name: str) -> None:
    """A renamed contact renames the leases that showed its old name (receipts, history)."""
    if contact.id is None or contact.display_name == old_name:
        return
    for tenant in session.exec(select(Tenant).where(Tenant.contact_id == contact.id)).all():
        if normalize(tenant.name or "") == normalize(old_name):
            tenant.name = contact.display_name[:150]
            session.add(tenant)


def _replace_point(session: Session, model, contact_id: int, value_field: str, norm_field: str,
                   old_norm: str, new_value: str | None, new_norm: str) -> None:
    """Replace one email/phone row IN PLACE so that it keeps its position (the
    first row is the one displayed on the contact)."""
    rows = session.exec(
        select(model).where(model.contact_id == contact_id).order_by(model.id)
    ).all()
    current = next((row for row in rows if getattr(row, norm_field) == old_norm), None) if old_norm else None
    duplicate = next((row for row in rows if new_norm and getattr(row, norm_field) == new_norm), None)
    if current is not None:
        if not new_value:
            session.delete(current)
        else:
            if duplicate is not None and duplicate is not current:
                session.delete(duplicate)  # the edited value becomes the main one
                session.flush()
            setattr(current, value_field, new_value)
            setattr(current, norm_field, new_norm)
            session.add(current)
        session.flush()
    if new_value and new_norm and (current is None) and duplicate is None:
        session.add(model(contact_id=contact_id, **{value_field: new_value, norm_field: new_norm}))
        session.flush()


def apply_primary_points(
    session: Session,
    contact: Contact,
    old_email: str | None,
    old_phone: str | None,
) -> None:
    """Called after the edit form changed Contact.email/phone: mirror the change
    in the multi-value tables (the edited value replaces the previous primary
    one, at the same position)."""
    if normalize_email(old_email) != normalize_email(contact.email):
        _replace_point(
            session, ContactEmail, contact.id, "email", "email_norm",
            normalize_email(old_email), (contact.email or "").strip() or None,
            normalize_email(contact.email),
        )
    if normalize_phone(old_phone) != normalize_phone(contact.phone) or (
        (old_phone or "") != (contact.phone or "")
    ):
        _replace_point(
            session, ContactPhone, contact.id, "phone", "phone_norm",
            normalize_phone(old_phone), (contact.phone or "").strip() or None,
            normalize_phone(contact.phone),
        )
    refresh_primary_points(session, contact)


def update_phone(session: Session, contact_id: int, phone_id: int, phone: str) -> ContactPhone:
    """Edit one stored number (keeps its position)."""
    phone = (phone or "").strip()
    phone_norm = normalize_phone(phone)
    if not phone or len(phone) > 50 or not phone_norm:
        raise ValueError("Le numéro de téléphone est invalide.")
    row = session.get(ContactPhone, phone_id)
    contact = session.get(Contact, contact_id)
    if row is None or contact is None or row.contact_id != contact_id:
        raise LookupError("Numéro introuvable.")
    other = session.exec(
        select(ContactPhone.id).where(
            ContactPhone.contact_id == contact_id,
            ContactPhone.phone_norm == phone_norm,
            ContactPhone.id != phone_id,
        )
    ).first()
    if other is not None:
        raise ValueError("Ce numéro est déjà enregistré pour ce contact.")
    row.phone, row.phone_norm = phone, phone_norm
    session.add(row)
    session.flush()
    refresh_primary_points(session, contact)
    session.commit()
    return row


def update_email(session: Session, contact_id: int, email_id: int, email: str) -> ContactEmail:
    email = (email or "").strip()
    email_norm = normalize_email(email)
    if not email or len(email) > 254 or "@" not in email:
        raise ValueError("L’adresse e-mail est invalide.")
    row = session.get(ContactEmail, email_id)
    contact = session.get(Contact, contact_id)
    if row is None or contact is None or row.contact_id != contact_id:
        raise LookupError("Adresse introuvable.")
    other = session.exec(
        select(ContactEmail.id).where(
            ContactEmail.contact_id == contact_id,
            ContactEmail.email_norm == email_norm,
            ContactEmail.id != email_id,
        )
    ).first()
    if other is not None:
        raise ValueError("Cette adresse est déjà enregistrée pour ce contact.")
    row.email, row.email_norm = email, email_norm
    session.add(row)
    session.flush()
    refresh_primary_points(session, contact)
    session.commit()
    return row


def sync_tenant_points(session: Session, contact_id: int, phone: str | None, email: str | None) -> None:
    """A phone/e-mail typed on a lease becomes the main one of the linked contact (the
    previous one is kept as a secondary value, so calls and e-mails still get matched)."""
    contact = session.get(Contact, contact_id)
    if contact is None:
        return
    old_email, old_phone = contact.email, contact.phone
    new_email = email if email and "@" in email else old_email
    new_phone = phone if phone and normalize_phone(phone) else old_phone
    if normalize_email(new_email) == normalize_email(old_email) and (new_phone or "") == (old_phone or ""):
        _mirror_on_leases(session, contact)  # a field left empty on the lease shows the contact's
        session.commit()
        return
    contact.email, contact.phone = new_email, new_phone
    apply_primary_points(session, contact, old_email, old_phone)
    session.flush()
    if old_email and normalize_email(old_email) != normalize_email(new_email):
        _add_email_row(session, contact_id, old_email)
    if old_phone and normalize_phone(old_phone) != normalize_phone(new_phone):
        _add_phone_row(session, contact_id, old_phone)
    session.flush()
    refresh_primary_points(session, contact)
    session.commit()


def add_email(session: Session, contact_id: int, email: str) -> ContactEmail:
    email = (email or "").strip()
    if not email or len(email) > 254 or "@" not in email:
        raise ValueError("L’adresse e-mail est invalide.")
    contact = session.get(Contact, contact_id)
    if contact is None:
        raise LookupError("Contact introuvable.")
    _add_email_row(session, contact_id, email)
    refresh_primary_points(session, contact)
    session.commit()
    return session.exec(
        select(ContactEmail).where(
            ContactEmail.contact_id == contact_id,
            ContactEmail.email_norm == normalize_email(email),
        )
    ).one()


def remove_email(session: Session, contact_id: int, email_id: int) -> None:
    row = session.get(ContactEmail, email_id)
    contact = session.get(Contact, contact_id)
    if row is None or contact is None or row.contact_id != contact_id:
        raise LookupError("Adresse introuvable.")
    session.delete(row)
    session.flush()
    refresh_primary_points(session, contact)
    session.commit()


def add_phone(session: Session, contact_id: int, phone: str) -> ContactPhone:
    phone = (phone or "").strip()
    if not phone or len(phone) > 50 or not normalize_phone(phone):
        raise ValueError("Le numéro de téléphone est invalide.")
    contact = session.get(Contact, contact_id)
    if contact is None:
        raise LookupError("Contact introuvable.")
    _add_phone_row(session, contact_id, phone)
    refresh_primary_points(session, contact)
    session.commit()
    return session.exec(
        select(ContactPhone).where(
            ContactPhone.contact_id == contact_id,
            ContactPhone.phone_norm == normalize_phone(phone),
        )
    ).one()


def remove_phone(session: Session, contact_id: int, phone_id: int) -> None:
    row = session.get(ContactPhone, phone_id)
    contact = session.get(Contact, contact_id)
    if row is None or contact is None or row.contact_id != contact_id:
        raise LookupError("Numéro introuvable.")
    session.delete(row)
    session.flush()
    refresh_primary_points(session, contact)
    session.commit()


def list_contact_points(
    session: Session, contact_id: int
) -> tuple[list[ContactEmail], list[ContactPhone]]:
    emails = list(
        session.exec(
            select(ContactEmail)
            .where(ContactEmail.contact_id == contact_id)
            .order_by(ContactEmail.id)
        ).all()
    )
    phones = list(
        session.exec(
            select(ContactPhone)
            .where(ContactPhone.contact_id == contact_id)
            .order_by(ContactPhone.id)
        ).all()
    )
    return emails, phones


def visible_contacts_query(session: Session, user_id: int):
    """Contacts are private: a user only sees the contacts they own."""
    return select(Contact).where(Contact.user_id == user_id)


def contact_is_visible(session: Session, contact_id: int, user_id: int) -> bool:
    return (
        session.exec(
            select(Contact.id).where(Contact.id == contact_id, Contact.user_id == user_id)
        ).first()
        is not None
    )


def list_visible_document_contacts(
    session: Session, document_id: int, user_id: int
) -> list[tuple[DocumentContact, Contact]]:
    return list(
        session.exec(
            select(DocumentContact, Contact)
            .join(Contact, Contact.id == DocumentContact.contact_id)
            .where(
                DocumentContact.document_id == document_id,
                DocumentContact.status != DocumentContactStatus.REJECTED,
                Contact.user_id == user_id,
            )
            .order_by(Contact.display_name.collate("NOCASE"))
        ).all()
    )


def find_candidates(
    session: Session,
    name: str | None,
    email: str | None,
    phone: str | None,
    *,
    user_id: int | None = None,
) -> list[Contact]:
    """Return all matches at the strongest available matching level."""
    base = select(Contact)
    if user_id is not None:
        base = visible_contacts_query(session, user_id)
    contacts = list(session.exec(base).all())
    contact_ids = [contact.id for contact in contacts]
    email_norm = _email_norm(email)
    if email_norm and contact_ids:
        matched_ids = set(
            session.exec(
                select(ContactEmail.contact_id).where(
                    ContactEmail.contact_id.in_(contact_ids),
                    ContactEmail.email_norm == email_norm,
                )
            ).all()
        )
        matches = [contact for contact in contacts if contact.id in matched_ids]
        if matches:
            return matches
    phone_norm = _digits(phone)
    if phone_norm and contact_ids:
        matched_ids = set(
            session.exec(
                select(ContactPhone.contact_id).where(
                    ContactPhone.contact_id.in_(contact_ids),
                    ContactPhone.phone_norm == phone_norm,
                )
            ).all()
        )
        matches = [contact for contact in contacts if contact.id in matched_ids]
        if matches:
            return matches
    name_norm = normalize(name or "")
    if not name_norm:
        return []
    aliases = session.exec(
        select(ContactAlias).where(
            ContactAlias.contact_id.in_([contact.id for contact in contacts])
        )
    ).all() if contacts else []
    aliases_by_contact: dict[int, set[str]] = {}
    for alias in aliases:
        aliases_by_contact.setdefault(alias.contact_id, set()).add(alias.alias_norm)
    return [
        contact
        for contact in contacts
        if name_norm
        in {
            normalize(contact.display_name),
            normalize(" ".join(filter(None, (contact.first_name, contact.last_name)))),
            normalize(contact.organization_name or ""),
        }
        or name_norm in aliases_by_contact.get(contact.id, set())
    ]


def suggest_document_links(
    session: Session,
    contact_id: int,
    user_id: int,
    *,
    limit: int = 200,
) -> dict[str, int | float]:
    from app.services.text_index import text_index_available

    if not text_index_available():
        return {"created": 0, "matches": 0, "duration_ms": 0}
    contact = session.get(Contact, contact_id)
    if contact is None or not contact_is_visible(session, contact_id, user_id):
        raise LookupError("Contact introuvable.")
    limit = min(max(limit, 1), 200)
    terms = list(
        dict.fromkeys(
            value.strip()
            for value in [contact.display_name]
            + list(
                session.exec(
                    select(ContactAlias.alias).where(
                        ContactAlias.contact_id == contact_id
                    )
                ).all()
            )
            if value and value.strip()
        )
    )
    started = time.perf_counter()
    found: dict[int, dict] = {}
    for term in terms:
        results = search_document_text(
            session,
            user_id,
            term,
            index_sensitive=False,
            limit=limit,
        )
        for result in results:
            found.setdefault(result["document_id"], result)
            if len(found) >= limit:
                break
        if len(found) >= limit:
            break
    existing = session.exec(
        select(DocumentContact.document_id, DocumentContact.status).where(
            DocumentContact.contact_id == contact_id,
            DocumentContact.document_id.in_(list(found)),
        )
    ).all() if found else []
    existing_by_document = {document_id: status for document_id, status in existing}
    suggestions = [
        result
        for document_id, result in found.items()
        if document_id not in existing_by_document
    ]
    for result in suggestions:
        link_document(
            session,
            result["document_id"],
            contact_id,
            source=DocumentContactSource.TEXT_MATCH,
            status=DocumentContactStatus.SUGGESTED,
            note=result.get("snippet"),
            commit=False,
        )
    session.commit()
    return {
        "created": len(suggestions),
        "matches": len(found),
        "duration_ms": round((time.perf_counter() - started) * 1000, 2),
    }


def create_contact(
    session: Session,
    kind: ContactKind | str,
    display_name: str,
    created_by: int | None,
    *,
    first_name: str | None = None,
    last_name: str | None = None,
    organization_name: str | None = None,
    email: str | None = None,
    phone: str | None = None,
    address: str | None = None,
    notes: str | None = None,
    gender: str | None = None,
) -> Contact:
    from app.services.civility import clean as clean_gender  # noqa: PLC0415

    try:
        kind = ContactKind(kind)
    except ValueError as exc:
        raise ValueError("Le type de contact est invalide.") from exc
    display_name = display_name.strip()
    if not display_name or len(display_name) > 200:
        raise ValueError("Le nom du contact est obligatoire (200 caractères maximum).")
    email = email.strip() if email else None
    phone = phone.strip() if phone else None
    address = address.strip() if address else None
    notes = notes.strip() if notes else None
    if email and (len(email) > 254 or "@" not in email):
        raise ValueError("L’adresse e-mail est invalide.")
    if phone and len(phone) > 50:
        raise ValueError("Le téléphone ne peut pas dépasser 50 caractères.")
    if address and len(address) > 500:
        raise ValueError("L’adresse ne peut pas dépasser 500 caractères.")
    if notes and len(notes) > 10000:
        raise ValueError("Les notes ne peuvent pas dépasser 10 000 caractères.")
    first_name = (first_name or "").strip() or None
    last_name = (last_name or "").strip() or None
    organization_name = (organization_name or "").strip() or None
    if first_name and len(first_name) > 100:
        raise ValueError("Le prénom ne peut pas dépasser 100 caractères.")
    if last_name and len(last_name) > 100:
        raise ValueError("Le nom ne peut pas dépasser 100 caractères.")
    if organization_name and len(organization_name) > 200:
        raise ValueError("Le nom de l’organisation ne peut pas dépasser 200 caractères.")
    contact = Contact(
        kind=kind,
        display_name=display_name,
        first_name=first_name,
        last_name=last_name,
        gender=clean_gender(gender),
        organization_name=organization_name,
        email=email or None,
        phone=phone or None,
        address=address or None,
        notes=notes or None,
        user_id=created_by,
        created_by=created_by,
    )
    session.add(contact)
    session.flush()
    if email:
        _add_email_row(session, contact.id, email)
    if phone:
        _add_phone_row(session, contact.id, phone)
    session.commit()
    session.refresh(contact)
    return contact


def add_alias(
    session: Session, contact_id: int, alias: str, *, commit: bool = True
) -> ContactAlias:
    alias = alias.strip()
    alias_norm = normalize(alias)
    if not alias_norm or len(alias) > 200:
        raise ValueError("L’alias est obligatoire (200 caractères maximum).")
    if session.get(Contact, contact_id) is None:
        raise LookupError("Contact introuvable.")
    existing = session.exec(
        select(ContactAlias).where(
            ContactAlias.contact_id == contact_id,
            ContactAlias.alias_norm == alias_norm,
        )
    ).first()
    if existing is not None:
        return existing
    result = ContactAlias(contact_id=contact_id, alias=alias, alias_norm=alias_norm)
    session.add(result)
    if commit:
        session.commit()
        session.refresh(result)
    return result


def _drop_ended_tenant_role(session: Session, contact_id: int, property_id: int) -> date | None:
    """When a lease ends, its tenant becomes « ancien locataire »: the « locataire » role of the
    property goes, unless another lease of theirs is still in progress there. Returns its start."""
    from app.models import Tenant  # noqa: PLC0415

    today = date.today()
    in_progress = session.exec(select(Tenant).where(
        Tenant.contact_id == contact_id, Tenant.property_id == property_id,
        (Tenant.lease_end.is_(None)) | (Tenant.lease_end >= today))).first()
    current = session.exec(select(ContactProperty).where(
        ContactProperty.contact_id == contact_id, ContactProperty.property_id == property_id,
        ContactProperty.role == ContactRole.TENANT)).first()
    if current is None or in_progress is not None:
        return None
    start = current.start_date
    session.delete(current)
    return start


def link_property(
    session: Session,
    contact_id: int,
    property_id: int,
    role: ContactRole | str,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    notes: str | None = None,
    former: bool | None = None,
) -> ContactProperty:
    try:
        role = ContactRole(role)
    except ValueError as exc:
        raise ValueError("Le rôle du contact est invalide.") from exc
    if start_date and end_date and end_date < start_date:
        raise ValueError("La fin de la période ne peut pas précéder son début.")
    if notes and len(notes) > 2000:
        raise ValueError("Les notes du rôle ne peuvent pas dépasser 2 000 caractères.")
    if session.get(Contact, contact_id) is None:
        raise LookupError("Contact introuvable.")
    if role == ContactRole.FORMER_TENANT:
        start_date = _drop_ended_tenant_role(session, contact_id, property_id) or start_date
    existing = session.exec(
        select(ContactProperty).where(
            ContactProperty.contact_id == contact_id,
            ContactProperty.property_id == property_id,
            ContactProperty.role == role,
        )
    ).first()
    if existing is not None:
        existing.start_date = start_date or existing.start_date
        existing.end_date = end_date or existing.end_date
        existing.notes = notes.strip() if notes else existing.notes
        if former is not None:
            existing.former = former
        session.add(existing)
        session.commit()
        session.refresh(existing)
        return existing
    result = ContactProperty(
        contact_id=contact_id,
        property_id=property_id,
        role=role,
        start_date=start_date,
        end_date=end_date,
        notes=notes.strip() if notes else None,
        former=bool(former),
    )
    session.add(result)
    session.commit()
    session.refresh(result)
    return result


def link_document(
    session: Session,
    document_id: int,
    contact_id: int,
    *,
    role: ContactRole | str | None = None,
    source: DocumentContactSource | str = DocumentContactSource.MANUAL,
    status: DocumentContactStatus | str = DocumentContactStatus.CONFIRMED,
    page_hint: int | None = None,
    note: str | None = None,
    commit: bool = True,
) -> DocumentContact:
    document = session.get(Document, document_id)
    contact = session.get(Contact, contact_id)
    if document is None:
        raise LookupError("Document introuvable.")
    if contact is None:
        raise LookupError("Contact introuvable.")
    try:
        role = ContactRole(role) if role else None
        source = DocumentContactSource(source)
        status = DocumentContactStatus(status)
    except ValueError as exc:
        raise ValueError("Le rôle, la source ou le statut du lien est invalide.") from exc
    if page_hint is not None and page_hint < 1:
        raise ValueError("La page doit être supérieure ou égale à 1.")
    if note and len(note) > 2000:
        raise ValueError("La note ne peut pas dépasser 2 000 caractères.")
    result = session.exec(
        select(DocumentContact).where(
            DocumentContact.document_id == document_id,
            DocumentContact.contact_id == contact_id,
            DocumentContact.role == role,
        )
    ).first()
    if result is None:
        result = DocumentContact(
            document_id=document_id,
            contact_id=contact_id,
            role=role,
            source=source,
            status=status,
            page_hint=page_hint,
            note=note.strip() if note else None,
        )
    else:
        result.source = source
        result.status = status
        result.page_hint = page_hint or result.page_hint
        result.note = note.strip() if note else result.note
    session.add(result)
    if commit:
        session.commit()
        session.refresh(result)
    else:
        session.flush()
    return result


def merge_contacts(session: Session, keep_id: int, drop_id: int) -> Contact:
    if keep_id == drop_id:
        raise ValueError("Choisissez deux contacts différents.")
    keep = session.get(Contact, keep_id)
    drop = session.get(Contact, drop_id)
    if keep is None or drop is None:
        raise LookupError("Contact introuvable.")

    for association in list(
        session.exec(
            select(ContactProperty).where(ContactProperty.contact_id == drop_id)
        ).all()
    ):
        existing = session.exec(
            select(ContactProperty).where(
                ContactProperty.contact_id == keep_id,
                ContactProperty.property_id == association.property_id,
                ContactProperty.role == association.role,
            )
        ).first()
        if existing is None:
            association.contact_id = keep_id
            session.add(association)
        else:
            if association.start_date and (
                existing.start_date is None or association.start_date < existing.start_date
            ):
                existing.start_date = association.start_date
            if association.end_date is None:
                existing.end_date = None
            elif existing.end_date is not None:
                existing.end_date = max(existing.end_date, association.end_date)
            existing.notes = _combine_notes(existing.notes, association.notes)
            session.delete(association)

    for link in list(
        session.exec(select(DocumentContact).where(DocumentContact.contact_id == drop_id)).all()
    ):
        existing = session.exec(
            select(DocumentContact).where(
                DocumentContact.document_id == link.document_id,
                DocumentContact.contact_id == keep_id,
                DocumentContact.role == link.role,
            )
        ).first()
        if existing is None:
            link.contact_id = keep_id
            session.add(link)
        else:
            existing.status = _merged_status(existing.status, link.status)
            if link.source == DocumentContactSource.MANUAL:
                existing.source = link.source
            existing.page_hint = existing.page_hint or link.page_hint
            existing.note = _combine_notes(existing.note, link.note)
            session.delete(link)

    for tenant in session.exec(select(Tenant).where(Tenant.contact_id == drop_id)).all():
        tenant.contact_id = keep_id
        session.add(tenant)
    for application in session.exec(
        select(LoanApplication).where(LoanApplication.bank_contact_id == drop_id)
    ).all():
        application.bank_contact_id = keep_id
        session.add(application)

    for field in (
        "first_name",
        "last_name",
        "organization_name",
        "email",
        "phone",
        "address",
    ):
        if not getattr(keep, field):
            setattr(keep, field, getattr(drop, field))
    keep.notes = _combine_notes(keep.notes, drop.notes)
    session.add(keep)
    session.flush()

    for row in list(
        session.exec(select(ContactEmail).where(ContactEmail.contact_id == drop_id)).all()
    ):
        _add_email_row(session, keep_id, row.email)
    for row in list(
        session.exec(select(ContactPhone).where(ContactPhone.contact_id == drop_id)).all()
    ):
        _add_phone_row(session, keep_id, row.phone)
    refresh_primary_points(session, keep)

    for interaction in list(
        session.exec(select(Interaction).where(Interaction.contact_id == drop_id)).all()
    ):
        duplicate = (
            interaction.external_id is not None
            and session.exec(
                select(Interaction.id).where(
                    Interaction.contact_id == keep_id,
                    Interaction.source == interaction.source,
                    Interaction.external_id == interaction.external_id,
                )
            ).first()
            is not None
        )
        if duplicate:
            session.delete(interaction)
        else:
            interaction.contact_id = keep_id
            session.add(interaction)
    session.flush()

    for alias in list(
        session.exec(select(ContactAlias).where(ContactAlias.contact_id == drop_id)).all()
    ):
        exists = session.exec(
            select(ContactAlias.id).where(
                ContactAlias.contact_id == keep_id,
                ContactAlias.alias_norm == alias.alias_norm,
            )
        ).first()
        if exists is None:
            alias.contact_id = keep_id
            session.add(alias)
        else:
            session.delete(alias)
    if normalize(keep.display_name) != normalize(drop.display_name):
        add_alias(session, keep_id, drop.display_name, commit=False)
    from app.models import ContactDocumentRule  # noqa: PLC0415

    for rule in session.exec(select(ContactDocumentRule).where(ContactDocumentRule.contact_id == drop_id)).all():
        rule.contact_id = keep_id
        session.add(rule)
    session.delete(drop)
    session.commit()
    session.refresh(keep)
    return keep


def _merged_status(
    first: DocumentContactStatus, second: DocumentContactStatus
) -> DocumentContactStatus:
    if (
        first == DocumentContactStatus.CONFIRMED
        or second == DocumentContactStatus.CONFIRMED
    ):
        return DocumentContactStatus.CONFIRMED
    if (
        first == DocumentContactStatus.REJECTED
        or second == DocumentContactStatus.REJECTED
    ):
        return DocumentContactStatus.REJECTED
    return DocumentContactStatus.SUGGESTED


def _combine_notes(first: str | None, second: str | None) -> str | None:
    notes = list(dict.fromkeys(value.strip() for value in (first, second) if value and value.strip()))
    return "\n".join(notes) or None


def link_folder_documents(
    session: Session,
    contact_id: int,
    folder_id: int,
    *,
    role: ContactRole | str | None = None,
) -> int:
    folder = session.get(Folder, folder_id)
    if folder is None:
        raise LookupError("Dossier introuvable.")
    documents = session.exec(
        select(Document.id).where(
            Document.property_id == folder.property_id,
            Document.folder_id == folder_id,
            Document.trashed_at.is_(None),
        )
    ).all()
    return link_documents(session, contact_id, list(documents), role=role)


def link_documents(session: Session, contact_id: int, document_ids: list[int], *,
                   role: ContactRole | str | None = None) -> int:
    """Link these documents to the contact at once, confirmed (a link already there is kept)."""
    for document_id in document_ids:
        link_document(
            session,
            document_id,
            contact_id,
            role=role,
            source=DocumentContactSource.MANUAL,
            status=DocumentContactStatus.CONFIRMED,
            commit=False,
        )
    session.commit()
    return len(document_ids)


def link_application_documents(
    session: Session,
    contact_id: int,
    application_id: int,
    *,
    role: ContactRole | str | None = None,
) -> int:
    application = session.get(LoanApplication, application_id)
    if application is None:
        raise LookupError("Demande de prêt introuvable.")
    document_ids = session.exec(
        select(ApplicationDocument.document_id).where(
            ApplicationDocument.application_id == application_id
        )
    ).all()
    for document_id in document_ids:
        link_document(
            session,
            document_id,
            contact_id,
            role=role,
            source=DocumentContactSource.MANUAL,
            status=DocumentContactStatus.CONFIRMED,
            commit=False,
        )
    session.commit()
    return len(document_ids)


def list_property_contacts(
    session: Session, property_id: int, user_id: int
) -> list[tuple[ContactProperty, Contact]]:
    return list(
        session.exec(
            select(ContactProperty, Contact)
            .join(Contact, Contact.id == ContactProperty.contact_id)
            .where(ContactProperty.property_id == property_id, Contact.user_id == user_id)
            .order_by(ContactProperty.role, Contact.display_name.collate("NOCASE"))
        ).all()
    )


def list_contacts_for_property(
    session: Session, property_id: int, user_id: int
) -> list[Contact]:
    return list(
        session.exec(
            select(Contact)
            .join(ContactProperty, ContactProperty.contact_id == Contact.id)
            .where(ContactProperty.property_id == property_id, Contact.user_id == user_id)
            .distinct()
            .order_by(Contact.display_name.collate("NOCASE"))
        ).all()
    )


def list_visible_contacts(session: Session, user_id: int) -> list[Contact]:
    return list(
        session.exec(
            visible_contacts_query(session, user_id).order_by(
                Contact.display_name.collate("NOCASE")
            )
        ).all()
    )


def deletion_blockers(session: Session, contact: Contact, today: date | None = None) -> list[dict]:
    """Why a contact cannot be deleted: a lease of theirs not ended yet (no end date, or one
    today or later), or a tenant role not yet former. Each: property, tenant (or None), reason."""
    from app.models import Property, Tenant  # noqa: PLC0415
    from app.services import contact_roles  # noqa: PLC0415

    today = today or date.today()
    blockers = []
    leases = session.exec(select(Tenant).where(Tenant.contact_id == contact.id)).all()
    for tenant in leases:
        if tenant.lease_end is None or tenant.lease_end >= today:
            blockers.append({"property": session.get(Property, tenant.property_id), "tenant": tenant,
                             "reason": "lease"})
    blocked = {row["property"].id for row in blockers}
    roles = session.exec(select(ContactProperty).where(
        ContactProperty.contact_id == contact.id, ContactProperty.role == ContactRole.TENANT)).all()
    ended = {tenant.property_id for tenant in leases if tenant.lease_end is not None and tenant.lease_end < today}
    for association in roles:
        if association.property_id in ended:
            continue  # the lease has ended: the role follows it
        if association.property_id not in blocked and not contact_roles.is_former(association, today):
            blockers.append({"property": session.get(Property, association.property_id), "tenant": None,
                             "association": association, "reason": "role"})
    return blockers


def delete_contact(session: Session, contact: Contact, today: date | None = None) -> str:
    """Delete a contact with its e-mails, phones, aliases, roles, document links and exchanges.
    Leases keep the tenant's name and amounts (their link to the contact is cleared). Refused
    while the contact is the tenant of a lease in progress."""
    blockers = deletion_blockers(session, contact, today)
    if blockers:
        names = ", ".join(f"« {row['property'].name} »" for row in blockers)
        raise ValueError(
            f"{contact.display_name} est locataire en cours ({names}). Terminez d’abord le bail en indiquant sa "
            "date de fin sur la page du bien : le contact passe alors en ancien locataire et peut être supprimé."
        )
    name = contact.display_name
    session.delete(contact)
    session.commit()
    return name
