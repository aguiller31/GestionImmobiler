"""Rental candidates of a property: contact, status, income, guarantee, the documents checked
against the editable list of services/candidate_docs.py and a link to their DossierFacile file.

No document of a candidate is stored here: DossierFacile (the State's service) holds the files.
As the CNIL recommends, candidates who were not chosen are deleted three months later.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

from app.timeutil import utcnow

from sqlmodel import Session, select

from app.models import Candidate, CandidateGuarantor, Property
from app.services import candidate_docs
from app.services.charges import parse_amount

STATUSES = {
    "new": "Nouveau",
    "visit": "Visite prévue",
    "visited": "Visité",
    "file": "Dossier complet",
    "accepted": "Retenu",
    "refused": "Non retenu",
    "withdrawn": "Désisté",
}
CLOSED = ("refused", "withdrawn")
GUARANTEES = {"": "Aucune", "person": "Garant", "visale": "Visale", "other": "Autre (caution bancaire…)"}
RETENTION_DAYS = 90


def _now() -> datetime:
    return utcnow()


def purge_closed(session: Session, property_id: int, now: datetime | None = None) -> int:
    limit = (now or _now()) - timedelta(days=RETENTION_DAYS)
    rows = session.exec(select(Candidate).where(
        Candidate.property_id == property_id, Candidate.status.in_(CLOSED), Candidate.updated_at < limit,
    )).all()
    from app.services import candidate_contacts  # noqa: PLC0415

    for row in rows:
        candidate_contacts.release(session, row)
        session.delete(row)
    if rows:
        session.commit()
    return len(rows)


def checked(candidate: Candidate) -> set[str]:
    try:
        keys = json.loads(candidate.checklist or "[]")
    except ValueError:
        return set()
    return {key for key in keys if isinstance(key, str)} if isinstance(keys, list) else set()


def set_documents(session: Session, candidate: Candidate, keys: list[str], tenant, guarantor) -> Candidate:
    """Store the documents checked; keys not in the current lists are dropped."""
    sections = list(tenant) + list(guarantor)
    for _, extra, _ in candidate_docs.guarantor_blocks(candidate, list(guarantor), guarantors_of(session, candidate.id)):
        sections += extra
    known = {key for section in sections for item in section.items for key in item.keys()}
    candidate.checklist = json.dumps(sorted(set(keys) & known), ensure_ascii=False)
    candidate.updated_at = _now()
    session.add(candidate)
    session.commit()
    return candidate


def effort_ratio(candidate: Candidate, monthly_cost_cents: int) -> float | None:
    """Income divided by rent + charges (3 or more is the usual requirement). Display only."""
    if not candidate.income_cents or not monthly_cost_cents:
        return None
    return candidate.income_cents / monthly_cost_cents


def guarantors_of(session: Session, candidate_id: int) -> list[CandidateGuarantor]:
    return list(session.exec(select(CandidateGuarantor).where(
        CandidateGuarantor.candidate_id == candidate_id).order_by(CandidateGuarantor.id)).all())


def _ratio(income_cents: int | None, monthly_cost_cents: int) -> float | None:
    if not income_cents or not monthly_cost_cents:
        return None
    return income_cents / monthly_cost_cents


def needs_guarantor_hint(candidate: Candidate, monthly_cost_cents: int, guarantors: list) -> bool:
    """No income (a student…) or less than three times the rent, and no guarantor yet."""
    if guarantors or candidate.guarantee in ("person", "visale", "other"):
        return False
    ratio = effort_ratio(candidate, monthly_cost_cents)
    return ratio is None or ratio < candidate_docs.MIN_RATIO


def list_for(session: Session, property_: Property, monthly_cost_cents: int, tenant=(), guarantor=()) -> list[dict]:
    purge_closed(session, property_.id)
    rows = session.exec(select(Candidate).where(Candidate.property_id == property_.id)).all()
    order = list(STATUSES)
    rows = sorted(rows, key=lambda row: (row.status in CLOSED, -order.index(row.status) if row.status in order else 0, row.id))
    by_candidate: dict[int, list[CandidateGuarantor]] = {}
    if rows:
        for person in session.exec(select(CandidateGuarantor).where(
                CandidateGuarantor.candidate_id.in_([row.id for row in rows])).order_by(CandidateGuarantor.id)).all():
            by_candidate.setdefault(person.candidate_id, []).append(person)
    result = []
    for row in rows:
        done = checked(row)
        people = by_candidate.get(row.id, [])
        mine = candidate_docs.for_candidate(list(tenant), row)
        guarantors_income = sum(person.income_cents or 0 for person in people)
        result.append({
            "candidate": row, "checked": done, "ratio": effort_ratio(row, monthly_cost_cents),
            "guarantors": people, "guarantors_income": guarantors_income,
            "ratio_with": _ratio((row.income_cents or 0) + guarantors_income, monthly_cost_cents) if people else None,
            "blocks": candidate_docs.guarantor_blocks(row, list(guarantor), people),
            "ask_guarantor": needs_guarantor_hint(row, monthly_cost_cents, people),
            "tenant": mine, "suggest_guarantee": candidate_docs.suggest_guarantee(row, people),
            "docs": candidate_docs.progress(row, done, mine, list(guarantor), people),
        })
    return result


def _guarantor_values(form) -> dict:
    name = _text(form, "name", 150)
    if not name:
        raise ValueError("Indiquez le nom du garant.")
    email = _text(form, "email", 254)
    if email and "@" not in email:
        raise ValueError("L’adresse e-mail du garant est invalide.")
    raw_income = str(form.get("income", "")).strip()
    return dict(name=name, relation=_text(form, "relation", 60), email=email, phone=_text(form, "phone", 50),
                income_cents=parse_amount(raw_income, "revenus du garant") if raw_income else None)


def add_guarantor(session: Session, candidate: Candidate, form) -> CandidateGuarantor:
    person = CandidateGuarantor(candidate_id=candidate.id, **_guarantor_values(form))
    if not candidate.guarantee:
        candidate.guarantee = "person"  # a guarantor offered: its documents are followed
    candidate.updated_at = _now()
    session.add_all([person, candidate])
    session.commit()
    session.refresh(person)
    return person


def update_guarantor(session: Session, candidate: Candidate, guarantor_id: int, form) -> CandidateGuarantor:
    """Edit a guarantor; their checks are kept (keyed by id)."""
    person = session.get(CandidateGuarantor, guarantor_id)
    if person is None or person.candidate_id != candidate.id:
        raise LookupError("Garant introuvable.")
    for key, value in _guarantor_values(form).items():
        setattr(person, key, value)
    candidate.updated_at = _now()
    session.add_all([person, candidate])
    session.commit()
    session.refresh(person)
    return person


def delete_guarantor(session: Session, candidate: Candidate, guarantor_id: int) -> None:
    person = session.get(CandidateGuarantor, guarantor_id)
    if person is None or person.candidate_id != candidate.id:
        raise LookupError("Garant introuvable.")
    prefix = f"g{person.id}:"
    candidate.checklist = json.dumps(sorted(key for key in checked(candidate) if not key.startswith(prefix)),
                                     ensure_ascii=False)
    session.delete(person)
    session.add(candidate)
    session.commit()


def _text(form, key: str, limit: int) -> str | None:
    value = str(form.get(key, "")).strip()[:limit]
    return value or None


def apply_form(candidate: Candidate, form) -> Candidate:
    name = _text(form, "name", 150)
    if not name:
        raise ValueError("Indiquez le nom du candidat.")
    status = str(form.get("status", candidate.status or "new"))
    if status not in STATUSES:
        raise ValueError("Statut inconnu.")
    given = ([str(value) for value in form.getlist("occupation")] if hasattr(form, "getlist")
             else str(form.get("occupation", "")).split(","))
    given = [value.strip() for value in given if value.strip()]
    if any(value not in candidate_docs.OCCUPATIONS for value in given):
        raise ValueError("Situation professionnelle inconnue.")
    occupation = ",".join(key for key in candidate_docs.OCCUPATIONS if key in given)
    guarantee = str(form.get("guarantee", ""))
    if guarantee not in GUARANTEES:
        raise ValueError("Garantie inconnue.")
    url = _text(form, "dossier_url", 300)
    if url and not url.startswith("https://"):
        raise ValueError("Le lien du dossier doit commencer par https://")
    raw_income = str(form.get("income", "")).strip()
    raw_visit = str(form.get("visit_at", "")).strip()
    try:
        visit_at = datetime.fromisoformat(raw_visit) if raw_visit else None
    except ValueError as exc:
        raise ValueError("Date de visite invalide.") from exc
    candidate.name = name
    candidate.email = _text(form, "email", 254)
    candidate.phone = _text(form, "phone", 50)
    candidate.status = status
    candidate.income_cents = parse_amount(raw_income, "revenus mensuels") if raw_income else None
    candidate.occupation = occupation or None
    candidate.guarantee = guarantee or None
    candidate.dossier_url = url
    candidate.visit_at = visit_at
    candidate.notes = _text(form, "notes", 2000)
    candidate.updated_at = _now()
    return candidate


def add(session: Session, property_id: int, form, user_id: int | None = None) -> Candidate:
    from app.services import candidate_contacts  # noqa: PLC0415

    candidate = apply_form(Candidate(property_id=property_id, name="", status="new"), form)
    session.add(candidate)
    session.flush()
    candidate_contacts.sync(session, candidate, user_id, commit=False)
    session.commit()
    session.refresh(candidate)
    return candidate


def get(session: Session, property_id: int, candidate_id: int) -> Candidate:
    candidate = session.get(Candidate, candidate_id)
    if candidate is None or candidate.property_id != property_id:
        raise LookupError("Candidat introuvable.")
    return candidate


def update(session: Session, candidate: Candidate, form, user_id: int | None = None) -> Candidate:
    from app.services import candidate_contacts  # noqa: PLC0415

    apply_form(candidate, form)
    session.add(candidate)
    candidate_contacts.sync(session, candidate, user_id, commit=False)
    session.commit()
    return candidate


def set_status(session: Session, candidate: Candidate, status: str) -> Candidate:
    if status not in STATUSES:
        raise ValueError("Statut inconnu.")
    candidate.status = status
    candidate.updated_at = _now()
    session.add(candidate)
    session.commit()
    return candidate


def delete(session: Session, candidate: Candidate) -> None:
    from app.services import candidate_contacts  # noqa: PLC0415

    candidate_contacts.release(session, candidate)
    session.delete(candidate)
    session.commit()


def lease_defaults(session: Session, property_: Property) -> dict:
    """Terms proposed when a candidate is retained: the latest listing, else the latest lease."""
    from app.models import Listing, Tenant  # noqa: PLC0415

    listing = session.exec(select(Listing).where(
        Listing.property_id == property_.id, Listing.rent_cents.is_not(None)).order_by(Listing.id.desc())).first()
    previous = session.exec(select(Tenant).where(Tenant.property_id == property_.id)
                            .order_by(Tenant.lease_start.desc())).first()
    values = {"rent_cents": 0, "charges_cents": 0, "deposit_cents": 0, "lease_start": None,
              "rent_due_day": previous.rent_due_day if previous else None}
    if listing is not None:
        values.update(rent_cents=listing.rent_cents or 0, charges_cents=listing.charges_cents or 0,
                      deposit_cents=listing.deposit_cents or 0, lease_start=listing.available_from)
    elif previous is not None:
        values.update(rent_cents=previous.rent_cents, charges_cents=previous.charges_cents,
                      deposit_cents=previous.deposit_cents)
    return values


def retain(session: Session, property_: Property, candidate: Candidate, form, user_id: int | None):
    """The candidate becomes the tenant: a lease with the terms typed, their guarantors and Visale
    as guarantees, a contact for them and for each guarantor, and the tasks of the entry. Returns the new lease (Tenant)."""
    from datetime import date  # noqa: PLC0415

    from app.models import ContactKind, ContactRole, LeaseGuarantee  # noqa: PLC0415
    from app.services import lease_doc, lease_entry  # noqa: PLC0415
    from app.services.contacts import create_contact, link_property  # noqa: PLC0415
    from app.services.tenancy import save_tenant  # noqa: PLC0415

    if candidate.tenant_id is not None:
        raise ValueError("Ce candidat a déjà un bail.")
    try:
        start = date.fromisoformat(str(form.get("lease_start", "")).strip())
    except ValueError as exc:
        raise ValueError("Indiquez la date de début du bail.") from exc
    rent = parse_amount(str(form.get("rent", "")), "loyer")
    if not rent:
        raise ValueError("Indiquez le loyer hors charges.")
    charges = parse_amount(str(form.get("charges", "") or "0"), "charges") or 0
    deposit = parse_amount(str(form.get("deposit", "") or "0"), "dépôt de garantie") or 0
    due_text = str(form.get("rent_due_day", "")).strip()
    if due_text and (not due_text.isdigit() or not 1 <= int(due_text) <= 28):
        raise ValueError("Le jour d’échéance doit être compris entre 1 et 28.")
    from app.services import candidate_contacts  # noqa: PLC0415

    contact = candidate_contacts.keep(session, candidate, user_id) or create_contact(
        session, ContactKind.PERSON, candidate.name, user_id, email=candidate.email, phone=candidate.phone)
    tenant = save_tenant(session, property_.id, {
        "name": candidate.name, "email": candidate.email, "phone": candidate.phone, "contact_id": contact.id,
        "rent_cents": rent, "charges_cents": charges, "deposit_cents": deposit, "lease_start": start,
        "rent_due_day": int(due_text) if due_text else None,
    })
    link_property(session, contact.id, property_.id, ContactRole.TENANT, start_date=start)
    if candidate.guarantee == "visale":
        session.add(LeaseGuarantee(tenant_id=tenant.id, kind="visale", name="Action Logement"))
    for person in guarantors_of(session, candidate.id):
        known = candidate_contacts.guarantor(session, person, candidate, user_id, start)
        session.add(LeaseGuarantee(tenant_id=tenant.id, kind="person", name=person.name, email=person.email,
                                   phone=person.phone, contact_id=known.id if known else None))
    occupation = candidate_docs.occupation_label(candidate)
    lease_doc.remember(tenant, {"occupation": occupation} if occupation else {})
    candidate.status, candidate.tenant_id, candidate.updated_at = "accepted", tenant.id, _now()
    session.add_all([tenant, candidate])
    session.commit()
    lease_entry.create_entry_tasks(session, property_, tenant, user_id)
    return tenant
