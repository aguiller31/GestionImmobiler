"""Contact interactions: calls, emails, visits, notes (manual or imported)."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import extract, func, or_
from sqlmodel import Session, select

from app.models import (
    Contact,
    ContactProperty,
    Document,
    Interaction,
    InteractionDirection,
    InteractionDocument,
    InteractionKind,
    InteractionSource,
    Property,
    PropertyMember,
    Tenant,
)
from app.services.contacts import contact_is_visible

PAGE_SIZE = 25

KIND_LABELS = {
    "call": "Appel",
    "email": "E-mail",
    "sms": "SMS",
    "visit": "Visite",
    "letter": "Courrier",
    "note": "Note",
}
# Names of SVG icons (app/static/icons.svg), rendered by partials/icons.html.
KIND_ICONS = {
    "call": "phone",
    "email": "mail",
    "sms": "chat",
    "visit": "home",
    "letter": "mail",
    "note": "note",
}


def kind_labels(calls_enabled: bool = True) -> dict[str, str]:
    """Interaction kinds offered in forms/filters; calls are hidden for users
    without a phone-calls folder."""
    if calls_enabled:
        return dict(KIND_LABELS)
    return {key: label for key, label in KIND_LABELS.items() if key != "call"}


def calls_enabled_for(user) -> bool:
    return bool(user is not None and (getattr(user, "call_import_dir", None) or "").strip())


DIRECTION_LABELS = {
    "incoming": "Reçu",
    "outgoing": "Émis",
    "missed": "Manqué",
    "none": "",
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def local_to_utc(value: datetime) -> datetime:
    """Interpret a naive datetime as server-local time and return naive UTC."""
    if value.tzinfo is None:
        value = value.astimezone()
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def utc_to_local(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)


def ago_label(value: datetime | None, now: datetime | None = None) -> str:
    if value is None:
        return "Aucun échange"
    days = ((now or utcnow()) - value).days
    if days <= 0:
        return "aujourd’hui"
    if days == 1:
        return "hier"
    if days < 60:
        return f"il y a {days} jours"
    if days < 730:
        return f"il y a {days // 30} mois"
    return f"il y a {days // 365} ans"


def visible_property_ids(session: Session, user_id: int) -> list[int]:
    return list(
        session.exec(
            select(PropertyMember.property_id).where(PropertyMember.user_id == user_id)
        ).all()
    )


def _clean(value: str | None, limit: int, label: str) -> str | None:
    value = (value or "").strip()
    if len(value) > limit:
        raise ValueError(f"{label} ne peut pas dépasser {limit} caractères.")
    return value or None


def _check_property(
    session: Session, property_id: int | None, user_id: int
) -> int | None:
    if property_id is None:
        return None
    if property_id not in visible_property_ids(session, user_id):
        raise ValueError("Bien introuvable.")
    return property_id


def _usable_documents(
    session: Session, document_ids: list[int], user_id: int
) -> list[Document]:
    if not document_ids:
        return []
    allowed = visible_property_ids(session, user_id)
    documents = session.exec(
        select(Document).where(
            Document.id.in_(set(document_ids)),
            Document.property_id.in_(allowed),
            Document.trashed_at.is_(None),
        )
    ).all()
    if len(documents) != len(set(document_ids)):
        raise ValueError("Document introuvable.")
    return list(documents)


def _enum_value(enum_cls, value) -> str:
    try:
        return enum_cls(value).value
    except ValueError as exc:
        raise ValueError("Valeur invalide.") from exc


def create_interaction(
    session: Session,
    *,
    contact_id: int,
    user_id: int,
    kind: str,
    occurred_at: datetime,
    direction: str = "none",
    duration_seconds: int | None = None,
    subject: str | None = None,
    summary: str | None = None,
    property_id: int | None = None,
    document_ids: list[int] | None = None,
) -> Interaction:
    if not contact_is_visible(session, contact_id, user_id):
        raise LookupError("Contact introuvable.")
    if duration_seconds is not None and not 0 <= duration_seconds <= 86400:
        raise ValueError("La durée est invalide.")
    documents = _usable_documents(session, document_ids or [], user_id)
    interaction = Interaction(
        contact_id=contact_id,
        property_id=_check_property(session, property_id, user_id),
        kind=_enum_value(InteractionKind, kind),
        direction=_enum_value(InteractionDirection, direction),
        occurred_at=occurred_at,
        duration_seconds=duration_seconds,
        subject=_clean(subject, 500, "L’objet"),
        summary=_clean(summary, 10000, "Le résumé"),
        source=InteractionSource.MANUAL.value,
        created_by=user_id,
    )
    session.add(interaction)
    session.flush()
    for document in documents:
        session.add(
            InteractionDocument(interaction_id=interaction.id, document_id=document.id)
        )
    session.commit()
    session.refresh(interaction)
    return interaction


def get_interaction(session: Session, interaction_id: int, user_id: int) -> Interaction:
    interaction = session.get(Interaction, interaction_id)
    if interaction is None or not contact_is_visible(
        session, interaction.contact_id, user_id
    ):
        raise LookupError("Échange introuvable.")
    return interaction


def update_interaction(
    session: Session,
    interaction_id: int,
    user_id: int,
    *,
    kind: str | None = None,
    direction: str | None = None,
    occurred_at: datetime | None = None,
    duration_seconds: int | None = None,
    subject: str | None = None,
    summary: str | None = None,
    property_id: int | None = None,
    set_property: bool = False,
) -> Interaction:
    interaction = get_interaction(session, interaction_id, user_id)
    if interaction.source == InteractionSource.MANUAL.value:
        if kind is not None:
            interaction.kind = _enum_value(InteractionKind, kind)
        if direction is not None:
            interaction.direction = _enum_value(InteractionDirection, direction)
        if occurred_at is not None:
            interaction.occurred_at = occurred_at
        if duration_seconds is not None:
            if not 0 <= duration_seconds <= 86400:
                raise ValueError("La durée est invalide.")
            interaction.duration_seconds = duration_seconds
        if subject is not None:
            interaction.subject = _clean(subject, 500, "L’objet")
    if summary is not None:
        interaction.summary = _clean(summary, 10000, "Le résumé")
    if set_property:
        interaction.property_id = _check_property(session, property_id, user_id)
    session.add(interaction)
    session.commit()
    session.refresh(interaction)
    return interaction


def delete_interaction(session: Session, interaction_id: int, user_id: int) -> None:
    interaction = get_interaction(session, interaction_id, user_id)
    session.delete(interaction)
    session.commit()


def link_document(
    session: Session, interaction_id: int, document_id: int, user_id: int
) -> None:
    interaction = get_interaction(session, interaction_id, user_id)
    _usable_documents(session, [document_id], user_id)
    if session.get(InteractionDocument, (interaction.id, document_id)) is None:
        session.add(
            InteractionDocument(interaction_id=interaction.id, document_id=document_id)
        )
        session.commit()


def unlink_document(
    session: Session, interaction_id: int, document_id: int, user_id: int
) -> None:
    interaction = get_interaction(session, interaction_id, user_id)
    link = session.get(InteractionDocument, (interaction.id, document_id))
    if link is not None:
        session.delete(link)
        session.commit()


def _visible_filter(session: Session, user_id: int):
    return or_(
        Interaction.property_id.is_(None),
        Interaction.property_id.in_(
            select(PropertyMember.property_id).where(PropertyMember.user_id == user_id)
        ),
    )


def timeline(
    session: Session,
    user_id: int,
    contact_id: int,
    *,
    kind: str | None = None,
    property_id: int | None = None,
    year: int | None = None,
    page: int = 1,
    page_size: int = PAGE_SIZE,
    include_calls: bool = True,
) -> dict:
    """Paginated timeline of a contact. Always 4 queries at most, whatever the size."""
    if not contact_is_visible(session, contact_id, user_id):
        raise LookupError("Contact introuvable.")
    conditions = [Interaction.contact_id == contact_id, _visible_filter(session, user_id)]
    if not include_calls:
        conditions.append(Interaction.kind != "call")
    if kind:
        conditions.append(Interaction.kind == kind)
    if property_id:
        conditions.append(Interaction.property_id == property_id)
    if year:
        conditions.append(extract("year", Interaction.occurred_at) == year)
    total = session.exec(select(func.count(Interaction.id)).where(*conditions)).one()
    page = max(1, page)
    rows = session.exec(
        select(Interaction, Property.name)
        .outerjoin(Property, Property.id == Interaction.property_id)
        .where(*conditions)
        .order_by(Interaction.occurred_at.desc(), Interaction.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    ids = [interaction.id for interaction, _ in rows]
    documents: dict[int, list[Document]] = {}
    if ids:
        for interaction_id, document in session.exec(
            select(InteractionDocument.interaction_id, Document)
            .join(Document, Document.id == InteractionDocument.document_id)
            .where(
                InteractionDocument.interaction_id.in_(ids),
                Document.trashed_at.is_(None),
            )
        ).all():
            documents.setdefault(interaction_id, []).append(document)
    return {
        "items": [
            {
                "interaction": interaction,
                "property_name": property_name,
                "documents": documents.get(interaction.id, []),
            }
            for interaction, property_name in rows
        ],
        "total": total,
        "page": page,
        "pages": max(1, -(-total // page_size)),
    }


def years_for_contact(
    session: Session, user_id: int, contact_id: int, include_calls: bool = True
) -> list[int]:
    conditions = [Interaction.contact_id == contact_id, _visible_filter(session, user_id)]
    if not include_calls:
        conditions.append(Interaction.kind != "call")
    values = session.exec(
        select(extract("year", Interaction.occurred_at)).where(*conditions).distinct()
    ).all()
    return sorted({int(value) for value in values if value is not None}, reverse=True)


def property_interaction_filter(property_id: int):
    """Interactions about a property: tagged with it, or untagged but belonging
    to a contact linked to it (role or tenant)."""
    linked_contacts = select(ContactProperty.contact_id).where(
        ContactProperty.property_id == property_id
    )
    tenant_contacts = select(Tenant.contact_id).where(
        Tenant.property_id == property_id, Tenant.contact_id.is_not(None)
    )
    return or_(
        Interaction.property_id == property_id,
        (Interaction.property_id.is_(None))
        & (
            Interaction.contact_id.in_(linked_contacts)
            | Interaction.contact_id.in_(tenant_contacts)
        ),
    )


def recent_for_property(
    session: Session,
    property_id: int,
    limit: int = 10,
    *,
    user_id: int | None = None,
    include_calls: bool = True,
) -> list[dict]:
    """Latest interactions about a property, restricted to the user's own
    contacts when ``user_id`` is given. One query."""
    conditions = [property_interaction_filter(property_id)]
    if user_id is not None:
        conditions.append(Contact.user_id == user_id)
    if not include_calls:
        conditions.append(Interaction.kind != "call")
    rows = session.exec(
        select(Interaction, Contact.display_name)
        .join(Contact, Contact.id == Interaction.contact_id)
        .where(*conditions)
        .order_by(Interaction.occurred_at.desc(), Interaction.id.desc())
        .limit(limit)
    ).all()
    return [
        {"interaction": interaction, "contact_name": name} for interaction, name in rows
    ]


def last_contact_info(
    session: Session, contact_ids: list[int], user_id: int
) -> dict[int, datetime]:
    """Most recent interaction date per contact (one grouped query)."""
    if not contact_ids:
        return {}
    rows = session.exec(
        select(Interaction.contact_id, func.max(Interaction.occurred_at))
        .where(
            Interaction.contact_id.in_(contact_ids), _visible_filter(session, user_id)
        )
        .group_by(Interaction.contact_id)
    ).all()
    return {contact_id: moment for contact_id, moment in rows}


def since_default(session: Session, contact_id: int) -> datetime | None:
    """Oldest purchase/lease date of the properties linked to the contact."""
    value = session.exec(
        select(func.min(ContactProperty.start_date)).where(
            ContactProperty.contact_id == contact_id
        )
    ).one()
    if value is None:
        return None
    return datetime(value.year, value.month, value.day) - timedelta(days=0)


def duration_label(seconds: int | None) -> str:
    if not seconds:
        return ""
    minutes, rest = divmod(seconds, 60)
    if minutes and rest:
        return f"{minutes} min {rest} s"
    return f"{minutes} min" if minutes else f"{rest} s"


SOURCE_LABELS = {"manual": "Saisi à la main", "call_import": "Journal d’appels", "gmail": "Gmail"}


def account_emails(accounts) -> dict:
    """{account id: address} plus ``None`` -> the user's first address (fallback
    for e-mails synchronized before the account was recorded on them)."""
    mapping = {account.id: account.username for account in accounts}
    mapping[None] = accounts[0].username if accounts else None
    return mapping


def present(
    interaction: Interaction, gmail_index: int = 0, emails: dict | None = None
) -> dict:
    """Everything a template needs to display one interaction."""
    from app.services.mail_imap import gmail_message_url

    emails = emails or {}
    account_email = emails.get(interaction.mail_account_id) or emails.get(None)

    return {
        "id": interaction.id,
        "contact_id": interaction.contact_id,
        "kind": interaction.kind,
        "icon": KIND_ICONS.get(interaction.kind, "note"),
        "kind_label": KIND_LABELS.get(interaction.kind, interaction.kind),
        "direction": interaction.direction,
        "direction_label": DIRECTION_LABELS.get(interaction.direction, ""),
        "when": utc_to_local(interaction.occurred_at).strftime("%d/%m/%Y %H:%M"),
        "when_input": utc_to_local(interaction.occurred_at).strftime("%Y-%m-%dT%H:%M"),
        "duration": duration_label(interaction.duration_seconds),
        "duration_minutes": (interaction.duration_seconds or 0) // 60,
        "subject": interaction.subject,
        "summary": interaction.summary,
        "source": interaction.source,
        "source_label": SOURCE_LABELS.get(interaction.source, interaction.source),
        "property_id": interaction.property_id,
        "has_attachments": interaction.has_attachments,
        "gmail_url": gmail_message_url(
            interaction.external_id, interaction.thread_ref, account_email, gmail_index
        )
        if interaction.source == "gmail"
        else None,
        "editable": interaction.source == "manual",
        "mail_account_id": interaction.mail_account_id,
        "message_id": interaction.external_id if interaction.source == "gmail" else None,
    }
