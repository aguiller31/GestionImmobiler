"""Monthly rent checklist and overdue detection.

A tenant with ``rent_due_day`` set is expected to pay each month of the lease by
that day (clamped to the month's last day, e.g. 31 -> 28/29 in February).
Months are tracked from ``rent_tracking_since`` (default: lease start) until the
lease end or the current month. A month is overdue when its due date is past
(``today > due date``) and it is not checked as paid.

Reads are batched: one query for the tenants, one for their payment rows,
whatever the number of tenants or months.
"""

import calendar
import re
from datetime import date, datetime, timezone

from sqlmodel import Session, select

from app.models import Property, RentPayment, Tenant

MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
MONTH_NAMES = (
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
)
GRID_MONTHS = 12


def month_key(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def parse_month(value: str) -> date:
    """``"YYYY-MM"`` -> first day of that month; ValueError otherwise."""
    match = MONTH_RE.match((value or "").strip())
    if not match:
        raise ValueError("Mois invalide (format attendu AAAA-MM).")
    return date(int(match.group(1)), int(match.group(2)), 1)


def month_label(month: date) -> str:
    return f"{MONTH_NAMES[month.month - 1]} {month.year}"


SHORT_MONTH_NAMES = (
    "janv.", "févr.", "mars", "avr.", "mai", "juin",
    "juil.", "août", "sept.", "oct.", "nov.", "déc.",
)


def short_month_label(month: date) -> str:
    return f"{SHORT_MONTH_NAMES[month.month - 1]} {month.year}"


def due_date(month: date, due_day: int) -> date:
    """Due date of a month, clamping 29-31 to the last day of short months."""
    last_day = calendar.monthrange(month.year, month.month)[1]
    return date(month.year, month.month, min(max(1, due_day), last_day))


def _next_month(month: date) -> date:
    return date(month.year + (month.month == 12), month.month % 12 + 1, 1)


def tracked_months(tenant: Tenant, today: date) -> list[date]:
    """First days of the months to pay, oldest first (empty when not tracked)."""
    if not tenant.rent_due_day:
        return []
    start = tenant.rent_tracking_since or tenant.lease_start
    start = date(max(start, tenant.lease_start).year, max(start, tenant.lease_start).month, 1)
    end = date(today.year, today.month, 1)
    if tenant.lease_end is not None:
        end = min(end, date(tenant.lease_end.year, tenant.lease_end.month, 1))
    months = []
    current = start
    while current <= end:
        months.append(current)
        current = _next_month(current)
    return months


def is_overdue(month: date, due_day: int, is_paid: bool, today: date) -> bool:
    return not is_paid and today > due_date(month, due_day)


def _payments_by_tenant(session: Session, tenant_ids: list[int]) -> dict[int, dict[str, RentPayment]]:
    if not tenant_ids:
        return {}
    rows = session.exec(select(RentPayment).where(RentPayment.tenant_id.in_(tenant_ids))).all()
    result: dict[int, dict[str, RentPayment]] = {}
    for row in rows:
        result.setdefault(row.tenant_id, {})[row.month] = row
    return result


def _tenant_status(tenant: Tenant, payments: dict[str, RentPayment], today: date) -> dict:
    months = tracked_months(tenant, today)
    entries = []
    for month in months:
        key = month_key(month)
        row = payments.get(key)
        paid = bool(row and row.is_paid)
        due = due_date(month, tenant.rent_due_day)
        entries.append({
            "month": key,
            "label": month_label(month),
            "short_label": short_month_label(month),
            "due_date": due,
            "is_paid": paid,
            "paid_at": row.paid_at if paid and row else None,
            "payment_id": row.id if paid and row else None,
            "overdue": is_overdue(month, tenant.rent_due_day, paid, today),
            "pending": not paid and today <= due,
        })
    overdue = [entry for entry in entries if entry["overdue"]]
    return {
        "tracked": bool(tenant.rent_due_day),
        "due_day": tenant.rent_due_day,
        "months": list(reversed(entries)),  # newest first; templates show GRID_MONTHS
        "grid_size": GRID_MONTHS,
        "overdue": overdue,
    }


def rent_status_for_tenants(
    session: Session, tenants: list[Tenant], today: date | None = None
) -> dict[int, dict]:
    """{tenant id: status} for already loaded tenants (one query)."""
    today = today or date.today()
    tracked = [tenant for tenant in tenants if tenant.rent_due_day]
    payments = _payments_by_tenant(session, [tenant.id for tenant in tracked])
    return {
        tenant.id: _tenant_status(tenant, payments.get(tenant.id, {}), today)
        for tenant in tenants
    }


def overdue_rents(
    session: Session, property_ids: list[int], today: date | None = None
) -> list[dict]:
    """Every overdue month of every tracked tenant of these properties, oldest
    due date first. Two queries."""
    today = today or date.today()
    if not property_ids:
        return []
    rows = session.exec(
        select(Tenant, Property.name)
        .join(Property, Property.id == Tenant.property_id)
        .where(Tenant.property_id.in_(property_ids), Tenant.rent_due_day.is_not(None))
    ).all()
    payments = _payments_by_tenant(session, [tenant.id for tenant, _ in rows])
    alerts = []
    for tenant, property_name in rows:
        status = _tenant_status(tenant, payments.get(tenant.id, {}), today)
        for entry in status["overdue"]:
            alerts.append({
                "tenant_id": tenant.id,
                "tenant_name": tenant.name,
                "property_id": tenant.property_id,
                "property_name": property_name,
                "month": entry["month"],
                "month_label": entry["label"],
                "due_date": entry["due_date"],
                "days_late": (today - entry["due_date"]).days,
                "amount_cents": tenant.rent_cents + tenant.charges_cents,
            })
    alerts.sort(key=lambda alert: (alert["due_date"], alert["property_name"], alert["tenant_name"]))
    return alerts


def set_payment(
    session: Session,
    tenant: Tenant,
    month_value: str,
    paid: bool,
    user_id: int | None,
    today: date | None = None,
) -> RentPayment:
    """Check or uncheck one month. Only months of the lease, up to next month
    (advance payment), can be set."""
    today = today or date.today()
    month = parse_month(month_value)
    lease_start = date(tenant.lease_start.year, tenant.lease_start.month, 1)
    latest = _next_month(date(today.year, today.month, 1))
    if tenant.lease_end is not None:
        latest = min(latest, date(tenant.lease_end.year, tenant.lease_end.month, 1))
    if month < lease_start or month > latest:
        raise ValueError("Ce mois est hors de la période du bail.")
    key = month_key(month)
    row = session.exec(
        select(RentPayment).where(RentPayment.tenant_id == tenant.id, RentPayment.month == key)
    ).first()
    if row is None:
        row = RentPayment(tenant_id=tenant.id, month=key)
    row.is_paid = paid
    row.paid_at = datetime.now(timezone.utc).replace(tzinfo=None) if paid else None
    row.marked_by = user_id
    # Snapshot of the amounts at the time of payment (receipts, yearly totals).
    row.rent_cents = tenant.rent_cents if paid else None
    row.charges_cents = tenant.charges_cents if paid else None
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def parse_due_fields(form, lease_start: date | None) -> dict:
    """``rent_due_day`` (1-31 or empty) and ``rent_tracking_since`` ("YYYY-MM" or empty)."""
    raw_day = str(form.get("rent_due_day", "")).strip()
    if not raw_day:
        return {"rent_due_day": None, "rent_tracking_since": None}
    if not raw_day.isdigit() or not 1 <= int(raw_day) <= 31:
        raise ValueError("Le jour d’échéance du loyer doit être compris entre 1 et 31.")
    raw_since = str(form.get("rent_tracking_since", "")).strip()
    since = parse_month(raw_since) if raw_since else None
    if since is None:
        today = date.today()
        since = date(today.year, today.month, 1)
        if lease_start is not None and lease_start > since:
            since = date(lease_start.year, lease_start.month, 1)
    return {"rent_due_day": int(raw_day), "rent_tracking_since": since}


def paid_amounts(payment: RentPayment, tenant: Tenant) -> tuple[int, int]:
    """(rent, charges) received for a paid month; rows from before the amounts
    were recorded fall back to the lease amounts."""
    rent = payment.rent_cents if payment.rent_cents is not None else tenant.rent_cents
    charges = payment.charges_cents if payment.charges_cents is not None else tenant.charges_cents
    return rent, charges
