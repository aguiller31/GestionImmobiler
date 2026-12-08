"""Yearly regularisation of the recoverable charges ("régularisation des charges").

For each lease and calendar year, the tenant's share of the recoverable
expenses entered for the property is compared with the charge provisions
called over the year. The share is prorated by days of occupation; when
several leases overlap (flat share), the expenses are split between them in
proportion of their days, and vacant days stay with the landlord.

Provisions are the ones *called* (due) for the months of the lease in the
year, not the ones received: a month left unpaid stays in the rent tracking,
so it is not counted twice.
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


def property_statements(session: Session, property_: Property, year: int) -> dict:
    """Regularisation of every lease of the property overlapping ``year``
    (4 queries)."""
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
        for row in session.exec(
            select(ChargeSettlement)
            .where(ChargeSettlement.tenant_id.in_(tenant_ids), ChargeSettlement.year == year)
        ).all():
            settlements[row.tenant_id] = row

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
        statements.append({
            "tenant": tenant,
            "period_start": lease_start,
            "period_end": lease_end,
            "days": weight,
            "days_in_year": days_in_year,
            "shared_days": shared_days,
            "months": len(months),
            "categories": categories,
            "share_cents": share,
            "provisions_cents": provisions,
            "balance_cents": share - provisions,
            "suggested_provision_cents": _split(share, days_in_year, weight * 12) if weight else 0,
            "settlement": settlements.get(tenant.id),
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
    row.charges_share_cents = share_cents
    row.provisions_cents = provisions_cents
    row.balance_cents = share_cents - provisions_cents
    row.created_by = user_id
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def get_settlement(session: Session, tenant_id: int, year: int) -> ChargeSettlement | None:
    return session.exec(
        select(ChargeSettlement).where(ChargeSettlement.tenant_id == tenant_id, ChargeSettlement.year == year)
    ).first()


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
