"""Rent receipts, rent revisions (IRL), expenses and yearly summary, tasks and agenda."""

from datetime import date, timedelta
from urllib.parse import unquote

import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import select

from app.db import get_session
from app.models import (
    ActivityLog,
    Document,
    DocumentCategory,
    Event,
    EventKind,
    Expense,
    ExpenseCategory,
    RentPayment,
    RentRevision,
    Task,
    Tenant,
)
from app.routes import landlord, web
from app.services import agenda, finances, rent, revisions
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user


def _property(session, user, name, **extra):
    values = parse_property_form(
        {"kind": "apartment", "name": name, "address": f"{name}, 31000 Toulouse", **extra}, user, session
    )
    return create_property(session, user.id, values)


def _tenant(session, property_id, **values):
    defaults = dict(name="Martin", rent_cents=50000, charges_cents=5000, deposit_cents=50000,
                    lease_start=date(2025, 3, 15), rent_due_day=5, rent_tracking_since=date(2026, 1, 1))
    defaults.update(values)
    tenant = Tenant(property_id=property_id, **defaults)
    session.add(tenant)
    session.commit()
    session.refresh(tenant)
    return tenant


@pytest.fixture
def client(session):
    test_app = FastAPI()
    test_app.include_router(web.router)
    test_app.include_router(landlord.router)
    test_app.mount("/static", StaticFiles(directory=str(web.APP_DIR / "static")), name="static")

    def override_session():
        yield session

    test_app.dependency_overrides[get_session] = override_session
    with TestClient(test_app) as test_client:
        yield test_client


def _count_queries(engine, action):
    statements = []
    listener = lambda *args: statements.append(args[2])
    event.listen(engine, "before_cursor_execute", listener)
    try:
        result = action()
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    return result, len(statements)


# --------------------------------------------------------------- receipts


def test_paid_month_keeps_the_amounts_of_the_time(session):
    user = create_user(session, "Alice")
    home = _property(session, user, "Appart")
    tenant = _tenant(session, home.id)
    today = date(2026, 3, 10)
    row = rent.set_payment(session, tenant, "2026-02", True, user.id, today=today)
    assert (row.rent_cents, row.charges_cents) == (50000, 5000)
    tenant.rent_cents = 51000  # later revision: the paid month does not change
    assert rent.paid_amounts(row, tenant) == (50000, 5000)
    row = rent.set_payment(session, tenant, "2026-02", False, user.id, today=today)
    assert row.rent_cents is None
    legacy = RentPayment(tenant_id=tenant.id, month="2026-01", is_paid=True)
    assert rent.paid_amounts(legacy, tenant) == (51000, 5000)


def test_receipt_only_for_paid_months_of_own_properties(session, client):
    alice, bob = create_user(session, "Alice"), create_user(session, "Bob")
    home = _property(session, alice, "Appart", lot="12")
    tenant = _tenant(session, home.id, lease_start=date(2025, 1, 1))
    rent.set_payment(session, tenant, "2026-02", True, alice.id, today=date(2026, 3, 1))
    url = f"/properties/{home.id}/tenants/{tenant.id}/receipts"
    client.cookies.set("current_user_id", str(alice.id))

    page = client.get(f"{url}/2026-02")
    assert page.status_code == 200
    assert "Quittance de loyer" in page.text and "février 2026" in page.text
    assert "550,00 €" in page.text and "du 01/02/2026 au 28/02/2026" in page.text
    assert "Ajoutez-la dans Mes réglages" in page.text  # no landlord address yet

    response = client.post("/settings/account/address", data={"postal_address": "4 av. des Pins\n31000 Toulouse"},
                           follow_redirects=False)
    assert response.status_code == 303
    page = client.get(f"{url}/2026-02")
    assert "4 av. des Pins" in page.text and "Ajoutez-la dans Mes réglages" not in page.text

    assert client.get(f"{url}/2026-01").status_code == 404  # not paid
    assert client.get(f"{url}/2026-13").status_code == 400
    property_page = client.get(f"/properties/{home.id}")
    assert f"{url}/2026-02" in property_page.text and "Quittances et reçus (1)" in property_page.text

    client.cookies.set("current_user_id", str(bob.id))
    assert client.get(f"{url}/2026-02").status_code == 404


def test_partial_payments_add_up_until_the_month_is_paid(session):
    user = create_user(session, "Alice")
    home = _property(session, user, "Appart")
    tenant = _tenant(session, home.id)
    today = date(2026, 3, 20)
    row = rent.set_received(session, tenant, "2026-02", 20000, user.id, add=True, today=today)
    assert (row.received_cents, row.is_paid, row.rent_cents, row.charges_cents) == (20000, False, 50000, 5000)
    status = rent.rent_status_for_tenants(session, [tenant], today=today)[tenant.id]
    feb = next(entry for entry in status["months"] if entry["month"] == "2026-02")
    assert feb["partial"] and not feb["is_paid"] and feb["remaining_cents"] == 35000 and feb["overdue"]
    alerts = rent.overdue_rents(session, [home.id], today=today)
    feb_alert = next(alert for alert in alerts if alert["month"] == "2026-02")
    assert feb_alert["partial"] and feb_alert["amount_cents"] == 35000 and feb_alert["due_cents"] == 55000
    assert rent.paid_amounts(row, tenant) == (18182, 1818)  # split in proportion of rent/charges

    with pytest.raises(ValueError, match="dépasse"):
        rent.set_received(session, tenant, "2026-02", 40000, user.id, add=True, today=today)
    row = rent.set_received(session, tenant, "2026-02", 35000, user.id, add=True, today=today)
    assert row.is_paid and row.received_cents == 55000
    row = rent.set_received(session, tenant, "2026-02", 0, user.id, today=today)
    assert not row.is_paid and not row.received_cents and row.rent_cents is None
    with pytest.raises(ValueError):
        rent.set_received(session, tenant, "2024-01", 100, user.id, today=today)  # before the lease
    row = rent.set_payment(session, tenant, "2026-01", True, user.id, today=today)
    assert row.received_cents == 55000


