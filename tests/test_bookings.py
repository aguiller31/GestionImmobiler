from datetime import date

import pytest

from app.models import Booking
from app.services import bookings, finances
from app.services.properties import create_property, parse_property_form
from app.services.users import create_user
from sqlmodel import select


@pytest.fixture
def home(session):
    owner = create_user(session, "Claire Martin")
    values = parse_property_form({"kind": "apartment", "name": "Studio", "address": "12 rue du Capitole, Toulouse"}, owner, session)
    return owner, create_property(session, owner.id, values)


def _stay(**extra):
    form = {"guest": "Ana", "platform": "Airbnb", "check_in": "2026-12-28", "check_out": "2027-01-03",
            "amount": "600", "fees": "90"}
    form.update(extra)
    return bookings.parse_form(form)


def test_parse_validates():
    with pytest.raises(ValueError):
        _stay(guest="")
    with pytest.raises(ValueError):
        _stay(check_out="2026-12-20")
    with pytest.raises(ValueError):
        _stay(amount="")
    assert _stay()["amount_cents"] == 60000


def test_overlap_summary_and_finances(session, home):
    _, property_ = home
    bookings.add(session, property_.id, _stay())
    with pytest.raises(ValueError, match="chevauchent"):
        bookings.add(session, property_.id, _stay(guest="Bob", check_in="2027-01-02", check_out="2027-01-05"))
    bookings.add(session, property_.id, _stay(guest="Bob", check_in="2027-01-03", check_out="2027-01-05", fees=""))
    rows = bookings.list_year(session, property_.id, 2027)
    summary = bookings.year_summary(rows, 2027)
    assert summary["nights"] == 4 and summary["stays"] == 1 and summary["net_cents"] == 60000
    assert bookings.year_summary(bookings.list_year(session, property_.id, 2026), 2026)["net_cents"] == 51000
    yearly = finances.yearly_summary(session, [property_], 2026)
    assert yearly["totals"]["stays"] == 51000 and yearly["totals"]["income"] == 51000
    weeks = bookings.month_grid(rows, 2027, 1)
    booked = [cell for week in weeks for cell in week if cell and cell["booking"]]
    assert len(booked) == 4


def test_pages(client_for, session, home):
    owner, property_ = home
    client = client_for(owner)
    base = f"/properties/{property_.id}/bookings"
    assert "Locations courtes" in client.get(base).text
    response = client.post(base, data={"guest": "Ana", "platform": "Direct", "check_in": "2026-07-01",
                                       "check_out": "2026-07-08", "amount": "700"}, follow_redirects=False)
    assert response.status_code == 303
    page = client.get(f"{base}?year=2026&month=7").text
    assert "Ana" in page and "700,00" in page
    assert client.post(base, data={"guest": "Bob"}).status_code == 400
    row = session.exec(select(Booking)).one()
    client.post(f"{base}/{row.id}/delete")
    assert len(session.exec(select(Booking)).all()) == 0
