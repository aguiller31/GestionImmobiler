from datetime import date

import pytest

from app.models import Diagnostic
from app.services import agenda
from app.services import diagnostics as diag
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user
from sqlmodel import select


def _home(session, kind="apartment"):
    owner = create_user(session, "Claire")
    values = parse_property_form({"kind": kind, "name": "Studio", "address": "1 rue X"}, owner, session)
    return owner, create_property(session, owner.id, values)


def test_default_validity_rules():
    assert diag.default_validity("dpe", date(2016, 5, 1)) == date(2022, 12, 31)
    assert diag.default_validity("dpe", date(2019, 3, 1)) == date(2024, 12, 31)
    assert diag.default_validity("dpe", date(2022, 3, 1)) == date(2032, 3, 1)
    assert diag.default_validity("electricity", date(2024, 2, 29)) == date(2030, 2, 28)
    assert diag.default_validity("erp", date(2026, 8, 31)) == date(2027, 2, 28)
    assert diag.default_validity("asbestos", date(2010, 1, 1)) is None


def test_parse_form_checks_values():
    with pytest.raises(ValueError):
        diag.parse_form({"kind": "dpe"})
    with pytest.raises(ValueError):
        diag.parse_form({"kind": "dpe", "done_on": "2024-01-01", "dpe_class": "H"})
    values = diag.parse_form({"kind": "gas", "done_on": "2024-01-01", "dpe_class": "G"})
    assert values["dpe_class"] is None and values["valid_until"] == date(2030, 1, 1)


def test_agenda_lists_expiries_and_rental_ban(session):
    _, home = _home(session)
    session.add_all([
        Diagnostic(property_id=home.id, kind="erp", done_on=date(2026, 1, 10), valid_until=date(2026, 7, 10)),
        Diagnostic(property_id=home.id, kind="erp", done_on=date(2026, 7, 1), valid_until=date(2027, 1, 1)),
        Diagnostic(property_id=home.id, kind="dpe", done_on=date(2022, 1, 1), valid_until=date(2032, 1, 1), dpe_class="G"),
    ])
    session.commit()
    items = [i for i in agenda.upcoming(session, [home], date(2026, 12, 5)) if i["kind"] == "diagnostic"]
    titles = [(i["title"], i["overdue"]) for i in items]
    assert titles == [("Logement classé G : location interdite", True),
                      ("Diagnostic à refaire : État des risques (ERP)", False)]


def test_page_add_and_delete(client_for, session):
    owner, home = _home(session)
    client = client_for(owner)
    page = client.get(f"/properties/{home.id}/diagnostics")
    assert "Manquant" in page.text
    # DPE-only fields and per-kind hints are scoped to the selected kind.
    assert 'class="diag-only" data-kind="dpe">Classe énergie' in page.text
    assert page.text.count('class="muted wide diag-only"') == len(diag.KIND_HINTS) == len(diag.KINDS)
    assert f"/properties/{home.id}/diagnostics" in client.get(f"/properties/{home.id}").text
    bad = client.post(f"/properties/{home.id}/diagnostics", data={"kind": "dpe", "done_on": "2099-01-01"})
    assert bad.status_code == 400
    response = client.post(f"/properties/{home.id}/diagnostics",
                           data={"kind": "dpe", "done_on": "2023-04-02", "dpe_class": "F"}, follow_redirects=False)
    assert response.status_code == 303
    row = session.exec(select(Diagnostic)).one()
    assert row.valid_until == date(2033, 4, 2)
    page = client.get(f"/properties/{home.id}/diagnostics")
    assert "Classe F" in page.text and "ne pourra plus être loué" in page.text
    client.post(f"/properties/{home.id}/diagnostics/{row.id}/delete")
    assert len(session.exec(select(Diagnostic)).all()) == 0


def test_parking_has_no_rental_ban(session):
    _, parking = _home(session, kind="parking")
    rows = [Diagnostic(property_id=parking.id, kind="dpe", done_on=date(2022, 1, 1), dpe_class="G")]
    assert diag.rental_ban(parking, diag.latest_by_kind(rows)) is None
