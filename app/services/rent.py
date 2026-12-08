"""Monthly rent checklist and overdue detection.

A tenant with ``rent_due_day`` set is expected to pay each month of the lease by
that day (clamped to the month's last day, e.g. 31 -> 28/29 in February).
Months are tracked from ``rent_tracking_since`` (default: lease start) until the
lease end or the current month. A month is overdue when its due date is past
(``today > due date``) and it is not checked as paid.

The first month of a lease is different: it is paid on the day the lease starts (signing),
in proportion to the days left in the month, together with the security deposit. It is not
overdue before that day, is shown as due on that day, and the deposit part is never counted as
rent (finances, receipts).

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


def _first_day(day: date) -> date:
    return date(day.year, day.month, 1)


def is_first_month(tenant: Tenant, month: date | str) -> bool:
    """The month the lease starts in, when it is followed from its start."""
    month = parse_month(month) if isinstance(month, str) else month
    if month != _first_day(tenant.lease_start):
        return False
    since = tenant.rent_tracking_since
    return since is None or _first_day(since) <= month


def first_period(tenant: Tenant) -> dict:
    """Rent and charges of the first month in proportion to the days of the lease in it, and the
    deposit asked at signing (see lease_doc.first_period, which prints the same amounts)."""
    from app.services.lease_doc import first_period as lease_first_period  # noqa: PLC0415

    return lease_first_period(tenant)


def last_period(tenant: Tenant) -> dict | None:
    """The last month of a lease ending before the end of a month: rent and charges in proportion
    to the days of the lease in it (from its start when it begins the same month). None when the
    lease has no end date or ends on the last day of a month."""
    end = tenant.lease_end
    if end is None:
        return None
    days_in_month = calendar.monthrange(end.year, end.month)[1]
    first_day = tenant.lease_start.day if _first_day(tenant.lease_start) == _first_day(end) else 1
    days = end.day - first_day + 1
    if days >= days_in_month or days <= 0:
        return None

    def share(cents: int) -> int:
        return (cents * days * 2 + days_in_month) // (days_in_month * 2)  # rounded half up

    rent, charges = share(tenant.rent_cents), share(tenant.charges_cents or 0)
    return {"month": month_key(_first_day(end)), "days": days, "days_in_month": days_in_month,
            "end": end, "rent": rent, "charges": charges, "total": rent + charges}


def is_last_month(tenant: Tenant, month: date | str) -> bool:
    """The month a lease ends in before its last day (paid in proportion)."""
    period = last_period(tenant)
    key = month if isinstance(month, str) else month_key(month)
    return period is not None and period["month"] == key


def tracked_months(tenant: Tenant, today: date) -> list[date]:
    """First days of the months to pay, oldest first (empty when not tracked). The first month
    of a lease starting later is listed already: it is paid at signing."""
    if not tenant.rent_due_day:
        return []
    start = tenant.rent_tracking_since or tenant.lease_start
    start = date(max(start, tenant.lease_start).year, max(start, tenant.lease_start).month, 1)
    end = max(date(today.year, today.month, 1), start if is_first_month(tenant, start) else date.min)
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


def month_due_date(tenant: Tenant, month: date) -> date:
    """The day a month is due: the start of the lease (signing) for its first month."""
    if is_first_month(tenant, month):
        return tenant.lease_start
    return due_date(month, tenant.rent_due_day or 1)


def _payments_by_tenant(session: Session, tenant_ids: list[int]) -> dict[int, dict[str, RentPayment]]:
    if not tenant_ids:
        return {}
    rows = session.exec(select(RentPayment).where(RentPayment.tenant_id.in_(tenant_ids))).all()
    result: dict[int, dict[str, RentPayment]] = {}
    for row in rows:
        result.setdefault(row.tenant_id, {})[row.month] = row
    return result


def _frozen(row: RentPayment | None) -> bool:
    return row is not None and row.rent_cents is not None and row.charges_cents is not None


def due_amounts(row: RentPayment | None, tenant: Tenant, month: str | None = None) -> tuple[int, int]:
    """(rent, charges) due for a month: the amounts recorded with its first
    payment, else the current lease amounts (in proportion for the first month)."""
    if _frozen(row):
        return row.rent_cents, row.charges_cents
    month = row.month if row is not None else month
    if month and is_last_month(tenant, month):  # also covers a lease starting and ending that month
        last = last_period(tenant)
        return last["rent"], last["charges"]
    if month and is_first_month(tenant, month):
        first = first_period(tenant)
        return first["rent"], first["charges"]
    return tenant.rent_cents, tenant.charges_cents


def deposit_due(row: RentPayment | None, tenant: Tenant, month: str | None = None) -> int:
    """The security deposit asked with a month: with the first one only (0 on rows recorded
    before it was asked with the first rent)."""
    if _frozen(row):
        return row.deposit_cents or 0
    month = row.month if row is not None else month
    return (tenant.deposit_cents or 0) if month and is_first_month(tenant, month) else 0


def total_due(row: RentPayment | None, tenant: Tenant, month: str | None = None) -> int:
    """Everything to pay for a month: rent, charges and, the first month, the deposit."""
    return sum(due_amounts(row, tenant, month)) + deposit_due(row, tenant, month)


def received_amount(row: RentPayment | None, tenant: Tenant) -> int:
    """Total received for a month (rows from before v10: all or nothing)."""
    if row is None:
        return 0
    if row.received_cents is not None:
        return row.received_cents
    return sum(due_amounts(row, tenant)) if row.is_paid else 0


def paid_amounts(payment: RentPayment, tenant: Tenant) -> tuple[int, int]:
    """(rent, charges) parts of what was received for a month. A partial
    payment is split in proportion of rent and charges."""
    rent, charges = due_amounts(payment, tenant)
    received = received_amount(payment, tenant)  # the rent first, then the deposit
    total = rent + charges
    if received >= total or total == 0:
        return rent, charges
    charges_part = (received * charges + total // 2) // total
    return received - charges_part, charges_part


def _tenant_status(tenant: Tenant, payments: dict[str, RentPayment], today: date) -> dict:
    months = tracked_months(tenant, today)
    entries = []
    for month in months:
        key = month_key(month)
        row = payments.get(key)
        due_total = total_due(row, tenant, key)
        received = received_amount(row, tenant)
        paid = received >= due_total
        due = month_due_date(tenant, month)
        first = is_first_month(tenant, month)
        entries.append({
            "month": key,
            "label": month_label(month),
            "short_label": short_month_label(month),
            "due_date": due,
            "is_paid": paid,
            "partial": 0 < received < due_total,
            "received_cents": received,
            "due_cents": due_total,
            "remaining_cents": max(0, due_total - received),
            "paid_at": row.paid_at if row and received else None,
            "payment_id": row.id if row and received else None,
            "overdue": not paid and today > due,
            "pending": not paid and today <= due,
            "due_today": not paid and today == due,
            "future": month > _first_day(today),
            "first": first,
            "last": last_period(tenant) if is_last_month(tenant, key) else None,
            "deposit_cents": deposit_due(row, tenant, key) if first else 0,
            "rent_due_cents": sum(due_amounts(row, tenant, key)),
        })
    overdue = [entry for entry in entries if entry["overdue"]]
    first_entry = next((entry for entry in entries if entry["first"]), None)
    return {
        "tracked": bool(tenant.rent_due_day),
        "due_day": tenant.rent_due_day,
        "months": list(reversed(entries)),  # newest first; templates show GRID_MONTHS
        "grid_size": GRID_MONTHS,
        "overdue": overdue,
        "overdue_cents": sum(entry["remaining_cents"] for entry in overdue),
        # The payment at signing, while it is not received (shown with its detail).
        "first": first_entry if first_entry and not first_entry["is_paid"] else None,
        "first_period": first_period(tenant) if first_entry and not first_entry["is_paid"] else None,
        "due_today": [entry for entry in entries if entry["due_today"]],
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
                "amount_cents": entry["remaining_cents"],
                "due_cents": entry["due_cents"],
                "partial": entry["partial"],
            })
    alerts.sort(key=lambda alert: (alert["due_date"], alert["property_name"], alert["tenant_name"]))
    return alerts


def _fr(cents: int) -> str:
    return f"{cents / 100:.2f}".replace(".", ",")


def _month_row(session: Session, tenant: Tenant, month_value: str, today: date) -> RentPayment:
    """Existing or new row of a month of the lease. Only months of the lease,
    up to next month (advance payment), can be set."""
    month = parse_month(month_value)
    lease_start = date(tenant.lease_start.year, tenant.lease_start.month, 1)
    latest = max(_next_month(date(today.year, today.month, 1)), lease_start)  # first month: paid at signing
    if tenant.lease_end is not None:
        latest = min(latest, date(tenant.lease_end.year, tenant.lease_end.month, 1))
    if month < lease_start or month > latest:
        raise ValueError("Ce mois est hors de la période du bail.")
    key = month_key(month)
    row = session.exec(
        select(RentPayment).where(RentPayment.tenant_id == tenant.id, RentPayment.month == key)
    ).first()
    return row if row is not None else RentPayment(tenant_id=tenant.id, month=key)


def _store(session: Session, tenant: Tenant, row: RentPayment, received: int, user_id: int | None) -> RentPayment:
    if received > 0:
        if row.rent_cents is None or row.charges_cents is None or not row.received_cents:
            # First money for this month: freeze the amounts due (and the deposit asked with it).
            row.rent_cents, row.charges_cents = due_amounts(None, tenant, row.month)
            row.deposit_cents = deposit_due(None, tenant, row.month) or None
        row.received_cents = received
        row.is_paid = received >= row.rent_cents + row.charges_cents + (row.deposit_cents or 0)
        row.paid_at = datetime.now(timezone.utc).replace(tzinfo=None)
    else:
        row.received_cents = 0
        row.is_paid = False
        row.paid_at = None
        row.rent_cents = row.charges_cents = row.deposit_cents = None
    row.marked_by = user_id
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def set_payment(
    session: Session,
    tenant: Tenant,
    month_value: str,
    paid: bool,
    user_id: int | None,
    today: date | None = None,
) -> RentPayment:
    """Check (fully received) or uncheck (nothing received) one month."""
    row = _month_row(session, tenant, month_value, today or date.today())
    due_total = total_due(row if row.received_cents else None, tenant, row.month)
    return _store(session, tenant, row, due_total if paid else 0, user_id)


def set_received(
    session: Session,
    tenant: Tenant,
    month_value: str,
    amount_cents: int,
    user_id: int | None,
    *,
    add: bool = False,
    today: date | None = None,
) -> RentPayment:
    """Record the amount received for a month: the new total, or with ``add``
    one more transfer added to what was already received. A total equal to
    rent + charges makes the month paid; more than that is refused."""
    if amount_cents < 0:
        raise ValueError("Le montant reçu ne peut pas être négatif.")
    row = _month_row(session, tenant, month_value, today or date.today())
    already = received_amount(row, tenant) if row.id is not None else 0
    total = already + amount_cents if add else amount_cents
    due_total = total_due(row if already else None, tenant, row.month)
    if total > due_total:
        raise ValueError(
            f"Le total reçu ({_fr(total)} €) dépasse le montant dû pour ce mois ({_fr(due_total)} €)."
        )
    return _store(session, tenant, row, total, user_id)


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
