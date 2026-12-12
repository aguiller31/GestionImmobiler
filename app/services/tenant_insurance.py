"""The tenant's home insurance certificate, asked every year.

A tenant of a dwelling must insure it against rental risks and show the certificate at signing,
then every year when asked (loi du 6 juillet 1989, art. 7 g). The application reminds the landlord
a year after the last certificate received, or on the lease anniversary when none was recorded.
Parking spaces and cellars are left out: the obligation is for dwellings.
"""

from __future__ import annotations

import calendar
from datetime import date

from sqlmodel import Session

from app.models import PropertyKind, Tenant

DWELLINGS = {PropertyKind.APARTMENT, PropertyKind.OTHER}


def _years_later(day: date, years: int) -> date:
    year = day.year + years
    return date(year, day.month, min(day.day, calendar.monthrange(year, day.month)[1]))


def due_date(tenant: Tenant, kind: PropertyKind, today: date) -> date | None:
    """When to ask the next certificate; None when not needed (not a dwelling, lease over or not
    started)."""
    if kind not in DWELLINGS or tenant.lease_start > today:
        return None
    if tenant.lease_end is not None and tenant.lease_end < today:
        return None
    if tenant.insurance_checked_on is not None:
        return _years_later(tenant.insurance_checked_on, 1)
    years = today.year - tenant.lease_start.year
    anniversary = _years_later(tenant.lease_start, years)
    if anniversary < today:
        anniversary = _years_later(tenant.lease_start, years + 1)
    return anniversary


def record(session: Session, tenant: Tenant, day: date) -> Tenant:
    """The certificate was received on ``day``."""
    if day > date.today():
        raise ValueError("La date de l’attestation ne peut pas être dans le futur.")
    tenant.insurance_checked_on = day
    session.add(tenant)
    session.commit()
    session.refresh(tenant)
    return tenant
