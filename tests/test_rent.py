"""Monthly rent checklist and overdue warnings."""

from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import select

from app.db import get_session
from app.models import ActivityLog, RentPayment, Tenant
from app.routes import web
from app.services import rent
from app.services.properties import create_property, parse_property_form
from app.services.tenancy import parse_tenant_form
from app.services.users import create_user


def _property(session, user, name):
    values = parse_property_form(
        {"kind": "apartment", "name": name, "address": f"{name}, Toulouse"}, user, session
    )
    return create_property(session, user.id, values)


def _tenant(session, property_id, **values):
    defaults = dict(
        name="Martin", rent_cents=50000, charges_cents=5000, deposit_cents=0,
        lease_start=date(2025, 1, 1), rent_due_day=5, rent_tracking_since=date(2026, 1, 1),
    )
    defaults.update(values)
    tenant = Tenant(property_id=property_id, **defaults)
    session.add(tenant)
    session.commit()
    session.refresh(tenant)
    return tenant


def _months_ago(today: date, count: int) -> date:
    index = today.year * 12 + today.month - 1 - count
    return date(index // 12, index % 12 + 1, 1)


# ------------------------------------------------------------------ pure logic


@pytest.mark.parametrize(
    "month, day, expected",
    [
        (date(2026, 2, 1), 31, date(2026, 2, 28)),
        (date(2024, 2, 1), 31, date(2024, 2, 29)),
        (date(2024, 2, 1), 30, date(2024, 2, 29)),
        (date(2026, 4, 1), 31, date(2026, 4, 30)),
        (date(2026, 12, 1), 31, date(2026, 12, 31)),
        (date(2026, 12, 1), 5, date(2026, 12, 5)),
    ],
)
def test_due_date_clamps_to_short_months(month, day, expected):
    assert rent.due_date(month, day) == expected


def test_overdue_only_after_due_day_and_when_unpaid():
    december = date(2026, 12, 1)
    assert not rent.is_overdue(december, 5, False, date(2026, 12, 5))  # due today: not late yet
    assert rent.is_overdue(december, 5, False, date(2026, 12, 6))
    assert not rent.is_overdue(december, 5, True, date(2026, 12, 6))
    february = date(2026, 2, 1)
    assert not rent.is_overdue(february, 31, False, date(2026, 2, 28))
    assert rent.is_overdue(february, 31, False, date(2026, 3, 1))


def test_tracked_months_respect_tracking_start_and_lease_end():
    tenant = Tenant(property_id=1, name="T", rent_cents=1, charges_cents=0, deposit_cents=0,
                    lease_start=date(2025, 6, 15), rent_due_day=5, rent_tracking_since=date(2026, 10, 1))
    assert rent.tracked_months(tenant, date(2026, 12, 2)) == [
        date(2026, 10, 1), date(2026, 11, 1), date(2026, 12, 1)
    ]
    tenant.lease_end = date(2026, 11, 10)
    assert rent.tracked_months(tenant, date(2026, 12, 2))[-1] == date(2026, 11, 1)
    tenant.rent_tracking_since = None  # whole lease
    assert rent.tracked_months(tenant, date(2026, 12, 2))[0] == date(2025, 6, 1)
    tenant.rent_due_day = None
    assert rent.tracked_months(tenant, date(2026, 12, 2)) == []


def test_tenant_form_validates_due_day_and_defaults_tracking_start():
    base = {"name": "Martin", "rent": "500", "charges": "0", "deposit": "0", "lease_start": "2020-01-01"}
    assert parse_tenant_form(base)["rent_due_day"] is None
    assert parse_tenant_form(base)["revision_date"] is None
    assert parse_tenant_form({**base, "revision_date": "2020-01-01"})["revision_date"] == date(2020, 1, 1)
    with pytest.raises(ValueError):
        parse_tenant_form({**base, "revision_date": "2020-13-01"})
    values = parse_tenant_form({**base, "rent_due_day": "31"})
    today = date.today()
    assert values["rent_due_day"] == 31
    assert values["rent_tracking_since"] == date(today.year, today.month, 1)
    values = parse_tenant_form({**base, "rent_due_day": "5", "rent_tracking_since": "2024-03"})
    assert values["rent_tracking_since"] == date(2024, 3, 1)
    for bad in ("0", "32", "abc", "-1", "5.5"):
        with pytest.raises(ValueError):
            parse_tenant_form({**base, "rent_due_day": bad})
    with pytest.raises(ValueError):
        parse_tenant_form({**base, "rent_due_day": "5", "rent_tracking_since": "2024-13"})


# ------------------------------------------------------------------- services


def test_overdue_rents_lists_unpaid_past_months_in_two_queries(session, database_engine):
    user = create_user(session, "Alice")
    home, garage = _property(session, user, "Appart"), _property(session, user, "Parking")
    late = _tenant(session, home.id, name="Martin", rent_due_day=31)
    on_time = _tenant(session, garage.id, name="Durand", rent_due_day=10)
    _tenant(session, garage.id, name="Non suivi", rent_due_day=None)
    today = date(2026, 3, 1)
    for month in ("2026-01", "2026-02"):
        rent.set_payment(session, on_time, month, True, user.id, today=today)
    rent.set_payment(session, late, "2026-01", True, user.id, today=today)
    rent.set_payment(session, late, "2026-01", False, user.id, today=today)  # unchecked again
    property_ids = [home.id, garage.id]
    late_id = late.id

    statements = []
    listener = lambda *args: statements.append(args[2])
    event.listen(database_engine, "before_cursor_execute", listener)
    try:
        alerts = rent.overdue_rents(session, property_ids, today=today)
    finally:
        event.remove(database_engine, "before_cursor_execute", listener)
    assert len(statements) == 2
    # February's due date (31 -> 28) is past on 1 March; March is not due yet.
    assert [(a["tenant_name"], a["month"], a["due_date"]) for a in alerts] == [
        ("Martin", "2026-01", date(2026, 1, 31)),
        ("Martin", "2026-02", date(2026, 2, 28)),
    ]
    assert alerts[0]["property_name"] == "Appart" and alerts[0]["amount_cents"] == 55000
    row = session.exec(select(RentPayment).where(RentPayment.tenant_id == late_id)).one()
    assert row.is_paid is False and row.paid_at is None


def test_set_payment_rejects_months_outside_the_lease(session):
    user = create_user(session, "Alice")
    home = _property(session, user, "Appart")
    tenant = _tenant(session, home.id, lease_start=date(2026, 3, 10), lease_end=date(2026, 8, 31))
    today = date(2026, 5, 20)
    assert rent.set_payment(session, tenant, "2026-03", True, user.id, today=today).paid_at is not None
    assert rent.set_payment(session, tenant, "2026-06", True, user.id, today=today).is_paid  # in advance
    for bad in ("2026-02", "2026-07", "2026-13", "2026-5", "../etc"):
        with pytest.raises(ValueError):
            rent.set_payment(session, tenant, bad, True, user.id, today=today)


# ------------------------------------------------------------------------ web


def _client(session):
    test_app = FastAPI()
    test_app.include_router(web.router)
    test_app.mount("/static", StaticFiles(directory=str(web.APP_DIR / "static")), name="static")

    def override_session():
        yield session

    test_app.dependency_overrides[get_session] = override_session
    return TestClient(test_app)


def test_dashboard_and_property_warnings_and_mark_as_paid(session):
    user, other = create_user(session, "Alice"), create_user(session, "Bob")
    home = _property(session, user, "Appart")
    today = date.today()
    previous = _months_ago(today, 1)  # due on the 1st: always overdue today
    tenant = _tenant(session, home.id, name="Martin", rent_due_day=1,
                     lease_start=_months_ago(today, 3), rent_tracking_since=previous)
    month = rent.month_key(previous)
    rent.set_payment(session, tenant, rent.month_key(today), True, user.id)  # only last month is late
    with _client(session) as client:
        client.cookies.set("current_user_id", str(user.id))
        dashboard = client.get("/")
        assert "Loyers en retard" in dashboard.text and "Martin" in dashboard.text
        assert f"/tenants/{tenant.id}/rent/{month}" in dashboard.text
        page = client.get(f"/properties/{home.id}")
        assert "Loyer en retard" in page.text and 'class="tenant-row tenant-overdue"' in page.text

        # Bob is not a member: no warning, no access.
        client.cookies.set("current_user_id", str(other.id))
        assert 'class="rent-alert"' not in client.get("/").text
        assert client.post(f"/properties/{home.id}/tenants/{tenant.id}/rent/{month}",
                           data={"is_paid": "1"}).status_code == 404
        client.cookies.set("current_user_id", str(user.id))

        # Quick button from the dashboard: back to "/" (an external "next" is ignored).
        response = client.post(
            f"/properties/{home.id}/tenants/{tenant.id}/rent/{month}",
            data={"is_paid": "1", "next": "/"}, follow_redirects=False,
        )
        assert response.status_code == 303 and response.headers["location"] == "/"
        assert 'class="rent-alert"' not in client.get("/").text

        # HTMX toggle from the property page re-renders the list and the banner (OOB).
        response = client.post(
            f"/properties/{home.id}/tenants/{tenant.id}/rent/{month}",
            data={"is_paid": "0", "next": "//evil.example"}, headers={"HX-Request": "true"},
        )
        assert response.status_code == 200
        assert 'id="rent-alerts" hx-swap-oob="outerHTML"' in response.text
        assert "Loyer en retard" in response.text
        response = client.post(
            f"/properties/{home.id}/tenants/{tenant.id}/rent/{month}",
            data={"is_paid": "1", "next": "//evil.example"}, follow_redirects=False,
        )
        assert response.headers["location"] == f"/properties/{home.id}"
        assert client.post(f"/properties/{home.id}/tenants/{tenant.id}/rent/1999-01",
                           data={"is_paid": "1"}).status_code == 400

    labels = session.exec(select(ActivityLog.label).where(ActivityLog.action == "rent_payment")).all()
    assert len(labels) == 3 and all("Martin" in label for label in labels)


def test_tenant_form_saves_due_day(session):
    user = create_user(session, "Alice")
    home = _property(session, user, "Appart")
    with _client(session) as client:
        client.cookies.set("current_user_id", str(user.id))
        response = client.post(
            f"/properties/{home.id}/tenants",
            data={"name": "Martin", "rent": "500", "charges": "50", "deposit": "0",
                  "lease_start": "2026-01-01", "rent_due_day": "31", "rent_tracking_since": "2026-01"},
            headers={"HX-Request": "true"},
        )
        assert response.status_code == 200
        assert "le 31 du mois" in response.text and "Paiements du loyer" in response.text
        bad = client.post(
            f"/properties/{home.id}/tenants",
            data={"name": "X", "rent": "1", "charges": "0", "deposit": "0",
                  "lease_start": "2026-01-01", "rent_due_day": "40"},
            headers={"HX-Request": "true"},
        )
        assert "entre 1 et 31" in bad.text
    tenant = session.exec(select(Tenant)).one()
    assert tenant.rent_due_day == 31 and tenant.rent_tracking_since == date(2026, 1, 1)


# ------------------------------------------------------------- first month of a lease


def test_first_month_is_due_at_signing_prorated_with_the_deposit(session):
    from app.services import finances, rent_mail

    user = create_user(session, "Claire")
    home = _property(session, user, "Studio")
    # Lease from 15 December, rent due on the 5th: December is paid at signing.
    tenant = _tenant(session, home.id, lease_start=date(2026, 12, 15), rent_tracking_since=None,
                     deposit_cents=50000)

    def first(today):
        status = rent.rent_status_for_tenants(session, [tenant], today)[tenant.id]
        return status, next(entry for entry in status["months"] if entry["month"] == "2026-12")

    # Lease generated ahead: the first payment is listed, not late.
    status, entry = first(date(2026, 11, 20))
    assert entry["future"] and entry["pending"] and not entry["overdue"] and status["overdue"] == []
    assert entry["due_date"] == date(2026, 12, 15) and status["first"]["month"] == "2026-12"
    # 17 days of 31: 50 000 × 17/31 = 27 419 and 5 000 × 17/31 = 2 742, plus the deposit.
    assert (entry["rent_due_cents"], entry["deposit_cents"], entry["due_cents"]) == (30161, 50000, 80161)
    assert status["first_period"]["days"] == 17
    # After the 5th (the usual due day) but before signing: still not late.
    assert not first(date(2026, 12, 10))[1]["overdue"]
    # Signing day: to collect today; the day after: late.
    status, entry = first(date(2026, 12, 15))
    assert entry["due_today"] and not entry["overdue"] and status["due_today"]
    status, entry = first(date(2026, 12, 16))
    assert entry["overdue"] and status["overdue_cents"] == 80161

    # The notice asks for the same total on the signing day.
    data = rent_mail.notice_data(home, tenant, "2026-12", user)
    assert data["due_date"] == date(2026, 12, 15) and data["first_day"] == date(2026, 12, 15)
    assert data["rent_cents"] + data["charges_cents"] + data["deposit_cents"] == 80161

    # Checked as paid: the whole sum is received, only the rent counts in the finances.
    row = rent.set_payment(session, tenant, "2026-12", True, user.id, today=date(2026, 12, 16))
    assert row.is_paid and row.received_cents == 80161 and row.deposit_cents == 50000
    assert rent.paid_amounts(row, tenant) == (27419, 2742)
    summary = finances.yearly_summary(session, [home], 2026)
    assert (summary["rows"][0]["rent"], summary["rows"][0]["charges"]) == (27419, 2742)
    # A rent change afterwards does not change what was due that month.
    tenant.rent_cents = 60000
    session.add(tenant)
    session.commit()
    assert rent.total_due(row, tenant) == 80161
    # Partial transfer: the rent is covered first, the rest goes to the deposit.
    rent.set_payment(session, tenant, "2026-12", False, user.id, today=date(2026, 12, 16))
    tenant.rent_cents = 50000
    row = rent.set_received(session, tenant, "2026-12", 40000, user.id, today=date(2026, 12, 16))
    assert not row.is_paid and rent.paid_amounts(row, tenant) == (27419, 2742)
    with pytest.raises(ValueError, match="dépasse"):
        rent.set_received(session, tenant, "2026-12", 50000, user.id, add=True, today=date(2026, 12, 16))


def test_first_month_of_a_lease_starting_on_the_first_is_whole(session):
    user = create_user(session, "Claire")
    home = _property(session, user, "T2")
    tenant = _tenant(session, home.id, lease_start=date(2027, 2, 1), rent_tracking_since=None, deposit_cents=0)
    status = rent.rent_status_for_tenants(session, [tenant], date(2026, 12, 8))[tenant.id]
    assert [entry["month"] for entry in status["months"]] == ["2027-02"]
    assert status["months"][0]["due_cents"] == 55000 and status["first_period"]["full"]
    # Tracking started after the first month (an older lease): nothing special.
    older = _tenant(session, home.id, lease_start=date(2025, 1, 15), rent_tracking_since=date(2026, 1, 1),
                    deposit_cents=90000)
    status = rent.rent_status_for_tenants(session, [older], date(2026, 12, 8))[older.id]
    assert status["first"] is None and all(entry["deposit_cents"] == 0 for entry in status["months"])


def test_last_month_of_a_lease_is_prorated_to_its_end(session):
    from app.services import finances

    user = create_user(session, "Claire")
    home = _property(session, user, "T3")
    # Lease ending on 10 March 2026: 10 days of 31.
    tenant = _tenant(session, home.id, lease_end=date(2026, 3, 10))
    status = rent.rent_status_for_tenants(session, [tenant], date(2026, 4, 20))[tenant.id]
    march = next(entry for entry in status["months"] if entry["month"] == "2026-03")
    # 50 000 × 10/31 = 16 129 and 5 000 × 10/31 = 1 613.
    assert march["due_cents"] == 17742 and march["last"]["days"] == 10 and march["last"]["days_in_month"] == 31
    february = next(entry for entry in status["months"] if entry["month"] == "2026-02")
    assert february["due_cents"] == 55000 and february["last"] is None
    row = rent.set_payment(session, tenant, "2026-03", True, user.id, today=date(2026, 4, 20))
    assert row.received_cents == 17742 and rent.paid_amounts(row, tenant) == (16129, 1613)
    assert finances.yearly_summary(session, [home], 2026)["rows"][0]["rent"] == 16129
    # Ending on the last day of the month: the whole month.
    assert rent.last_period(_tenant(session, home.id, lease_end=date(2026, 4, 30))) is None
    # Starting and ending the same month: only those days (5 to 24 June, 20 days of 30).
    short = _tenant(session, home.id, lease_start=date(2026, 6, 5), lease_end=date(2026, 6, 24),
                    rent_tracking_since=None, deposit_cents=0)
    assert rent.due_amounts(None, short, "2026-06") == (33333, 3333)
