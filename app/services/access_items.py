"""Keys, badges and remotes of a property: how many, which number, who holds them.

Useful for every property, and the main thing to follow for a parking space: the tenant gets a
badge or a remote, to be handed back at the end of the lease.
"""

from __future__ import annotations

from datetime import date

from sqlmodel import Session, select

from app.models import AccessItem, Tenant

KINDS = {
    "key": "Clé",
    "badge": "Badge",
    "remote": "Télécommande",
    "card": "Carte d’accès",
    "other": "Autre",
}


def _day(form, key: str) -> date | None:
    raw = str(form.get(key, "")).strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError("Date invalide.") from exc


def parse_form(session: Session, property_id: int, form) -> dict:
    kind = str(form.get("kind", "key"))
    if kind not in KINDS:
        raise ValueError("Type inconnu.")
    raw_quantity = str(form.get("quantity", "1")).strip() or "1"
    if not raw_quantity.isdigit() or not 1 <= int(raw_quantity) <= 99:
        raise ValueError("La quantité doit être un nombre entre 1 et 99.")
    raw_tenant = str(form.get("tenant_id", "")).strip()
    tenant_id = int(raw_tenant) if raw_tenant.isdigit() else None
    if tenant_id is not None:
        tenant = session.get(Tenant, tenant_id)
        if tenant is None or tenant.property_id != property_id:
            raise ValueError("Locataire inconnu.")
    handed_on, returned_on = _day(form, "handed_on"), _day(form, "returned_on")
    if handed_on and returned_on and returned_on < handed_on:
        raise ValueError("La restitution doit suivre la remise.")
    return {
        "kind": kind, "quantity": int(raw_quantity), "tenant_id": tenant_id,
        "label": str(form.get("label", "")).strip()[:120] or None,
        "handed_on": handed_on if tenant_id else None, "returned_on": returned_on if tenant_id else None,
        "notes": str(form.get("notes", "")).strip()[:500] or None,
    }


def add(session: Session, property_id: int, values: dict) -> AccessItem:
    item = AccessItem(property_id=property_id, **values)
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def get(session: Session, property_id: int, item_id: int) -> AccessItem:
    item = session.get(AccessItem, item_id)
    if item is None or item.property_id != property_id:
        raise LookupError("Élément introuvable.")
    return item


def update(session: Session, item: AccessItem, values: dict) -> AccessItem:
    for key, value in values.items():
        setattr(item, key, value)
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def mark_returned(session: Session, item: AccessItem, day: date | None = None) -> AccessItem:
    item.returned_on = day or date.today()
    session.add(item)
    session.commit()
    return item


def delete(session: Session, item: AccessItem) -> None:
    session.delete(item)
    session.commit()


def list_for(session: Session, property_id: int, tenants: list[Tenant]) -> list[dict]:
    """Rows with the holder's name; items still out with a former tenant are flagged."""
    names = {tenant.id: tenant for tenant in tenants}
    today = date.today()
    rows = []
    for item in session.exec(select(AccessItem).where(AccessItem.property_id == property_id)
                             .order_by(AccessItem.kind, AccessItem.id)).all():
        tenant = names.get(item.tenant_id)
        out = tenant is not None and item.returned_on is None
        rows.append({
            "item": item, "kind": KINDS.get(item.kind, item.kind), "tenant": tenant, "out": out,
            "overdue": out and tenant.lease_end is not None and tenant.lease_end < today,
        })
    return rows
