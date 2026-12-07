"""Annual rent revision based on the IRL index (Indice de référence des loyers).

The rent of a residential lease may be revised once a year, on the lease
anniversary (or the date set in the lease), with:

    new rent = current rent x new IRL / IRL of the same quarter one year earlier

The indices are published by INSEE each quarter; the user types them in, the
application never fetches anything.
"""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlmodel import Session, select

from app.models import RentRevision, Tenant

IRL_MIN = 50.0
IRL_MAX = 1000.0


def _anniversary(start: date, year: int) -> date:
    try:
        return start.replace(year=year)
    except ValueError:  # 29 February
        return date(year, 2, 28)


def _first_revision(tenant: Tenant) -> date:
    """The lease anniversary, or the first revision day set in the lease after its start."""
    if tenant.revision_date is None:
        return _anniversary(tenant.lease_start, tenant.lease_start.year + 1)
    first = _anniversary(tenant.revision_date, tenant.lease_start.year)
    if first <= tenant.lease_start:
        first = _anniversary(tenant.revision_date, tenant.lease_start.year + 1)
    return first


def next_revision_date(tenant: Tenant, today: date) -> date | None:
    """Day on which the rent can (or could) be revised: the lease anniversary, or the
    revision day set in the lease (``Tenant.revision_date``, day and month only).

    The latest such day already passed and not used by a revision; if there is
    none, the next one. A revision cannot be backdated beyond a year, so an
    older missed day is replaced by the newer one. None for a lease that has ended.
    """
    if tenant.lease_end is not None and tenant.lease_end < today:
        return None
    anchor = tenant.revision_date or tenant.lease_start
    first = _first_revision(tenant)
    # A skipped day counts as used: the next one is suggested.
    reference = max(
        day for day in (tenant.lease_start, tenant.last_rent_revision, tenant.revision_skipped_on) if day
    )
    year = max(reference.year, first.year)
    candidate = _anniversary(anchor, year)
    while candidate <= reference or candidate < first:
        year += 1
        candidate = _anniversary(anchor, year)
    if candidate > today:
        return candidate
    # Move forward to the latest revision day that is not in the future.
    while _anniversary(anchor, year + 1) <= today:
        year += 1
    return _anniversary(anchor, year)


def revision_due(tenant: Tenant, today: date) -> bool:
    due = next_revision_date(tenant, today)
    return due is not None and due <= today


def skip_revision(session: Session, tenant: Tenant, anniversary: date, today: date | None = None) -> None:
    """Do not revise the rent on this anniversary (the suggestion moves to the next one)."""
    expected = next_revision_date(tenant, today or date.today())
    if expected is None or anniversary != expected:
        raise ValueError("Cette révision n’est plus proposée : rechargez la page.")
    tenant.revision_skipped_on = anniversary
    session.add(tenant)
    session.commit()


def undo_skip_revision(session: Session, tenant: Tenant) -> None:
    tenant.revision_skipped_on = None
    session.add(tenant)
    session.commit()


def parse_index(value: str, label: str) -> float:
    raw = (value or "").strip().replace(",", ".")
    try:
        number = float(raw)
    except ValueError as exc:
        raise ValueError(f"{label} : saisissez un nombre, par exemple 145,47.") from exc
    if not IRL_MIN <= number <= IRL_MAX:
        raise ValueError(f"{label} : la valeur {raw} ne ressemble pas à un indice IRL (entre 50 et 1000).")
    return number


def compute_new_rent(rent_cents: int, irl_old: float, irl_new: float) -> int:
    """Rounded to the cent (half up), computed in decimal to avoid float drift."""
    value = Decimal(rent_cents) * Decimal(str(irl_new)) / Decimal(str(irl_old))
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def apply_revision(
    session: Session,
    tenant: Tenant,
    *,
    irl_old: float,
    irl_new: float,
    effective_date: date,
    user_id: int | None,
    irl_quarter: int | None = None,
    irl_year: int | None = None,
) -> RentRevision:
    """Update the lease rent and keep the history. A lower index lowers the rent."""
    if tenant.lease_start > effective_date:
        raise ValueError("La révision ne peut pas précéder le début du bail.")
    new_rent = compute_new_rent(tenant.rent_cents, irl_old, irl_new)
    revision = RentRevision(
        tenant_id=tenant.id,
        effective_date=effective_date,
        old_rent_cents=tenant.rent_cents,
        new_rent_cents=new_rent,
        irl_old=irl_old,
        irl_new=irl_new,
        irl_quarter=irl_quarter,
        irl_year=irl_year,
        charges_cents=tenant.charges_cents,
        created_by=user_id,
    )
    tenant.rent_cents = new_rent
    tenant.last_rent_revision = effective_date
    session.add(revision)
    session.add(tenant)
    session.commit()
    session.refresh(revision)
    return revision


def revisions_by_tenant(session: Session, tenant_ids: list[int]) -> dict[int, list[RentRevision]]:
    """History of the given tenants, newest first (one query)."""
    if not tenant_ids:
        return {}
    rows = session.exec(
        select(RentRevision)
        .where(RentRevision.tenant_id.in_(tenant_ids))
        .order_by(RentRevision.effective_date.desc(), RentRevision.id.desc())
    ).all()
    result: dict[int, list[RentRevision]] = {}
    for row in rows:
        result.setdefault(row.tenant_id, []).append(row)
    return result


def tenant_extras(session: Session, tenants: list[Tenant], today: date | None = None) -> dict:
    """Template context for tenant rows: revision history and next revision date."""
    today = today or date.today()
    return {
        "revisions": revisions_by_tenant(session, [tenant.id for tenant in tenants]),
        "revision_dates": {tenant.id: next_revision_date(tenant, today) for tenant in tenants},
        "today": today,
    }


def parse_quarter(quarter: str, year: str) -> tuple[int | None, int | None]:
    """Optional quarter (1-4) and year of the new index, for the letter."""
    quarter, year = (quarter or "").strip(), (year or "").strip()
    q = int(quarter) if quarter.isdigit() else None
    if q is not None and not 1 <= q <= 4:
        raise ValueError("Le trimestre de l’indice va de 1 à 4.")
    y = int(year) if year.isdigit() else None
    if year and (y is None or not 2000 <= y <= 2100):
        raise ValueError("Année de l’indice invalide.")
    return q, y


def get(session: Session, tenant_id: int, revision_id: int) -> RentRevision:
    revision = session.get(RentRevision, revision_id)
    if revision is None or revision.tenant_id != tenant_id:
        raise LookupError("Révision introuvable.")
    return revision


def last_quarter(session: Session, tenant_id: int) -> int | None:
    """Quarter used at the previous revision, to prefill the next one."""
    return session.exec(select(RentRevision.irl_quarter).where(
        RentRevision.tenant_id == tenant_id, RentRevision.irl_quarter.is_not(None),
    ).order_by(RentRevision.effective_date.desc())).first()