def test_partial_payment_routes_and_receipt(session, client):
    alice, bob = create_user(session, "Alice"), create_user(session, "Bob")
    home = _property(session, alice, "Appart")
    tenant = _tenant(session, home.id)
    base = f"/properties/{home.id}/tenants/{tenant.id}"
    client.cookies.set("current_user_id", str(alice.id))

    response = client.post(f"{base}/rent-received", data={"month": "2026-01", "amount": "200,50"},
                           follow_redirects=False)
    assert response.status_code == 303
    row = session.exec(select(RentPayment).where(RentPayment.month == "2026-01")).one()
    assert row.received_cents == 20050 and not row.is_paid
    response = client.post(f"{base}/rent/2026-01/amount", data={"amount": "100"}, headers={"HX-Request": "true"})
    assert response.status_code == 200 and "reste 249,50" in response.text.replace("\u202f", " ")
    assert client.post(f"{base}/rent/2026-01/amount", data={"amount": "0"}).status_code == 400
    assert client.post(f"{base}/rent/2026-01/amount", data={"amount": "abc"}).status_code == 400
    assert client.post(f"{base}/rent/2026-01/amount", data={"amount": "999"}).status_code == 400

    receipt = client.get(f"{base}/receipts/2026-01")
    assert receipt.status_code == 200
    assert "Reçu de paiement partiel" in receipt.text and "ne vaut pas quittance" in receipt.text
    assert "Quittance de loyer</h1>" not in receipt.text

    # Clicking the month marks it fully paid: the receipt becomes a quittance.
    client.post(f"{base}/rent/2026-01", data={"is_paid": "1"}, follow_redirects=False)
    session.refresh(row)
    assert row.is_paid and row.received_cents == 55000
    assert "Quittance de loyer" in client.get(f"{base}/receipts/2026-01").text

    client.cookies.set("current_user_id", str(bob.id))
    assert client.post(f"{base}/rent-received", data={"month": "2026-02", "amount": "10"}).status_code == 404


def test_rent_strip_shows_the_last_twelve_months_on_one_line_with_detail_on_click(session, client):
    alice = create_user(session, "Alice")
    home = _property(session, alice, "Appart")
    tenant = _tenant(session, home.id, lease_start=date(2024, 1, 1), rent_tracking_since=date(2024, 1, 1))
    today = date.today()
    last = date(today.year, today.month, 1)
    previous = (last - timedelta(days=1)).replace(day=1)
    rent.set_payment(session, tenant, previous.strftime("%Y-%m"), True, alice.id)
    rent.set_received(session, tenant, last.strftime("%Y-%m"), 10000, alice.id)
    client.cookies.set("current_user_id", str(alice.id))
    page = client.get(f"/properties/{home.id}").text
    strip = page.split('<ol class="rent-strip"')[1].split("</ol>")[0]
    assert strip.count('class="rent-cell ') == 12  # one line: the last twelve months
    cells = strip.split('class="rent-cell ')[1:]
    assert cells[-1].startswith("partial") and cells[-2].startswith("paid")  # oldest on the left
    month = last.strftime("%Y-%m")
    assert f'popovertarget="rent-{tenant.id}-{month}"' in strip
    detail = strip.split(f'<div popover id="rent-{tenant.id}-{month}"')[1].split("</li>")[0]
    assert "Le reste est reçu" in detail and f"/rent/{month}/amount" in detail and "Reçu</a>" in detail
    assert "Mois plus anciens" in page  # 2024 and before, folded


def test_finances_count_partial_payments(session):
    user = create_user(session, "Alice")
    home = _property(session, user, "Appart")
    tenant = _tenant(session, home.id)
    rent.set_received(session, tenant, "2026-02", 11000, user.id, today=date(2026, 3, 1))
    rent.set_payment(session, tenant, "2026-01", True, user.id, today=date(2026, 3, 1))
    row = finances.yearly_summary(session, [home], 2026)["rows"][0]
    assert row["rent"] == 50000 + 10000 and row["charges"] == 5000 + 1000


# --------------------------------------------------------------- revisions


def test_revision_dates_and_amounts():
    tenant = Tenant(property_id=1, name="T", rent_cents=80000, charges_cents=0, deposit_cents=0,
                    lease_start=date(2021, 9, 1))
    today = date(2026, 12, 5)
    # Never revised: the latest anniversary only (no backdating beyond a year).
    assert revisions.next_revision_date(tenant, today) == date(2026, 9, 1)
    assert revisions.revision_due(tenant, today)
    tenant.last_rent_revision = date(2026, 9, 1)
    assert revisions.next_revision_date(tenant, today) == date(2027, 9, 1)
    assert not revisions.revision_due(tenant, today)
    tenant.lease_end = date(2026, 10, 1)
    assert revisions.next_revision_date(tenant, today) is None
    assert revisions.compute_new_rent(80000, 142.06, 145.47) == 81920
    assert revisions.compute_new_rent(10050, 100, 105) == 10553  # 10552.5 rounds half up
    assert revisions.compute_new_rent(80000, 145.47, 142.06) == 78125  # an index drop lowers the rent
    assert revisions.parse_index("145,47", "x") == 145.47
    for bad in ("", "abc", "0", "5000"):
        with pytest.raises(ValueError):
            revisions.parse_index(bad, "Indice")


def test_revision_day_set_in_the_lease():
    tenant = Tenant(property_id=1, name="T", rent_cents=80000, charges_cents=0, deposit_cents=0,
                    lease_start=date(2025, 9, 15), revision_date=date(2000, 1, 1))
    # First 1st of January after the lease start, then every year on that day.
    assert revisions.next_revision_date(tenant, date(2025, 10, 1)) == date(2026, 1, 1)
    assert revisions.next_revision_date(tenant, date(2026, 12, 5)) == date(2026, 1, 1)
    tenant.last_rent_revision = date(2026, 1, 1)
    assert revisions.next_revision_date(tenant, date(2026, 12, 5)) == date(2027, 1, 1)
    tenant.revision_date = None
    assert revisions.next_revision_date(tenant, date(2026, 12, 5)) == date(2026, 9, 15)
    # A revision day equal to the lease start is not used on the first day.
    tenant = Tenant(property_id=1, name="T", rent_cents=1, charges_cents=0, deposit_cents=0,
                    lease_start=date(2025, 3, 1), revision_date=date(2025, 3, 1))
    assert revisions.next_revision_date(tenant, date(2025, 3, 2)) == date(2026, 3, 1)


