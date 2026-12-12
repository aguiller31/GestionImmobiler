"""Yearly regularisation of the recoverable charges ("régularisation des charges").

For each lease and calendar year, the tenant's share of the recoverable
expenses entered for the property is compared with the charge provisions
called over the year. The share is prorated by days of occupation; when
several leases overlap (flat share), the expenses are split between them in
proportion of their days, and vacant days stay with the landlord.

Provisions are the ones *called* (due) for the months of the lease in the
year, not the ones received: a month left unpaid stays in the rent tracking,
so it is not counted twice.

The first, partial year of a lease (a tenant arrived in December) can be left to the next year's
regularisation, which then covers both periods, each prorated on its own expenses. The law asks
for a yearly regularisation of the provisions (loi du 6 juillet 1989, art. 23) but sets no date:
the landlord may claim charges for three years (art. 7-1), and when the regularisation comes after
the end of the year following the one the charges were due for, the tenant may pay it in twelve
monthly instalments (art. 23, last paragraph).
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlmodel import Session, select

from app.models import ChargeSettlement, Expense, Property, RentPayment, Tenant
from app.services.finances import CATEGORY_LABELS
from app.services.rent import due_amounts
from app.services.tenancy import _parse_money


def _year_bounds(year: int) -> tuple[date, date]:
    return date(year, 1, 1), date(year, 12, 31)


def occupied_days(tenant: Tenant, year: int) -> int:
    first, last = _year_bounds(year)
    start = max(first, tenant.lease_start)
    end = min(last, tenant.lease_end) if tenant.lease_end else last
    return max(0, (end - start).days + 1)


def _lease_months(tenant: Tenant, year: int) -> list[str]:
    months = []
    for month in range(1, 13):
        first = date(year, month, 1)
        last = date(year + month // 12, month % 12 + 1, 1)
        if tenant.lease_start < last and (tenant.lease_end is None or tenant.lease_end >= first):
            months.append(f"{year:04d}-{month:02d}")
    return months


def _split(amount: int, weight: int, total_weight: int) -> int:
    return (amount * weight + total_weight // 2) // total_weight if total_weight else 0


def can_defer(tenant: Tenant, year: int) -> bool:
    """Only the first year of a lease still running at its end can wait for the next one."""
    return tenant.lease_start.year == year and (tenant.lease_end is None or tenant.lease_end.year > year)


def property_statements(session: Session, property_: Property, year: int, carry: bool = True) -> dict:
    """Regularisation of every lease of the property overlapping ``year``
    (4 queries, plus the previous year's when a lease's first year was deferred to this one)."""
    first, last = _year_bounds(year)
    tenants = [
        tenant for tenant in session.exec(
            select(Tenant).where(Tenant.property_id == property_.id).order_by(Tenant.lease_start)
        ).all()
        if occupied_days(tenant, year)
    ]
    expenses = session.exec(
        select(Expense)
        .where(Expense.property_id == property_.id, Expense.recoverable.is_(True))
        .where(Expense.spent_on >= first, Expense.spent_on <= last)
        .order_by(Expense.spent_on)
    ).all()
    tenant_ids = [tenant.id for tenant in tenants]
    payments: dict[int, dict[str, RentPayment]] = {}
    settlements: dict[int, ChargeSettlement] = {}
    if tenant_ids:
        for row in session.exec(
            select(RentPayment)
            .where(RentPayment.tenant_id.in_(tenant_ids))
            .where(RentPayment.month >= f"{year:04d}-01", RentPayment.month <= f"{year:04d}-12")
        ).all():
            payments.setdefault(row.tenant_id, {})[row.month] = row
        deferred_before: set[int] = set()
        for row in session.exec(
            select(ChargeSettlement)
            .where(ChargeSettlement.tenant_id.in_(tenant_ids), ChargeSettlement.year.in_((year, year - 1)))
        ).all():
            if row.year == year:
                settlements[row.tenant_id] = row
            elif row.deferred and carry:
                deferred_before.add(row.tenant_id)
    else:
        deferred_before = set()
    carried: dict[int, dict] = {}
    if deferred_before:
        previous = property_statements(session, property_, year - 1, carry=False)
        carried = {item["tenant"].id: item for item in previous["statements"] if item["tenant"].id in deferred_before}

    total = sum(expense.amount_cents for expense in expenses)
    by_category: dict = {}
    for expense in expenses:
        by_category[expense.category] = by_category.get(expense.category, 0) + expense.amount_cents
    days_in_year = (last - first).days + 1
    days = {tenant.id: occupied_days(tenant, year) for tenant in tenants}
    shared_days = max(days_in_year, sum(days.values()))

    statements = []
    for tenant in tenants:
        weight = days[tenant.id]
        categories = [
            {"category": category, "label": CATEGORY_LABELS[category],
             "total": amount, "share": _split(amount, weight, shared_days)}
            for category, amount in sorted(by_category.items(), key=lambda item: -item[1])
        ]
        share = sum(item["share"] for item in categories)
        months = _lease_months(tenant, year)
        rows = payments.get(tenant.id, {})
        provisions = sum(due_amounts(rows.get(month), tenant, month)[1] for month in months)
        lease_start = max(first, tenant.lease_start)
        lease_end = min(last, tenant.lease_end) if tenant.lease_end else last
        own_share = share
        before = carried.get(tenant.id)
        if before is not None:  # the first months, deferred from last year
            share += before["share_cents"]
            provisions += before["provisions_cents"]
        row = settlements.get(tenant.id)
        deferred = row is not None and row.deferred
        statements.append({
            "tenant": tenant,
            "carried": before,
            "deferred": deferred,
            "can_defer": can_defer(tenant, year),
            "period_start": before["period_start"] if before else lease_start,
            "period_end": lease_end,
            "days": weight,
            "days_in_year": days_in_year,
            "shared_days": shared_days,
            "months": len(months) + (before["months"] if before else 0),
            "categories": categories,
            "share_cents": share,
            "provisions_cents": provisions,
            "balance_cents": share - provisions,
            "suggested_provision_cents": _split(own_share, days_in_year, weight * 12) if weight else 0,
            "settlement": None if deferred else row,
        })
    return {
        "year": year,
        "expenses": expenses,
        "total_cents": total,
        "by_category": by_category,
        "statements": statements,
    }


def statement_for(session: Session, property_: Property, tenant_id: int, year: int) -> dict | None:
    data = property_statements(session, property_, year)
    for statement in data["statements"]:
        if statement["tenant"].id == tenant_id:
            return {**data, "statement": statement}
    return None


def parse_amount(raw, label: str) -> int:
    """Euros typed by hand or shown by the ``euros`` filter ("1 234,50 €")."""
    return _parse_money("".join(str(raw or "").split()).replace("€", ""), label)


def parse_settlement_form(form, statement: dict) -> tuple[int, int]:
    """(share, provisions) from the form, defaulting to the computed values."""
    def amount(field: str, default: int, label: str) -> int:
        raw = str(form.get(field, "") or "").strip()
        return parse_amount(raw, label) if raw else default

    return (
        amount("share", statement["share_cents"], "quote-part des charges"),
        amount("provisions", statement["provisions_cents"], "provisions"),
    )


def record_settlement(
    session: Session, tenant: Tenant, year: int, share_cents: int, provisions_cents: int,
    user_id: int | None,
) -> ChargeSettlement:
    if year > date.today().year:
        raise ValueError("Impossible de régulariser une année qui n’a pas commencé.")
    row = session.exec(
        select(ChargeSettlement).where(ChargeSettlement.tenant_id == tenant.id, ChargeSettlement.year == year)
    ).first()
    if row is not None and row.settled_at is not None:
        raise ValueError("Cette régularisation est déjà réglée : annulez le règlement pour la modifier.")
    row = row or ChargeSettlement(tenant_id=tenant.id, year=year, charges_share_cents=0,
                                  provisions_cents=0, balance_cents=0)
    row.deferred = False
    row.charges_share_cents = share_cents
    row.provisions_cents = provisions_cents
    row.balance_cents = share_cents - provisions_cents
    row.created_by = user_id
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def get_settlement(session: Session, tenant_id: int, year: int) -> ChargeSettlement | None:
    """The regularisation recorded for the year (not a deferral, which holds no amount)."""
    row = session.exec(
        select(ChargeSettlement).where(ChargeSettlement.tenant_id == tenant_id, ChargeSettlement.year == year)
    ).first()
    return None if row is not None and row.deferred else row


def defer(session: Session, tenant: Tenant, year: int, user_id: int | None) -> ChargeSettlement:
    """Leave the lease's first year to the next year's regularisation."""
    if not can_defer(tenant, year):
        raise ValueError("Seule la première année d’un bail en cours peut être reportée sur l’année suivante.")
    row = session.exec(
        select(ChargeSettlement).where(ChargeSettlement.tenant_id == tenant.id, ChargeSettlement.year == year)
    ).first()
    if row is not None and not row.deferred and row.settled_at is not None:
        raise ValueError("Cette régularisation est déjà réglée : annulez le règlement pour la reporter.")
    row = row or ChargeSettlement(tenant_id=tenant.id, year=year, charges_share_cents=0,
                                  provisions_cents=0, balance_cents=0)
    row.deferred, row.charges_share_cents, row.provisions_cents, row.balance_cents = True, 0, 0, 0
    row.created_by = user_id
    session.add(row)
    session.commit()
    return row


def undefer(session: Session, tenant: Tenant, year: int) -> None:
    """Regularise the first year on its own again."""
    row = session.exec(
        select(ChargeSettlement).where(ChargeSettlement.tenant_id == tenant.id, ChargeSettlement.year == year)
    ).first()
    if row is not None and row.deferred:
        nxt = get_settlement(session, tenant.id, year + 1)
        if nxt is not None and nxt.settled_at is not None:
            raise ValueError(f"La régularisation {year + 1}, qui inclut ces mois, est déjà réglée.")
        session.delete(row)
        session.commit()


def set_settled(session: Session, row: ChargeSettlement, settled: bool) -> ChargeSettlement:
    row.settled_at = datetime.now(timezone.utc).replace(tzinfo=None) if settled else None
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def delete_settlement(session: Session, row: ChargeSettlement) -> None:
    session.delete(row)
    session.commit()


def apply_provision(session: Session, tenant: Tenant, monthly_cents: int) -> Tenant:
    """New monthly charge provision for the coming months (months already
    paid keep the amounts recorded with them)."""
    if monthly_cents < 0:
        raise ValueError("La provision ne peut pas être négative.")
    tenant.charges_cents = monthly_cents
    session.add(tenant)
    session.commit()
    session.refresh(tenant)
    return tenant
