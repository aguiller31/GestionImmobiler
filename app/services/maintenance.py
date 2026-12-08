"""Recurring maintenance of a property (contrats d'entretien): yearly boiler service (required
for gas boilers), chimney sweeping, air conditioning, gutters, fire safety…

A month before each due date the app adds the task « Entretien chaudière (Dupont) » to the
property's to-do list and moves the contract to its next date; the following task is only
created once that one is done.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlmodel import Session, select

from app.models import MaintenanceContract, Task
from app.services.charges import parse_amount

LEAD_DAYS = 30
SUGGESTIONS = ["Entretien chaudière", "Ramonage", "Entretien climatisation / pompe à chaleur",
               "Nettoyage des gouttières", "Contrôle VMC", "Entretien adoucisseur", "Vidange fosse septique"]
FREQUENCIES = {1: "tous les mois", 3: "tous les trimestres", 6: "tous les 6 mois", 12: "tous les ans",
               24: "tous les 2 ans", 36: "tous les 3 ans", 48: "tous les 4 ans"}


def _add_months(day: date, months: int) -> date:
    import calendar

    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def parse_form(form) -> dict:
    label = str(form.get("label", "")).strip()[:150]
    if not label:
        raise ValueError("Indiquez l’entretien à faire.")
    try:
        every = int(str(form.get("every_months", "12")))
    except ValueError as exc:
        raise ValueError("Fréquence invalide.") from exc
    if every not in FREQUENCIES:
        raise ValueError("Fréquence invalide.")
    raw = str(form.get("next_due", "")).strip()
    try:
        next_due = date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError("Indiquez la date du prochain passage.") from exc
    cost = str(form.get("cost", "")).strip()
    return {
        "label": label,
        "company": str(form.get("company", "")).strip()[:150] or None,
        "phone": str(form.get("phone", "")).strip()[:50] or None,
        "every_months": every,
        "next_due": next_due,
        "cost_cents": parse_amount(cost, "coût") if cost else None,
        "notes": str(form.get("notes", "")).strip()[:1000] or None,
    }


def add(session: Session, property_id: int, values: dict) -> MaintenanceContract:
    contract = MaintenanceContract(property_id=property_id, **values)
    session.add(contract)
    session.commit()
    session.refresh(contract)
    return contract


def get(session: Session, property_id: int, contract_id: int) -> MaintenanceContract:
    contract = session.get(MaintenanceContract, contract_id)
    if contract is None or contract.property_id != property_id:
        raise LookupError("Contrat introuvable")
    return contract


def delete(session: Session, contract: MaintenanceContract) -> None:
    session.delete(contract)
    session.commit()


def list_for(session: Session, property_id: int) -> list[MaintenanceContract]:
    return list(session.exec(select(MaintenanceContract).where(MaintenanceContract.property_id == property_id)
                             .order_by(MaintenanceContract.next_due)).all())


def task_title(contract: MaintenanceContract) -> str:
    return (contract.label + (f" ({contract.company})" if contract.company else ""))[:200]


def create_due_tasks(session: Session, today: date | None = None, property_id: int | None = None) -> int:
    """Create the task of every contract due within a month whose previous task is done."""
    today = today or date.today()
    query = select(MaintenanceContract).where(MaintenanceContract.next_due <= today + timedelta(days=LEAD_DAYS))
    if property_id is not None:
        query = query.where(MaintenanceContract.property_id == property_id)
    contracts = list(session.exec(query).all())
    open_ids = {
        task_id for task_id in session.exec(select(Task.id).where(
            Task.id.in_([c.last_task_id for c in contracts if c.last_task_id]), Task.done_at.is_(None)))
    } if contracts else set()
    created = 0
    for contract in contracts:
        if contract.last_task_id in open_ids:
            continue
        task = Task(property_id=contract.property_id, title=task_title(contract), due_date=contract.next_due)
        session.add(task)
        session.flush()
        contract.last_task_id = task.id
        contract.next_due = _add_months(contract.next_due, contract.every_months)
        session.add(contract)
        created += 1
    if created:
        session.commit()
    return created
