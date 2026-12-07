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


def missing_documents(session: Session, property_: Property, tenant: Tenant, user) -> list[str]:
    """Documents of the rental file still missing (not optional) for the candidate retained for
    this lease, tenant and guarantors; empty when the lease does not come from a candidate."""
    from app.models import Candidate  # noqa: PLC0415
    from app.services import candidate_docs, candidates  # noqa: PLC0415

    candidate = session.exec(select(Candidate).where(Candidate.tenant_id == tenant.id)).first()
    if candidate is None:
        return []
    owner = candidate_docs.owner_of(session, property_.id, user)
    tenant_list, guarantor_list = candidate_docs.lists(owner)
    mine = candidate_docs.for_candidate(list(tenant_list), candidate)
    return candidate_docs.progress(candidate, candidates.checked(candidate), mine, list(guarantor_list),
                                   candidates.guarantors_of(session, candidate.id))["missing"]


def signing(session: Session, property_: Property, tenant: Tenant, user) -> dict:
    """What the tenant prepares for the signing, and how the signing goes: the same list for the
    draft lease, the e-mail sending it and the lease page."""
    from app.services.guarantees import guarantor_names  # noqa: PLC0415

    first = lease_doc.first_period(tenant)
    start = tenant.lease_start.strftime("%d/%m/%Y")
    guarantors = guarantor_names(session, tenant)
    sureties = [name for name in guarantors if not name.startswith("Visale")]
    missing = missing_documents(session, property_, tenant, user)
    items = []
    if missing:
        items.append("Les pièces encore manquantes de votre dossier de location : " + " ; ".join(missing) + ".")
    items += [
        "L’attestation d’assurance habitation (risques locatifs) à votre nom pour le logement, valable à compter du "
        f"{start} : elle est obligatoire le jour de la signature du bail, sans elle le bail n’est pas signé.",
        f"Le virement de {_euros(first['at_signing'])} le jour de la signature : dépôt de garantie "
        f"{_euros(first['deposit'])} et premier loyer charges comprises {_euros(first['total'])}"
        + ("" if first["full"] else f" (au prorata, {first['days']} jours sur {first['days_in_month']})") + ".",
        "Une pièce d’identité de chaque signataire.",
    ]
    if sureties:
        items.append("L’acte de cautionnement signé par " + ", ".join(sureties)
                     + ", avec la mention manuscrite, et sa pièce d’identité.")
    if any(name.startswith("Visale") for name in guarantors):
        items.append("Le visa Visale à votre nom pour ce logement.")
    items.append(f"Un contrat d’électricité à votre nom à compter du {start} (et de gaz le cas échéant).")
    steps = [
        "Relecture du projet de bail : signalez-moi toute erreur ou question avant le rendez-vous.",
        "Le jour de la signature : remise de l’attestation d’assurance et des pièces manquantes, vérification du "
        "virement reçu.",
        "Signature du bail en autant d’exemplaires que de signataires : paraphe de chaque page, mention « Lu et "
        "approuvé », date et signature" + (" ; signature de l’acte de cautionnement." if sureties else "."),
        "État des lieux d’entrée" + (" et inventaire du mobilier" if lease_doc.load_options(property_, tenant)["furnished"] else "")
        + ", relevé des compteurs, puis remise des clés.",
        "Après l’entrée : mise en service de l’électricité à votre nom avec le relevé des compteurs ; la taxe "
        "d’ordures ménagères vous sera demandée chaque année au 1er novembre, avec son justificatif.",
    ]
    return {"items": items, "steps": steps, "missing": missing, "first": first}
