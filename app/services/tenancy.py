from datetime import date
from decimal import Decimal, InvalidOperation

from sqlmodel import Session, select

from app.models import Event, EventKind, Tenant
from app.services.rent import parse_due_fields


def is_tenant_current(tenant: Tenant, today: date | None = None) -> bool:
    today = today or date.today()
    return tenant.lease_start <= today and (
        tenant.lease_end is None or tenant.lease_end >= today
    )


def current_tenant(tenants: list[Tenant], today: date | None = None) -> Tenant | None:
    active = [tenant for tenant in tenants if is_tenant_current(tenant, today)]
    return max(active, key=lambda tenant: (tenant.lease_start, tenant.id or 0), default=None)


def list_tenants(session: Session, property_id: int) -> list[Tenant]:
    return list(
        session.exec(
            select(Tenant)
            .where(Tenant.property_id == property_id)
            .order_by(Tenant.lease_start.desc(), Tenant.id.desc())
        ).all()
    )


def list_current_tenants(session: Session, property_ids: list[int]) -> list[Tenant]:
    if not property_ids:
        return []
    today = date.today()
    return list(
        session.exec(
            select(Tenant)
            .where(
                Tenant.property_id.in_(property_ids),
                Tenant.lease_start <= today,
                (Tenant.lease_end.is_(None)) | (Tenant.lease_end >= today),
            )
            .order_by(Tenant.lease_start.desc(), Tenant.id.desc())
        ).all()
    )


def _parse_money(value: str, label: str) -> int:
    try:
        amount_text = value.strip()
        if not amount_text:
            raise ValueError
        amount = Decimal(amount_text.replace(",", "."))
        if not amount.is_finite() or amount < 0:
            raise ValueError
        cents = int((amount * 100).quantize(Decimal("1")))
        if cents > 9_223_372_036_854_775_807:
            raise ValueError
        return cents
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Le montant « {label} » est invalide.") from exc


def parse_tenant_form(form) -> dict[str, object]:
    name = str(form.get("name", "")).strip()
    phone = str(form.get("phone", "")).strip() or None
    email = str(form.get("email", "")).strip() or None
    notes = str(form.get("notes", "")).strip() or None
    contact_text = str(form.get("contact_id", "")).strip()
    try:
        contact_id = int(contact_text) if contact_text else None
    except ValueError as exc:
        raise ValueError("Le contact sélectionné est invalide.") from exc
    if not name or len(name) > 150:
        raise ValueError("Le nom du locataire est obligatoire (150 caractères maximum).")
    if phone and len(phone) > 50:
        raise ValueError("Le téléphone ne peut pas dépasser 50 caractères.")
    if email and (len(email) > 254 or "@" not in email):
        raise ValueError("L’adresse e-mail est invalide.")
    if notes and len(notes) > 10_000:
        raise ValueError("Les notes ne peuvent pas dépasser 10 000 caractères.")
    try:
        lease_start = date.fromisoformat(str(form.get("lease_start", "")))
        lease_end_text = str(form.get("lease_end", "")).strip()
        notice_text = str(form.get("notice_date", "")).strip()
        lease_end = date.fromisoformat(lease_end_text) if lease_end_text else None
        notice_date = date.fromisoformat(notice_text) if notice_text else None
        revision_text = str(form.get("revision_date", "")).strip()
        revision_date = date.fromisoformat(revision_text) if revision_text else None
    except ValueError as exc:
        raise ValueError("Une date de bail ou de préavis est invalide.") from exc
    if lease_end is not None and lease_end < lease_start:
        raise ValueError("La fin du bail ne peut pas précéder son début.")
    return {
        "name": name,
        "phone": phone,
        "email": email,
        "rent_cents": _parse_money(str(form.get("rent", "")), "loyer"),
        "charges_cents": _parse_money(str(form.get("charges", "")), "charges"),
        "deposit_cents": _parse_money(str(form.get("deposit", "")), "dépôt"),
        "lease_start": lease_start,
        "lease_end": lease_end,
        "notice_date": notice_date,
        "revision_date": revision_date,
        "notes": notes,
        "contact_id": contact_id,
        "auto_notice": bool(form.get("auto_notice")),
        "auto_receipt": bool(form.get("auto_receipt")),
        **parse_due_fields(form, lease_start),
    }


def save_tenant(
    session: Session,
    property_id: int,
    values: dict[str, object],
    tenant: Tenant | None = None,
) -> Tenant:
    if tenant is None:
        tenant = Tenant(property_id=property_id, **values)
    else:
        for field, value in values.items():
            setattr(tenant, field, value)
    session.add(tenant)
    session.commit()
    session.refresh(tenant)
    from app.services.guarantees import follow_lease  # noqa: PLC0415

    follow_lease(session, tenant)  # guarantors become « ancien garant » with the lease
    return tenant


def delete_tenant(session: Session, tenant: Tenant) -> None:
    session.delete(tenant)
    session.commit()


def list_events(session: Session, property_id: int, limit: int | None = None) -> list[Event]:
    query = (
        select(Event)
        .where(Event.property_id == property_id)
        .order_by(Event.date.desc(), Event.id.desc())
    )
    if limit is not None:
        query = query.limit(limit)
    return list(session.exec(query).all())


def parse_event_form(form) -> dict[str, object]:
    try:
        kind = EventKind(str(form.get("kind", "")))
        event_date = date.fromisoformat(str(form.get("date", "")))
    except ValueError as exc:
        raise ValueError("Le type ou la date de l’événement est invalide.") from exc
    title = str(form.get("title", "")).strip()
    description = str(form.get("description", "")).strip() or None
    if not title or len(title) > 150:
        raise ValueError("Le titre de l’événement est obligatoire (150 caractères maximum).")
    if description and len(description) > 5000:
        raise ValueError("La description ne peut pas dépasser 5 000 caractères.")
    from app.services.agenda import parse_details, parse_time  # noqa: PLC0415

    start_time = parse_time(form.get("start_time"), "début")
    end_time = parse_time(form.get("end_time"), "fin")
    if end_time and not start_time:
        raise ValueError("Indiquez l’heure de début avant l’heure de fin.")
    if start_time and end_time and end_time <= start_time:
        raise ValueError("L’heure de fin doit suivre l’heure de début.")
    return {"kind": kind, "date": event_date, "title": title, "description": description,
            "start_time": start_time, "end_time": end_time, **parse_details(form)}


def save_event(
    session: Session,
    property_id: int,
    values: dict[str, object],
    event: Event | None = None,
) -> Event:
    if event is None:
        event = Event(property_id=property_id, **values)
    else:
        for field, value in values.items():
            setattr(event, field, value)
    session.add(event)
    session.commit()
    session.refresh(event)
    return event


def delete_event(session: Session, event: Event) -> None:
    session.delete(event)
    session.commit()
