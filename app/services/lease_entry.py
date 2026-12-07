"""What to do when a lease starts: the transfer at signing, then what the tenant sends once the
lease is signed. Created as tasks of the property, once (a task with the same title is kept)."""

from __future__ import annotations

from datetime import date, timedelta

from sqlmodel import Session, select

from app.models import Property, PropertyContract, Task, Tenant
from app.services import lease_doc


def _euros(cents: int) -> str:
    return lease_doc._euros(cents)


def entry_titles(session: Session, property_: Property, tenant: Tenant) -> list[tuple[str, object]]:
    """(title, due date) of each step, in order."""
    start = tenant.lease_start
    first = lease_doc.first_period(tenant)
    electricity = session.exec(select(PropertyContract).where(
        PropertyContract.property_id == property_.id, PropertyContract.kind.in_(("electricity", "gas")),
        PropertyContract.end_on.is_(None))).all()
    to_close = ", ".join(f"{row.provider}" for row in electricity if row.vacancy_only)
    steps = [
        (f"Signature du bail de {tenant.name} : virement de {_euros(first['at_signing'])} reçu "
         f"(dépôt {_euros(first['deposit'])} + premier loyer {_euros(first['total'])})", start),
        (f"{tenant.name} : attestation d’assurance habitation reçue", start),
        (f"{tenant.name} : contrat d’électricité à son nom au {start.strftime('%d/%m/%Y')}"
         + (f" — résilier le contrat de vacance ({to_close})" if to_close else ""), start + timedelta(days=7)),
        (f"État des lieux d’entrée de {tenant.name} (relever les compteurs)", start),
    ]
    if lease_doc.load_options(property_, tenant)["teom"]:
        november = date(start.year, 11, 1)
        november = november if november >= start else date(start.year + 1, 11, 1)
        steps.append((f"{tenant.name} : envoyer le justificatif de la taxe d’ordures ménagères (avis de taxe "
                      f"foncière) à régler en plus — chaque 1er novembre", november))
    return [(title[:200], due) for title, due in steps]


def create_entry_tasks(session: Session, property_: Property, tenant: Tenant, user_id: int | None) -> int:
    """Add the missing steps; returns how many tasks were created."""
    existing = set(session.exec(select(Task.title).where(Task.property_id == property_.id)).all())
    created = 0
    for title, due in entry_titles(session, property_, tenant):
        if title in existing:
            continue
        session.add(Task(property_id=property_.id, title=title, due_date=due, created_by=user_id))
        created += 1
    session.commit()
    return created
