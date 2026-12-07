"""Short-term rentals (location meublée de courte durée, Airbnb, Booking…): stays, a month
calendar, and the income of the year (gross, platform fees, net, nights, occupancy).

A main residence may be rented this way 120 nights a year at most (fewer where the town decided
so): the page warns when the count gets close.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta

from sqlmodel import Session, select

from app.models import Booking
from app.services.charges import parse_amount

PLATFORMS = ["Airbnb", "Booking.com", "Abritel", "Direct", "Autre"]
MAIN_RESIDENCE_NIGHTS = 120
MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
          "septembre", "octobre", "novembre", "décembre"]


def nights(booking: Booking) -> int:
    return (booking.check_out - booking.check_in).days


def net_cents(booking: Booking) -> int:
    return booking.amount_cents - (booking.fees_cents or 0)


def list_year(session: Session, property_id: int, year: int) -> list[Booking]:
    start, end = date(year, 1, 1), date(year + 1, 1, 1)
    return list(session.exec(
        select(Booking).where(Booking.property_id == property_id, Booking.check_in < end, Booking.check_out > start)
        .order_by(Booking.check_in)
    ).all())


def _nights_in(booking: Booking, start: date, end: date) -> int:
    return max(0, (min(booking.check_out, end) - max(booking.check_in, start)).days)


def year_summary(bookings: list[Booking], year: int) -> dict:
    """Income is counted on the check-in year; nights on the nights of the year."""
    start, end = date(year, 1, 1), date(year + 1, 1, 1)
    counted = [item for item in bookings if item.check_in.year == year]
    night_count = sum(_nights_in(item, start, end) for item in bookings)
    days = (end - start).days
    return {
        "stays": len(counted),
        "nights": night_count,
        "occupancy": round(night_count * 100 / days, 1),
        "gross_cents": sum(item.amount_cents for item in counted),
        "fees_cents": sum(item.fees_cents or 0 for item in counted),
        "tax_cents": sum(item.tourist_tax_cents or 0 for item in counted),
        "net_cents": sum(net_cents(item) for item in counted),
        "limit": MAIN_RESIDENCE_NIGHTS,
    }


def month_grid(bookings: list[Booking], year: int, month: int) -> list[list[dict | None]]:
    """Weeks (Monday first) of ``{day, booking}`` cells; None outside the month."""
    by_night: dict[date, Booking] = {}
    for item in bookings:
        day = item.check_in
        while day < item.check_out:
            by_night[day] = item
            day += timedelta(days=1)
    weeks = []
    for week in calendar.Calendar(firstweekday=0).monthdatescalendar(year, month):
        weeks.append([{"day": day, "booking": by_night.get(day)} if day.month == month else None for day in week])
    return weeks


def parse_form(form) -> dict:
    guest = str(form.get("guest", "")).strip()[:150]
    if not guest:
        raise ValueError("Indiquez le nom du voyageur.")
    try:
        check_in = date.fromisoformat(str(form.get("check_in", "")).strip())
        check_out = date.fromisoformat(str(form.get("check_out", "")).strip())
    except ValueError as exc:
        raise ValueError("Dates d’arrivée et de départ obligatoires.") from exc
    if check_out <= check_in:
        raise ValueError("Le départ doit être après l’arrivée.")
    if (check_out - check_in).days > 365:
        raise ValueError("Un séjour ne peut pas dépasser un an.")
    platform = str(form.get("platform", "Direct"))
    if platform not in PLATFORMS:
        platform = "Autre"

    def amount(key: str, label: str) -> int | None:
        raw = str(form.get(key, "")).strip()
        return parse_amount(raw, label) if raw else None

    total = amount("amount", "montant du séjour")
    if total is None:
        raise ValueError("Indiquez le montant payé par le voyageur.")
    guests = str(form.get("guests", "")).strip()
    return {
        "guest": guest, "platform": platform, "check_in": check_in, "check_out": check_out,
        "guests": int(guests) if guests.isdigit() and 0 < int(guests) < 100 else None,
        "amount_cents": total, "fees_cents": amount("fees", "commission"),
        "tourist_tax_cents": amount("tourist_tax", "taxe de séjour"),
        "notes": str(form.get("notes", "")).strip()[:1000] or None,
    }


def overlapping(session: Session, property_id: int, values: dict, exclude_id: int | None = None) -> Booking | None:
    query = select(Booking).where(
        Booking.property_id == property_id, Booking.check_in < values["check_out"], Booking.check_out > values["check_in"],
    )
    if exclude_id is not None:
        query = query.where(Booking.id != exclude_id)
    return session.exec(query).first()


def add(session: Session, property_id: int, values: dict) -> Booking:
    clash = overlapping(session, property_id, values)
    if clash is not None:
        raise ValueError(f"Ces dates chevauchent le séjour de {clash.guest} "
                         f"({clash.check_in.strftime('%d/%m')} → {clash.check_out.strftime('%d/%m')}).")
    booking = Booking(property_id=property_id, **values)
    session.add(booking)
    session.commit()
    session.refresh(booking)
    return booking


def get(session: Session, property_id: int, booking_id: int) -> Booking:
    booking = session.get(Booking, booking_id)
    if booking is None or booking.property_id != property_id:
        raise LookupError("Séjour introuvable.")
    return booking


def delete(session: Session, booking: Booking) -> None:
    session.delete(booking)
    session.commit()


def net_by_property(session: Session, property_ids: list[int], year: int) -> dict[int, tuple[int, int]]:
    """For the yearly finances: (net income, platform fees) of the stays that began this year."""
    if not property_ids:
        return {}
    rows = session.exec(select(Booking).where(
        Booking.property_id.in_(property_ids), Booking.check_in >= date(year, 1, 1), Booking.check_in < date(year + 1, 1, 1),
    )).all()
    totals: dict[int, tuple[int, int]] = {}
    for row in rows:
        net, fees = totals.get(row.property_id, (0, 0))
        totals[row.property_id] = (net + net_cents(row), fees + (row.fees_cents or 0))
    return totals
