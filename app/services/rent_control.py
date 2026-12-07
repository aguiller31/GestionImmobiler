"""Rent control (encadrement des loyers): in the towns that apply it, the rent excluding charges
of a lease signed or renewed may not exceed the « loyer de référence majoré » (per m², set by a
prefectoral order for the area, the number of rooms, the period of construction and furnished or
not) times the living surface, unless a justified « complément de loyer » is added.

The landlord enters the two reference values of their home on the property; the app computes the
cap and warns when a current lease is above it.
"""

from __future__ import annotations

from app.models import Property, Tenant


def cap_cents(property_: Property) -> int | None:
    """Highest monthly rent excluding charges allowed, or None when not set up."""
    if not property_.rent_reference_max_cents or not property_.surface_m2:
        return None
    return round(property_.rent_reference_max_cents * property_.surface_m2)


def reference_cents(property_: Property) -> int | None:
    if not property_.rent_reference_cents or not property_.surface_m2:
        return None
    return round(property_.rent_reference_cents * property_.surface_m2)


def excess_cents(property_: Property, tenant: Tenant) -> int:
    """How much the lease's rent goes over the cap (0 when within it or not set up)."""
    cap = cap_cents(property_)
    return max(0, tenant.rent_cents - cap) if cap is not None else 0