def test_revision_route_updates_rent_and_history(session, client):
    user = create_user(session, "Alice")
    home = _property(session, user, "Appart")
    tenant = _tenant(session, home.id, rent_cents=80000, lease_start=date(2024, 1, 10))
    client.cookies.set("current_user_id", str(user.id))
    page = client.get(f"/properties/{home.id}")
    assert "Révision du loyer possible" in page.text and "data-irl-form" in page.text

    response = client.post(
        f"/properties/{home.id}/tenants/{tenant.id}/revision",
        data={"irl_old": "142,06", "irl_new": "145,47", "effective_date": date.today().isoformat()},
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 200 and "819,20 €" in response.text
    session.refresh(tenant)
    assert tenant.rent_cents == 81920 and tenant.last_rent_revision == date.today()
    history = session.exec(select(RentRevision)).one()
    assert (history.old_rent_cents, history.new_rent_cents) == (80000, 81920)
    assert "Révision du loyer possible" not in client.get(f"/properties/{home.id}").text
    assert session.exec(select(ActivityLog).where(ActivityLog.action == "rent_revision")).one()

    bad = client.post(f"/properties/{home.id}/tenants/{tenant.id}/revision",
                      data={"irl_old": "abc", "irl_new": "145"}, headers={"HX-Request": "true"})
    assert bad.status_code == 400 and "nombre" in bad.json()["detail"]
    early = client.post(f"/properties/{home.id}/tenants/{tenant.id}/revision",
                        data={"irl_old": "140", "irl_new": "145", "effective_date": "2020-01-01"})
    assert early.status_code == 400



def test_skipping_a_revision_moves_the_suggestion_to_next_year(session):
    tenant = Tenant(property_id=1, name="T", rent_cents=80000, charges_cents=0, deposit_cents=0,
                    lease_start=date(2021, 9, 1))
    today = date(2026, 12, 5)
    with pytest.raises(ValueError):
        revisions.skip_revision(session, tenant, date(2025, 9, 1), today)  # not the one offered
    tenant.revision_skipped_on = date(2026, 9, 1)
    assert revisions.next_revision_date(tenant, today) == date(2027, 9, 1)
    assert not revisions.revision_due(tenant, today)
    # A year later, the next anniversary is offered again.
    assert revisions.next_revision_date(tenant, date(2027, 10, 1)) == date(2027, 9, 1)
    assert revisions.revision_due(tenant, date(2027, 10, 1))


def test_skip_revision_routes_and_agenda(session, client):
    user = create_user(session, "Alice")
    home = _property(session, user, "Appart")
    tenant = _tenant(session, home.id, rent_cents=80000, lease_start=date(2024, 1, 10))
    due = revisions.next_revision_date(tenant, date.today())
    client.cookies.set("current_user_id", str(user.id))
    agenda_page = client.get("/agenda")
    assert f"/tenants/{tenant.id}/revision/skip" in agenda_page.text

    response = client.post(f"/properties/{home.id}/tenants/{tenant.id}/revision/skip",
                           data={"anniversary": due.isoformat(), "next": "/agenda"}, follow_redirects=False)
    assert response.headers["location"] == "/agenda"
    session.refresh(tenant)
    assert tenant.revision_skipped_on == due
    assert f"revision-{tenant.id}-{due.isoformat()}" not in str(agenda.upcoming(session, [home], date.today(), 400))
    page = client.get(f"/properties/{home.id}").text
    assert "Révision du loyer possible" not in page and "ignorée" in page
    assert session.exec(select(ActivityLog).where(ActivityLog.action == "rent_revision_skip")).one()

    # Skipping a date that is not offered any more is refused.
    stale = client.post(f"/properties/{home.id}/tenants/{tenant.id}/revision/skip",
                        data={"anniversary": due.isoformat()}, headers={"HX-Request": "true"})
    assert stale.status_code == 400 and "plus proposée" in stale.json()["detail"]

    # Undo brings the suggestion back.
    response = client.post(f"/properties/{home.id}/tenants/{tenant.id}/revision/skip",
                           data={"undo": "1"}, headers={"HX-Request": "true"})
    assert response.status_code == 200 and "Révision du loyer possible" in response.text
    session.refresh(tenant)
    assert tenant.revision_skipped_on is None

    other = create_user(session, "Bob")
    client.cookies.set("current_user_id", str(other.id))
    assert client.post(f"/properties/{home.id}/tenants/{tenant.id}/revision/skip",
                       data={"anniversary": due.isoformat()}).status_code == 404


# ---------------------------------------------------------------- finances


def test_expense_form_validation(session):
    user = create_user(session, "Alice")
    home, other = _property(session, user, "Appart"), _property(session, user, "Autre")
    foreign = Document(property_id=other.id, display_name="f.pdf", original_name="f.pdf",
                       mime="application/pdf", size_bytes=1, sha256="a" * 64,
                       category=DocumentCategory.INVOICES_WORKS, uploaded_by=user.id)
    session.add(foreign)
    session.commit()
    base = {"label": "Chaudière", "amount": "1 234,50 €", "spent_on": "2026-04-02", "category": "works"}
    values = finances.parse_expense_form(base, session, home.id)
    assert values["amount_cents"] == 123450 and values["category"] == ExpenseCategory.WORKS
    assert values["recoverable"] is False and values["document_id"] is None
    for broken in ({"label": ""}, {"amount": "-3"}, {"amount": "0"}, {"spent_on": "2026-13-01"},
                   {"category": "nope"}, {"document_id": str(foreign.id)}, {"document_id": "x"}):
        with pytest.raises(ValueError):
            finances.parse_expense_form({**base, **broken}, session, home.id)


def test_yearly_summary_in_five_queries(session, database_engine):
    user = create_user(session, "Alice")
    home = _property(session, user, "Appart", purchase_price="200000")
    garage = _property(session, user, "Parking")
    tenant = _tenant(session, home.id, lease_start=date(2025, 1, 1), rent_tracking_since=date(2025, 1, 1))
    for month in ("2025-12", "2026-01", "2026-02"):
        rent.set_payment(session, tenant, month, True, user.id, today=date(2026, 3, 1))
    session.add_all([
        Expense(property_id=home.id, spent_on=date(2026, 5, 1), category=ExpenseCategory.PROPERTY_TAX,
                label="Taxe foncière", amount_cents=90000),
        Expense(property_id=home.id, spent_on=date(2026, 6, 1), category=ExpenseCategory.WORKS,
                label="=HYPERLINK(\"x\")", amount_cents=30000, recoverable=True),
        Expense(property_id=garage.id, spent_on=date(2025, 6, 1), category=ExpenseCategory.WORKS,
                label="Ancienne", amount_cents=5000),
    ])
    session.commit()
    properties = [home, garage]
    for item in properties:
        session.refresh(item)

    summary, queries = _count_queries(database_engine, lambda: finances.yearly_summary(session, properties, 2026))
    assert queries == 5  # payments, expenses, short stays; tenants and their months for the collection rate
    rows = {row["property"].name: row for row in summary["rows"]}
    assert rows["Appart"]["rent"] == 100000 and rows["Appart"]["charges"] == 10000
    assert rows["Appart"]["expenses"] == 120000 and rows["Appart"]["recoverable"] == 30000
    assert rows["Appart"]["result"] == -10000
    assert rows["Appart"]["gross_yield"] == 0.5  # 1000 € / 200 000 €
    assert rows["Parking"]["expenses"] == 0 and rows["Parking"]["gross_yield"] is None
    assert summary["totals"]["by_category"] == {ExpenseCategory.PROPERTY_TAX: 90000, ExpenseCategory.WORKS: 30000}
    csv_text = finances.summary_csv(summary)
    assert "Appart;1000,00;100,00;1200,00;-100,00;0,5" in csv_text
    assert "'=HYPERLINK" in csv_text  # formula neutralised
    # Month by month, for the chart: rents by the month they pay, expenses by their date.
    assert summary["months"][0]["income"] == 55000 and summary["months"][4]["expenses"] == 90000
    assert summary["months"][11] == {"income": 0, "expenses": 0}


def test_collection_rate_counts_only_months_already_due(session, client):
    user = create_user(session, "Alice")
    home = _property(session, user, "Appart")
    # 550 € a month due on the 5th; January paid, February half paid, March not paid.
    tenant = _tenant(session, home.id, lease_start=date(2025, 1, 1), rent_tracking_since=date(2026, 1, 1))
    rent.set_payment(session, tenant, "2026-01", True, user.id, today=date(2026, 3, 10))
    rent.set_received(session, tenant, "2026-02", 27500, user.id, today=date(2026, 3, 10))
    paid = finances.collection(session, [home.id], 2026, today=date(2026, 3, 10))
    assert paid == {"due": 165000, "received": 82500, "rate": 50.0}
    # On 3 March, March is not due yet: only January and February count.
    assert finances.collection(session, [home.id], 2026, today=date(2026, 3, 3))["due"] == 110000
    assert finances.collection(session, [home.id], 2024, today=date(2026, 3, 10))["rate"] is None
    assert finances.collection(session, [], 2026)["rate"] is None
    client.cookies.set("current_user_id", str(user.id))
    assert "Taux d’encaissement" in client.get("/finances?year=2026").text


def test_finances_compare_with_last_year_and_chart_the_months(session, client):
    user = create_user(session, "Alice")
    home = _property(session, user, "Appart")
    session.add_all([
        Expense(property_id=home.id, spent_on=date(2025, 3, 1), category=ExpenseCategory.WORKS,
                label="Peinture", amount_cents=100000),
        Expense(property_id=home.id, spent_on=date(2026, 3, 1), category=ExpenseCategory.WORKS,
                label="Robinet", amount_cents=80000),
        Expense(property_id=home.id, spent_on=date(2026, 7, 1), category=ExpenseCategory.WORKS,
                label="Volet", amount_cents=40000),
    ])
    session.commit()
    now = finances.yearly_summary(session, [home], 2026)
    change = finances.compare(now, finances.yearly_summary(session, [home], 2025))
    assert change["expenses"] == {"previous": 100000, "delta": 20000, "percent": 20}
    assert change["rent"]["percent"] is None and change["rent"]["delta"] == 0
    chart = finances.month_chart(now["months"])
    march = next(bar for bar in chart["bars"] if bar["month"] == 2 and bar["kind"] == "expenses")
    july = next(bar for bar in chart["bars"] if bar["month"] == 6 and bar["kind"] == "expenses")
    assert march["h"] == 2 * july["h"] and march["y"] + march["h"] == chart["baseline"]
    assert [line["label"] for line in chart["grid"]][-1] == "800\u00a0€"
    assert finances.month_chart([{"income": 0, "expenses": 0}] * 12) is None
    client.cookies.set("current_user_id", str(user.id))
    page = client.get("/finances?year=2026").text
    assert "Mois par mois" in page and "+20 % par rapport à 2025" in page and "Voir les montants" in page


def test_finance_pages_and_expense_routes(session, client):
    alice, bob = create_user(session, "Alice"), create_user(session, "Bob")
    home = _property(session, alice, "Appart")
    client.cookies.set("current_user_id", str(alice.id))
    page = client.get(f"/properties/{home.id}/finances?year=2026")
    assert page.status_code == 200 and "Ajouter une dépense" in page.text

    response = client.post(f"/properties/{home.id}/expenses", follow_redirects=False,
                           data={"label": "Assurance PNO", "amount": "180", "spent_on": "2026-02-01",
                                 "category": "insurance"})
    assert response.status_code == 303 and "year=2026" in response.headers["location"]
    expense = session.exec(select(Expense)).one()
    page = client.get(f"/properties/{home.id}/finances?year=2026")
    assert "Assurance PNO" in page.text and "180,00 €" in page.text
    overview = client.get("/finances?year=2026")
    assert overview.status_code == 200 and f"/properties/{home.id}/finances?year=2026" in overview.text
    export = client.get("/finances.csv?year=2026")
    assert export.headers["content-type"].startswith("text/csv")
    assert export.content.startswith("﻿".encode())

    bad = client.post(f"/properties/{home.id}/expenses", follow_redirects=False,
                      data={"label": "X", "amount": "abc", "spent_on": "2026-02-01", "category": "works"})
    assert bad.status_code == 303 and "error=" in bad.headers["location"]

    client.cookies.set("current_user_id", str(bob.id))
    assert client.get(f"/properties/{home.id}/finances").status_code == 404
    assert client.post(f"/properties/{home.id}/expenses/{expense.id}/delete").status_code == 404
    assert "Appart" not in client.get("/finances").text
    client.cookies.set("current_user_id", str(alice.id))
    assert client.post(f"/properties/{home.id}/expenses/{expense.id}/delete", follow_redirects=False).status_code == 303
    assert session.exec(select(Expense)).first() is None


# ------------------------------------------------------------ tasks/agenda


def test_task_routes(session, client):
    alice, bob = create_user(session, "Alice"), create_user(session, "Bob")
    home = _property(session, alice, "Appart")
    client.cookies.set("current_user_id", str(alice.id))
    base = f"/properties/{home.id}/tasks"
    hx = {"HX-Request": "true"}
    response = client.post(base, data={"title": "Faire ramoner", "due_date": "2020-01-01"}, headers=hx)
    assert response.status_code == 200 and "Faire ramoner" in response.text and "en retard" in response.text
    assert client.post(base, data={"title": ""}, headers=hx).status_code == 400
    task = session.exec(select(Task)).one()
    response = client.post(f"{base}/{task.id}/done", data={"done": "1"}, headers=hx)
    assert "Tâches terminées récemment (1)" in response.text
    session.refresh(task)
    assert task.done_at is not None
    client.post(f"{base}/{task.id}/done", data={"done": "0"}, headers=hx)
    session.refresh(task)
    assert task.done_at is None
    assert "Faire ramoner" in client.get(f"/properties/{home.id}").text

    client.cookies.set("current_user_id", str(bob.id))
    assert client.post(f"{base}/{task.id}/delete", headers=hx).status_code == 404
    client.cookies.set("current_user_id", str(alice.id))
    assert client.post(f"{base}/{task.id}/delete", headers=hx).status_code == 200
    assert session.exec(select(Task)).first() is None


def test_upcoming_gathers_every_deadline_in_seven_queries(session, database_engine):
    user = create_user(session, "Alice")
    home = _property(session, user, "Appart")
    today = date(2026, 12, 5)
    session.add_all([
        Event(property_id=home.id, kind=EventKind.ASSEMBLY, date=date(2026, 12, 20), title="AG copro"),
        Event(property_id=home.id, kind=EventKind.WORKS, date=date(2027, 6, 1), title="Trop loin"),
        Task(property_id=home.id, title="Relancer le syndic", due_date=date(2026, 12, 1)),
        Task(property_id=home.id, title="Sans date"),
    ])
    session.commit()
    _tenant(session, home.id, name="Sortant", lease_start=date(2023, 1, 1), lease_end=date(2026, 11, 20))
    _tenant(session, home.id, name="Partant", lease_start=date(2024, 6, 1), lease_end=date(2027, 1, 31),
            last_rent_revision=date(2026, 6, 1))
    _tenant(session, home.id, name="Actuel", lease_start=date(2025, 12, 20))
    session.refresh(home)

    items, queries = _count_queries(database_engine, lambda: agenda.upcoming(session, [home], today))
    assert queries == 7  # events, tasks, leases, guarantees, diagnostics, candidates, contracts
    found = [(item["kind"], item["title"], item["date"], item["overdue"]) for item in items]
    assert found == [
        ("task", "Relancer le syndic", date(2026, 12, 1), True),
        ("event", "AG copro", date(2026, 12, 20), False),
        ("insurance", "Attestation d’assurance habitation de Actuel", date(2026, 12, 20), False),
        ("revision", "Révision annuelle du loyer de Actuel", date(2026, 12, 20), False),
        ("deposit", "Restituer le dépôt de garantie de Sortant", date(2027, 1, 20), False),
        ("lease_end", "Fin du bail de Partant", date(2027, 1, 31), False),
    ]
    assert agenda.upcoming(session, [], today) == []


def test_ics_export_is_valid_icalendar(session, client):
    user = create_user(session, "Alice")
    home = _property(session, user, "Appart")
    session.add(Task(property_id=home.id, title="Vérifier; la chaudière, " + "très " * 20,
                     due_date=date.today() + timedelta(days=3)))
    session.commit()
    client.cookies.set("current_user_id", str(user.id))
    response = client.get("/agenda.ics")
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/calendar")
    body = response.text
    assert body.startswith("BEGIN:VCALENDAR\r\n") and body.endswith("END:VCALENDAR\r\n")
    assert "Vérifier\\; la chaudière\\," in body.replace("\r\n ", "")
    assert all(len(line.encode()) <= 75 for line in body.split("\r\n"))
    assert "DTSTART;VALUE=DATE:" in body
    page = client.get("/agenda")
    assert page.status_code == 200 and "Vérifier; la chaudière" in page.text
    dashboard = client.get("/")
    assert "Échéances" in dashboard.text and "Tout l’agenda" in dashboard.text


def test_late_deadlines_are_listed_apart_and_all_kept_on_the_dashboard():
    from app.routes.web import _dashboard_deadlines, templates

    today = date(2026, 12, 8)
    late = [{"date": date(2026, 11, day), "kind": "task", "title": f"Retard {day}", "detail": None, "property_id": 1,
             "property_name": "Studio", "url": "/", "overdue": True, "uid": f"l{day}"} for day in range(1, 9)]
    coming = [{**item, "date": date(2026, 12, 10 + index), "title": f"Bientôt {index}", "overdue": False}
              for index, item in enumerate(late)]
    kept = _dashboard_deadlines(late + coming)
    assert [item["title"] for item in kept] == [f"Retard {day}" for day in range(1, 9)] + [f"Bientôt {i}" for i in range(6)]
    html = templates.env.get_template("partials/agenda_list.html").render(items=kept, today=today)
    assert html.index("En retard") < html.index("Retard 1") < html.index("À venir") < html.index("Bientôt 0")
    assert ">8</span>" in html
    only_coming = templates.env.get_template("partials/agenda_list.html").render(items=coming, today=today)
    assert "En retard" not in only_coming and "À venir" not in only_coming


def test_late_task_is_done_or_postponed_from_the_agenda_list(session, client):
    alice, bob = create_user(session, "Alice"), create_user(session, "Bob")
    home = _property(session, alice, "Appart")
    today = date.today()
    late = agenda.add_task(session, home.id, alice.id, {"title": "Relancer le syndic", "due_date": today - timedelta(days=5)})
    other = agenda.add_task(session, home.id, alice.id, {"title": "Changer le joint", "due_date": today - timedelta(days=2)})
    items = agenda.upcoming(session, [home], today)
    html = web.templates.env.get_template("partials/agenda_list.html").render(items=items, today=today)
    assert f"/properties/{home.id}/tasks/{late.id}/done" in html and f"/properties/{home.id}/tasks/{late.id}/postpone" in html
    assert "Dans 1 semaine" in html

    client.cookies.set("current_user_id", str(bob.id))
    assert client.post(f"/properties/{home.id}/tasks/{late.id}/postpone", data={"days": "7"}).status_code in (403, 404)
    client.cookies.set("current_user_id", str(alice.id))
    response = client.post(f"/properties/{home.id}/tasks/{late.id}/postpone",
                           data={"days": "7", "next": "/agenda"}, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/agenda"
    session.refresh(late)
    assert late.due_date == today + timedelta(days=7)  # counted from today, not from the late date
    assert client.post(f"/properties/{home.id}/tasks/{late.id}/postpone", data={"days": "400"}).status_code == 400
    response = client.post(f"/properties/{home.id}/tasks/{other.id}/done",
                           data={"done": "1", "next": "https://evil.example/"}, follow_redirects=False)
    assert response.headers["location"] == "/agenda"  # an outside address is refused
    session.refresh(other)
    assert other.done_at is not None


# ---------------------------------------------------- charge regularisation


def _recoverable(session, property_id, spent_on, amount, category=ExpenseCategory.CONDO_FEES, recoverable=True):
    session.add(Expense(property_id=property_id, spent_on=spent_on, category=category, label="Charges",
                        amount_cents=amount, recoverable=recoverable))
    session.commit()


def test_charge_statement_prorates_by_days_and_compares_provisions(session, database_engine):
    from app.services import charges

    user = create_user(session, "Alice")
    home = _property(session, user, "Appart")
    tenant = _tenant(session, home.id, lease_start=date(2025, 3, 15), rent_tracking_since=date(2025, 3, 1))
    _recoverable(session, home.id, date(2025, 4, 1), 73000)
    _recoverable(session, home.id, date(2025, 9, 1), 36500, category=ExpenseCategory.OTHER)
    _recoverable(session, home.id, date(2025, 9, 1), 99999, recoverable=False)  # landlord's
    _recoverable(session, home.id, date(2024, 9, 1), 99999)  # other year
    # March, the first month (from the 15th: 17 days of 31), paid before a provision change: its
    # snapshot (5 000 × 17/31 = 2 742) is kept.
    rent.set_payment(session, tenant, "2025-03", True, user.id, today=date(2025, 4, 1))
    tenant.charges_cents = 6000
    session.add(tenant)
    session.commit()
    session.refresh(home)

    data, queries = _count_queries(database_engine, lambda: charges.property_statements(session, home, 2025))
    assert queries == 4
    statement = data["statements"][0]
    assert statement["days"] == 292 and statement["months"] == 10
    assert statement["share_cents"] == 58400 + 29200
    assert statement["provisions_cents"] == 2742 + 9 * 6000
    assert statement["balance_cents"] == 87600 - 56742
    assert statement["suggested_provision_cents"] == 9125  # 876 € * 365/292 / 12

    # A flat-mate for the whole year: the expenses are shared by days of occupation.
    other = _tenant(session, home.id, name="Durand", lease_start=date(2025, 1, 1), lease_end=date(2025, 12, 31))
    statements = {item["tenant"].name: item for item in charges.property_statements(session, home, 2025)["statements"]}
    assert statements["Durand"]["share_cents"] == 40556 + 20278  # 365 days of 657
    assert statements["Martin"]["share_cents"] == 32444 + 16222  # 292 days of 657
    assert charges.statement_for(session, home, other.id, 2026) is None  # lease ended


def test_charge_settlement_routes(session, client):
    from app.models import ChargeSettlement

    alice, bob = create_user(session, "Alice"), create_user(session, "Bob")
    home = _property(session, alice, "Appart")
    tenant = _tenant(session, home.id, lease_start=date(2025, 1, 1), charges_cents=5000)
    _recoverable(session, home.id, date(2025, 6, 1), 72000)
    url = f"/properties/{home.id}/tenants/{tenant.id}/charges/2025"
    client.cookies.set("current_user_id", str(alice.id))

    finances_page = client.get(f"/properties/{home.id}/finances?year=2025")
    assert "Régularisation des charges 2025" in finances_page.text and url in finances_page.text
    page = client.get(url)
    assert page.status_code == 200
    assert "Reste dû par le locataire" in page.text and "Enregistrer la régularisation" in page.text

    assert client.post(url, data={"share": "abc"}, follow_redirects=False).headers["location"].startswith(url + "?error=")
    response = client.post(url, data={"share": "720,00", "provisions": "600,00"}, follow_redirects=False)
    assert response.status_code == 303
    row = session.exec(select(ChargeSettlement)).one()
    assert (row.charges_share_cents, row.provisions_cents, row.balance_cents) == (72000, 60000, 12000)
    # Values shown by the page (narrow no-break space as thousands separator) parse back.
    client.post(url, data={"share": "1 200,00", "provisions": "600,00"})
    session.refresh(row)
    assert row.balance_cents == 60000

    client.post(f"{url}/provision", data={"provision": "100,00"})
    session.refresh(tenant)
    assert tenant.charges_cents == 10000
    assert client.post(f"{url}/provision", data={"provision": "-1"}, follow_redirects=False).status_code == 303
    session.refresh(tenant)
    assert tenant.charges_cents == 10000

    client.post(f"{url}/settle", data={"settled": "1"})
    session.refresh(row)
    assert row.settled_at is not None
    response = client.post(url, data={"share": "1,00", "provisions": "0"}, follow_redirects=False)
    assert "error=" in response.headers["location"]  # settled: locked
    assert "réglée" in client.get(f"/properties/{home.id}/finances?year=2025").text
    client.post(f"{url}/settle", data={"settled": "0"})
    client.post(f"{url}/delete")
    assert session.exec(select(ChargeSettlement)).first() is None

    assert client.get(f"/properties/{home.id}/tenants/{tenant.id}/charges/2024").status_code == 404
    assert client.post(f"/properties/{home.id}/tenants/{tenant.id}/charges/2025/settle").status_code == 404
    log = session.exec(select(ActivityLog).where(ActivityLog.action == "charge_settlement")).all()
    assert log

    client.cookies.set("current_user_id", str(bob.id))
    assert client.get(url).status_code == 404
    assert client.post(url, data={"share": "1"}).status_code == 404


def test_revision_letter_pdf_and_draft_with_the_letter(session, client):
    from app.models import MailAccount
    from app.services import mailer, revision_letter

    user = create_user(session, "Alice")
    user.postal_address = "13 port Saint-Étienne\n31000 Toulouse"
    home = _property(session, user, "Parking 76", kind="parking", address="17 avenue Jean Rieux, 31500 Toulouse")
    tenant = _tenant(session, home.id, rent_cents=5374, charges_cents=500, lease_start=date(2024, 2, 8),
                     email="locataire@example.org")
    client.cookies.set("current_user_id", str(user.id))
    client.post(f"/properties/{home.id}/tenants/{tenant.id}/revision",
                data={"irl_old": "145,77", "irl_new": "148,06", "irl_quarter": "3", "irl_year": "2026",
                      "effective_date": date.today().isoformat()})
    revision = session.exec(select(RentRevision)).one()
    assert (revision.new_rent_cents, revision.irl_quarter, revision.irl_year, revision.charges_cents) == (5458, 3, 2026, 500)
    data = revision_letter.letter_data(home, tenant, revision, user, date(2026, 12, 10))
    assert data["old_label"] == "IRL du 3e trimestre 2025" and data["new_label"] == "IRL du 3e trimestre 2026"
    assert data["what"] == "de l’emplacement de stationnement" and data["total_cents"] == 5958
    assert revision_letter.city_of(user) == "Toulouse"
    assert revision_letter.long_date(date(2027, 1, 1)) == "1er janvier 2027"
    page = client.get(f"/properties/{home.id}").text
    assert "prévenez le locataire par courrier" in page and f"/revisions/{revision.id}/letter.pdf" in page
    pdf = client.get(f"/properties/{home.id}/tenants/{tenant.id}/revisions/{revision.id}/letter.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert client.get(f"/properties/{home.id}/tenants/{tenant.id}/revisions/999/letter.pdf").status_code == 404
    subject, body = revision_letter.mail_text(home, tenant, revision, user)
    assert "54,58 € hors charges, soit 59,58 € charges comprises" in body and "Parking 76" in subject

    # No mail account: said in place.
    answer = client.post(f"/properties/{home.id}/tenants/{tenant.id}/revisions/{revision.id}/draft")
    assert "Ajoutez d’abord votre compte e-mail" in answer.text

    class Drafts:
        appended = []

        def login(self, user, password):
            return "OK", [b""]

        def list(self):
            return "OK", [b'(\\HasNoChildren \\Drafts) "/" "[Gmail]/Brouillons"']

        def append(self, folder, flags, when, raw):
            Drafts.appended.append((folder, flags, raw))
            return "OK", [b""]

        def logout(self):
            return "BYE", [b""]

    session.add(MailAccount(user_id=user.id, label="Perso", username="alice@gmail.com", app_password="pw"))
    session.commit()
    url = revision_letter.save_draft(session, user, home, tenant, revision, imap_factory=lambda host, timeout: Drafts())
    assert url == "https://mail.google.com/mail/?authuser=alice%40gmail.com#drafts"
    folder, flags, raw = Drafts.appended[0]
    assert folder == '"[Gmail]/Brouillons"' and "\\Draft" in flags
    assert b"locataire@example.org" in raw and b"revision-loyer-" in raw and b"application/pdf" in raw
    assert mailer.drafts_url(MailAccount(user_id=1, label="x", username="a@ovh.fr", imap_host="ssl0.ovh.net")) is None


def test_events_and_tasks_carry_time_place_people_and_notes(session, client):
    """An event has a start and end time, a place and people; a task a time, a place, people and
    notes, and can be edited. They show in the lists and the agenda and go to the .ics export and
    the Nextcloud calendar as timed entries (all-day without a time)."""
    from app.services import calendar_sync

    user = create_user(session, "Alice")
    home = _property(session, user, "Appart")
    client.cookies.set("current_user_id", str(user.id))
    day = date.today() + timedelta(days=3)
    response = client.post("/agenda/events", data={
        "property_id": str(home.id), "date": day.isoformat(), "kind": "assembly", "title": "AG copro",
        "start_time": "14:30", "end_time": "16:00", "location": "Salle Rameau, 2e étage",
        "people": "Syndic Durand, M. Petit", "description": "Ordre du jour : toiture"}, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/agenda?added=event"
    event_ = session.exec(select(Event)).one()
    assert (event_.start_time, event_.end_time, event_.location, event_.people) == (
        "14:30", "16:00", "Salle Rameau, 2e étage", "Syndic Durand, M. Petit")
    for bad, message in (({"end_time": "13:00"}, "doit suivre"), ({"start_time": "", "end_time": "13:00"}, "début"),
                         ({"start_time": "25:99"}, "invalide")):
        data = {"property_id": str(home.id), "date": day.isoformat(), "kind": "other", "title": "X",
                "start_time": "14:30", **bad}
        assert message in unquote(client.post("/agenda/events", data=data, follow_redirects=False).headers["location"])

    hx = {"HX-Request": "true"}
    base = f"/properties/{home.id}/tasks"
    listing = client.post(base, data={"title": "Visite du plombier", "due_date": day.isoformat(),
                                      "due_time": "09:00", "location": "Cave n° 12", "people": "Plomberie Martin",
                                      "notes": "Code portail 1234"}, headers=hx).text
    assert "09:00 · Cave n° 12 · avec Plomberie Martin" in listing and "Code portail 1234" in listing
    assert client.post(base, data={"title": "Sans jour", "due_time": "10:00"}, headers=hx).status_code == 400
    task = session.exec(select(Task)).one()
    listing = client.post(f"{base}/{task.id}/edit", data={
        "title": "Visite du plombier", "due_date": day.isoformat(), "due_time": "10:15",
        "location": "", "people": "Plomberie Martin, Léa", "notes": ""}, headers=hx).text
    session.refresh(task)
    assert (task.due_time, task.location, task.people, task.notes) == ("10:15", None, "Plomberie Martin, Léa", None)
    assert "10:15 · avec Plomberie Martin, Léa" in listing
    assert client.post(f"{base}/{task.id}/edit", data={"title": ""}, headers=hx).status_code == 400

    page = client.get("/agenda").text
    assert '<span class="agenda-time">14:30</span>' in page and "jusqu’à 16:00 · Salle Rameau, 2e étage" in page
    assert '<span class="agenda-time">10:15</span>' in page
    assert "14:30–16:00 · Salle Rameau, 2e étage · avec Syndic Durand, M. Petit" in client.get(f"/properties/{home.id}").text

    body = client.get("/agenda.ics").text.replace("\r\n ", "")
    stamp = day.strftime("%Y%m%d")
    assert f"DTSTART:{stamp}T143000" in body and f"DTEND:{stamp}T160000" in body
    assert f"DTSTART:{stamp}T101500" in body and f"DTEND:{stamp}T111500" in body  # one hour by default
    assert "LOCATION:Salle Rameau\\, 2e étage" in body and "Avec : Syndic Durand\\, M. Petit" in body

    ics = calendar_sync.event_ics("e@x", day, event_.title, home, event_.description, "", event_.start_time,
                                  event_.end_time, event_.location, event_.people)
    assert f"DTSTART:{stamp}T143000" in ics and "LOCATION:Salle Rameau" in ics and "TRANSP:OPAQUE" in ics
    task.location, task.notes = "Cave", "Code 1234"
    todo = calendar_sync.task_ics("t@x", task, home, "")
    assert f"DUE:{stamp}T101500" in todo and "LOCATION:Cave" in todo and "Code 1234\\nAvec : Plomberie" in todo
    plain = calendar_sync.event_ics("p@x", day, "Rappel", home, None, "")
    assert f"DTSTART;VALUE=DATE:{stamp}" in plain and "TRANSP:TRANSPARENT" in plain


def test_first_months_regularisation_deferred_to_next_year(session, client):
    from app.models import ChargeSettlement
    from app.services import charges

    alice = create_user(session, "Alice")
    home = _property(session, alice, "Appart")
    # Arrived on 1 December 2025: December is regularised with 2026.
    tenant = _tenant(session, home.id, lease_start=date(2025, 12, 1), charges_cents=5000,
                     rent_tracking_since=date(2025, 12, 1))
    _recoverable(session, home.id, date(2025, 6, 1), 36500)
    _recoverable(session, home.id, date(2026, 6, 1), 73000)
    client.cookies.set("current_user_id", str(alice.id))
    url = f"/properties/{home.id}/tenants/{tenant.id}/charges/2025"

    first = charges.statement_for(session, home, tenant.id, 2025)["statement"]
    assert first["can_defer"] and not first["deferred"] and first["share_cents"] == 3100  # 31 days
    assert "Reporter sur 2026" in client.get(f"/properties/{home.id}/finances?year=2025").text
    assert client.post(f"{url}/defer", follow_redirects=False).status_code == 303
    row = session.exec(select(ChargeSettlement)).one()
    assert row.deferred and charges.get_settlement(session, tenant.id, 2025) is None
    assert charges.statement_for(session, home, tenant.id, 2025)["statement"]["deferred"]
    assert "reportée sur 2026" in client.get(f"/properties/{home.id}/finances?year=2025").text
    page = client.get(url).text
    assert "Annuler le report" in page and "Enregistrer la régularisation" not in page

    both = charges.statement_for(session, home, tenant.id, 2026)["statement"]
    assert both["carried"]["share_cents"] == 3100 and both["period_start"] == date(2025, 12, 1)
    assert both["share_cents"] == 73000 + 3100
    assert both["provisions_cents"] == 13 * 5000 and both["months"] == 13
    assert both["suggested_provision_cents"] == 6083  # from 2026 alone
    page = client.get(f"/properties/{home.id}/tenants/{tenant.id}/charges/2026")
    assert "Report de 2025" in page.text

    # The 2026 regularisation is recorded and settled: the deferral can no longer be undone.
    client.post(f"/properties/{home.id}/tenants/{tenant.id}/charges/2026", data={"share": "761,00", "provisions": "650,00"})
    client.post(f"/properties/{home.id}/tenants/{tenant.id}/charges/2026/settle", data={"settled": "1"})
    response = client.post(f"{url}/defer", data={"undo": "1"}, follow_redirects=False)
    assert "error=" in response.headers["location"]
    client.post(f"/properties/{home.id}/tenants/{tenant.id}/charges/2026/settle", data={"settled": "0"})
    client.post(f"{url}/defer", data={"undo": "1"})
    assert charges.statement_for(session, home, tenant.id, 2026)["statement"]["carried"] is None
    assert len(session.exec(select(ChargeSettlement)).all()) == 1  # only 2026's

    # Only the first year of a lease can wait.
    assert not charges.can_defer(tenant, 2026)
    response = client.post(f"/properties/{home.id}/tenants/{tenant.id}/charges/2026/defer", follow_redirects=False)
    assert "error=" in response.headers["location"]
    ended = _tenant(session, home.id, name="Durand", lease_start=date(2025, 11, 1), lease_end=date(2025, 12, 31))
    assert not charges.can_defer(ended, 2025)
