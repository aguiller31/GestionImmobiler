"""Who appears on documents: the landlord (the user's profile) and the tenant (name and
postal address)."""

from __future__ import annotations

from sqlmodel import Session, select

from app.models import Contact, Entity, Property, PropertyKind, Tenant, User

ENTITY_KINDS = {"sci_ir": "SCI à l’impôt sur le revenu", "sci_is": "SCI à l’impôt sur les sociétés",
                "indivision": "Indivision", "other": "Autre structure"}


def entity_of(property_: Property | None) -> Entity | None:
    if property_ is None or not getattr(property_, "entity_id", None):
        return None
    session = Session.object_session(property_)
    return session.get(Entity, property_.entity_id) if session is not None else None


def person_name(user: User) -> str:
    full = " ".join(part.strip() for part in (user.first_name, user.last_name) if part and part.strip())
    return full or user.name


def display_name(user: User, property_: Property | None = None) -> str:
    """« Prénom Nom » from the profile, else the user name; for a property owned by an SCI,
    « SCI X, représentée par Prénom Nom »."""
    entity = entity_of(property_)
    if entity is not None:
        return f"{entity.name}, représentée par {person_name(user)}"
    return person_name(user)


def landlord_lines(user: User, property_: Property | None = None) -> list[str]:
    """Address lines (the SCI's, with its SIREN, when it owns the property), then the user's
    phone and e-mail."""
    entity = entity_of(property_)
    address = entity.address if entity is not None and entity.address else user.postal_address
    lines = [line.strip() for line in (address or "").splitlines() if line.strip()]
    if entity is not None and entity.siren:
        lines.append(f"SIREN {entity.siren}")
    if user.phone:
        lines.append(f"Tél. {user.phone}")
    if user.email:
        lines.append(user.email)
    return lines


def tenant_address(tenant: Tenant, property_: Property) -> list[str]:
    """The tenant's postal address: their contact's address, else the rented home (not for a
    parking or a cellar, where the tenant does not live), else nothing."""
    session = Session.object_session(tenant)
    contact = session.get(Contact, tenant.contact_id) if session is not None and tenant.contact_id else None
    address = (contact.address or "").strip() if contact is not None else ""
    if not address and property_.kind not in (PropertyKind.PARKING, PropertyKind.CELLAR):
        address = property_.address + (f", lot {property_.lot}" if property_.lot else "")
    return [line.strip() for line in address.splitlines() if line.strip()]


def gmail_address(user) -> str | None:
    """The user's Gmail address (first Gmail mail account), or None: mailto links then open
    Gmail's compose window instead of a desktop mail program that may not exist."""
    from app.models import MailAccount  # noqa: PLC0415

    session = Session.object_session(user) if user is not None else None
    if session is None or user.id is None:
        return None
    for account in session.exec(select(MailAccount).where(MailAccount.user_id == user.id).order_by(MailAccount.id)).all():
        host = (account.imap_host or "").lower()
        if "gmail" in host or "googlemail" in host or (account.username or "").lower().endswith(("@gmail.com", "@googlemail.com")):
            return account.username
    return None
