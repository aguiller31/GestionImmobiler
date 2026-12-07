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
    for row in rows:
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
    known = {item.key for section in sections for item in section.items}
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


def add_guarantor(session: Session, candidate: Candidate, form) -> CandidateGuarantor:
    name = _text(form, "name", 150)
    if not name:
        raise ValueError("Indiquez le nom du garant.")
    email = _text(form, "email", 254)
    if email and "@" not in email:
        raise ValueError("L’adresse e-mail du garant est invalide.")
    raw_income = str(form.get("income", "")).strip()
    person = CandidateGuarantor(
        candidate_id=candidate.id, name=name, relation=_text(form, "relation", 60), email=email,
        phone=_text(form, "phone", 50),
        income_cents=parse_amount(raw_income, "revenus du garant") if raw_income else None,
    )
    if not candidate.guarantee:
        candidate.guarantee = "person"  # a guarantor offered: its documents are followed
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


def add(session: Session, property_id: int, form) -> Candidate:
    candidate = apply_form(Candidate(property_id=property_id, name="", status="new"), form)
    session.add(candidate)
    session.commit()
    session.refresh(candidate)
    return candidate


def get(session: Session, property_id: int, candidate_id: int) -> Candidate:
    candidate = session.get(Candidate, candidate_id)
    if candidate is None or candidate.property_id != property_id:
        raise LookupError("Candidat introuvable.")
    return candidate


def update(session: Session, candidate: Candidate, form) -> Candidate:
    apply_form(candidate, form)
    session.add(candidate)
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
    session.delete(candidate)
    session.commit()
