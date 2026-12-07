"""Shared tenancy (colocation) on a single lease: the co-tenants, their share of the rent, and
when the solidarity of one who left ends (loi du 6 juillet 1989, art. 8-1: when someone replaces
them on the lease, at the latest six months after their notice ends)."""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date

from sqlmodel import Session, select

from app.models import CoTenant, Tenant

FULL_SHARE_BP = 10_000


def _add_months(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def solidarity_ends(cotenant: CoTenant) -> date | None:
    return _add_months(cotenant.left_on, 6) if cotenant.left_on else None


def for_tenants(session: Session, tenant_ids: list[int]) -> dict[int, list[CoTenant]]:
    grouped: dict[int, list[CoTenant]] = defaultdict(list)
    if tenant_ids:
        for row in session.exec(select(CoTenant).where(CoTenant.tenant_id.in_(tenant_ids)).order_by(CoTenant.id)).all():
            grouped[row.tenant_id].append(row)
    return dict(grouped)


def names(session: Session, tenant: Tenant, on: date | None = None) -> list[str]:
    """Co-tenants present on a day (for the lease and the receipts)."""
    on = on or date.today()
    return [row.name for row in for_tenants(session, [tenant.id]).get(tenant.id, [])
            if not row.left_on or row.left_on >= on]


def share_amount(tenant: Tenant, cotenant: CoTenant) -> int | None:
    if cotenant.share_bp is None:
        return None
    return ((tenant.rent_cents + tenant.charges_cents) * cotenant.share_bp + FULL_SHARE_BP // 2) // FULL_SHARE_BP


def _share(raw: str) -> int | None:
    text = raw.strip().replace("%", "").replace(",", ".").strip()
    if not text:
        return None
    try:
        whole, _, decimals = text.partition(".")
        bp = int(whole or "0") * 100 + int((decimals + "00")[:2] or "0")
    except ValueError as exc:
        raise ValueError("Part du loyer invalide (en %).") from exc
    if not 0 < bp <= FULL_SHARE_BP:
        raise ValueError("La part du loyer doit être comprise entre 0 et 100 %.")
    return bp


def _day(raw: str, label: str) -> date | None:
    raw = raw.strip()
    try:
        return date.fromisoformat(raw) if raw else None
    except ValueError as exc:
        raise ValueError(f"{label} invalide.") from exc


def add(session: Session, tenant: Tenant, form) -> CoTenant:
    name = str(form.get("name", "")).strip()[:150]
    if not name:
        raise ValueError("Indiquez le nom du colocataire.")
    share = _share(str(form.get("share", "")))
    present = [row for row in for_tenants(session, [tenant.id]).get(tenant.id, []) if not row.left_on]
    if share is not None and sum(row.share_bp or 0 for row in present) + share > FULL_SHARE_BP:
        raise ValueError("Le total des parts dépasse 100 %.")
    row = CoTenant(
        tenant_id=tenant.id, name=name,
        email=str(form.get("email", "")).strip()[:254] or None,
        phone=str(form.get("phone", "")).strip()[:50] or None,
        share_bp=share, joined_on=_day(str(form.get("joined_on", "")), "Date d’arrivée"),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def get(session: Session, tenant: Tenant, cotenant_id: int) -> CoTenant:
    row = session.get(CoTenant, cotenant_id)
    if row is None or row.tenant_id != tenant.id:
        raise LookupError("Colocataire introuvable.")
    return row


def leave(session: Session, row: CoTenant, left_on: date) -> CoTenant:
    row.left_on = left_on
    session.add(row)
    session.commit()
    return row


def delete(session: Session, row: CoTenant) -> None:
    session.delete(row)
    session.commit()
