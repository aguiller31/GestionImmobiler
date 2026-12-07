"""Who appears on documents: the landlord (the user's profile) and the tenant (name and
postal address)."""

from __future__ import annotations

from sqlmodel import Session

from app.models import Contact, Property, PropertyKind, Tenant, User


def display_name(user: User) -> str:
    """« Prénom Nom » from the profile, else the user name."""
    full = " ".join(part.strip() for part in (user.first_name, user.last_name) if part and part.strip())
    return full or user.name


def landlord_lines(user: User) -> list[str]:
    """Address lines, then phone and e-mail, as filled in the profile."""
    lines = [line.strip() for line in (user.postal_address or "").splitlines() if line.strip()]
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
