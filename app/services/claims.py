"""Insurance claims (sinistres) of a property: what happened, when it was declared, the
insurer's reference, the expert's visit, the compensation.

Deadlines to declare: 5 working days in general, 2 for a theft, 10 days after the publication
of the « catastrophe naturelle » order. In a block of flats, water damage between neighbours
goes through the IRSI convention (« constat amiable dégât des eaux »).
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlmodel import Session, select

from app.models import InsuranceClaim
from app.services.charges import parse_amount

KINDS = {
    "water": "Dégât des eaux",
    "fire": "Incendie",
    "theft": "Vol, cambriolage",
    "glass": "Bris de glace",
    "storm": "Tempête, grêle",
    "natural": "Catastrophe naturelle",
    "liability": "Responsabilité civile",
    "other": "Autre",
}
STATUSES = {
    "open": "À déclarer",
    "declared": "Déclaré",
    "expert": "Expertise",
    "accepted": "Accepté",
    "paid": "Indemnisé",
    "refused": "Refusé",
    "closed": "Clos",
}
DONE = {"paid", "refused", "closed"}


def declaration_deadline(claim: InsuranceClaim) -> date | None:
    """Last day to declare (working days counted Monday to Friday), None for a CatNat."""
    if claim.kind == "natural":
        return None
    days = 2 if claim.kind == "theft" else 5
    day = claim.occurred_on
    while days:
        day += timedelta(days=1)
        if day.weekday() < 5:
            days -= 1
    return day


def _day(form, key: str) -> date | None:
    raw = str(form.get(key, "")).strip()
    try:
        return date.fromisoformat(raw) if raw else None
    except ValueError as exc:
        raise ValueError("Date invalide.") from exc


def _cents(form, key: str, label: str) -> int | None:
    raw = str(form.get(key, "")).strip()
    return parse_amount(raw, label) if raw else None


def parse_form(form) -> dict:
    kind = str(form.get("kind", ""))
    if kind not in KINDS:
        raise ValueError("Choisissez le type de sinistre.")
    title = str(form.get("title", "")).strip()[:200]
    if not title:
        raise ValueError("Décrivez le sinistre en quelques mots.")
    occurred = _day(form, "occurred_on")
    if occurred is None:
        raise ValueError("Indiquez la date du sinistre.")
    declared = _day(form, "declared_on")
    return {
        "kind": kind, "title": title, "occurred_on": occurred, "declared_on": declared,
        "insurer": str(form.get("insurer", "")).strip()[:150] or None,
        "reference": str(form.get("reference", "")).strip()[:100] or None,
        "status": "declared" if declared else "open",
        "claimed_cents": _cents(form, "claimed", "montant estimé"),
        "notes": str(form.get("notes", "")).strip()[:2000] or None,
    }


def update(session: Session, claim: InsuranceClaim, form) -> InsuranceClaim:
    status = str(form.get("status", claim.status))
    if status not in STATUSES:
        raise ValueError("Statut invalide.")
    claim.status = status
    claim.declared_on = _day(form, "declared_on") or claim.declared_on
    if claim.status == "open" and claim.declared_on:
        claim.status = "declared"
    claim.reference = str(form.get("reference", claim.reference or "")).strip()[:100] or None
    claim.paid_cents = _cents(form, "paid", "indemnité")
    session.add(claim)
    session.commit()
    return claim


def add(session: Session, property_id: int, values: dict) -> InsuranceClaim:
    claim = InsuranceClaim(property_id=property_id, **values)
    session.add(claim)
    session.commit()
    session.refresh(claim)
    return claim


def get(session: Session, property_id: int, claim_id: int) -> InsuranceClaim:
    claim = session.get(InsuranceClaim, claim_id)
    if claim is None or claim.property_id != property_id:
        raise LookupError("Sinistre introuvable")
    return claim


def delete(session: Session, claim: InsuranceClaim) -> None:
    session.delete(claim)
    session.commit()


def list_for(session: Session, property_id: int) -> list[InsuranceClaim]:
    return list(session.exec(select(InsuranceClaim).where(InsuranceClaim.property_id == property_id)
                             .order_by(InsuranceClaim.occurred_on.desc(), InsuranceClaim.id.desc())).all())
