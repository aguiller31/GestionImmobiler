"""Short-term rentals of a property (« Locations courtes »)."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlmodel import Session

from app.db import get_session
from app.routes.web import _editable_property, _member_property, _render, _require_user
from app.services import bookings as bookings_svc
from app.services.activity import log_activity

router = APIRouter()


def _page(request, session, property_, year: int, month: int, error=None, form=None, status_code=200):
    rows = bookings_svc.list_year(session, property_.id, year)
    response = _render(
        request, "bookings.html", session, property=property_, year=year, month=month, bookings=rows,
        summary=bookings_svc.year_summary(rows, year), weeks=bookings_svc.month_grid(rows, year, month),
        month_name=bookings_svc.MONTHS[month - 1], platforms=bookings_svc.PLATFORMS,
        nights=bookings_svc.nights, net=bookings_svc.net_cents, error=error, form=form or {},
    )
    response.status_code = status_code
    return response


def _period(raw_year, raw_month) -> tuple[int, int]:
    today = date.today()
    year = int(raw_year) if str(raw_year or "").isdigit() and 1990 <= int(raw_year) <= 2100 else today.year
    month = int(raw_month) if str(raw_month or "").isdigit() and 1 <= int(raw_month) <= 12 else today.month
    return year, month


@router.get("/properties/{property_id}/bookings", response_class=HTMLResponse)
def bookings_page(property_id: int, request: Request, year: str | None = None, month: str | None = None,
                  session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    return _page(request, session, property_, *_period(year, month))


@router.post("/properties/{property_id}/bookings", response_class=HTMLResponse)
async def add_booking(property_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    property_ = _editable_property(session, property_id, user.id)
    form = await request.form()
    try:
        values = bookings_svc.parse_form(form)
        booking = bookings_svc.add(session, property_id, values)
    except ValueError as exc:
        return _page(request, session, property_, *_period(None, None), error=str(exc), form=dict(form), status_code=400)
    log_activity(session, property_id, user.id, "booking",
                 f"Séjour de {booking.guest} du {booking.check_in.strftime('%d/%m/%Y')} au {booking.check_out.strftime('%d/%m/%Y')}")
    return RedirectResponse(
        f"/properties/{property_id}/bookings?year={booking.check_in.year}&month={booking.check_in.month}", status_code=303)


@router.post("/properties/{property_id}/bookings/{booking_id}/delete")
def delete_booking(property_id: int, booking_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    _editable_property(session, property_id, user.id)
    try:
        booking = bookings_svc.get(session, property_id, booking_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    year, month = booking.check_in.year, booking.check_in.month
    bookings_svc.delete(session, booking)
    return RedirectResponse(f"/properties/{property_id}/bookings?year={year}&month={month}", status_code=303)
