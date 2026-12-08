from datetime import date, datetime

import pytest

from app.models import MaintenanceContract, Task
from app.services import maintenance
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user
from sqlmodel import select


def _home(session):
    owner = create_user(session, "Claire")
    return owner, create_property(session, owner.id, parse_property_form(
        {"kind": "apartment", "name": "T2", "address": "1 rue X"}, owner, session))


def test_parse_form():
    with pytest.raises(ValueError):
        maintenance.parse_form({"label": "Ramonage", "next_due": "2026-10-01", "every_months": "5"})
    values = maintenance.parse_form({"label": "Ramonage", "next_due": "2026-10-01", "cost": "80"})
    assert values["every_months"] == 12 and values["cost_cents"] == 8000


def test_tasks_are_created_one_cycle_at_a_time(session):
    _, home = _home(session)
    contract = MaintenanceContract(property_id=home.id, label="Entretien chaudière", company="Dupont",
                                   every_months=12, next_due=date(2026, 12, 20))
    session.add(contract)
    session.commit()
    assert maintenance.create_due_tasks(session, today=date(2026, 11, 1)) == 0
    assert maintenance.create_due_tasks(session, today=date(2026, 12, 1)) == 1
    task = session.exec(select(Task)).one()
    assert task.title == "Entretien chaudière (Dupont)" and task.due_date == date(2026, 12, 20)
    session.refresh(contract)
    assert contract.next_due == date(2027, 12, 20)
    # Nothing more while the task is open, even long after.
    assert maintenance.create_due_tasks(session, today=date(2028, 1, 1)) == 0
    task.done_at = datetime(2026, 12, 21)
    session.add(task)
    session.commit()
    assert maintenance.create_due_tasks(session, today=date(2027, 6, 1)) == 0
    assert maintenance.create_due_tasks(session, today=date(2027, 11, 25)) == 1


def test_page(client_for, session):
    owner, home = _home(session)
    client = client_for(owner)
    assert f"/properties/{home.id}/maintenance" in client.get(f"/properties/{home.id}").text
    assert client.post(f"/properties/{home.id}/maintenance", data={"label": ""}).status_code == 400
    soon = date.today().isoformat()
    response = client.post(f"/properties/{home.id}/maintenance",
                           data={"label": "Ramonage", "next_due": soon, "every_months": "12"}, follow_redirects=False)
    assert response.status_code == 303
    assert session.exec(select(Task)).one().title == "Ramonage"  # due soon: created at once
    page = client.get(f"/properties/{home.id}/maintenance")
    assert "Ramonage" in page.text and "Tous les ans" in page.text
