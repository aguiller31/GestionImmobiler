"""Unified, chronological timeline of a property.

Merges three sources, newest first:
- the activity log (what users did: uploads, edits, moves, deletions…),
- interactions with the user's own contacts about the property (e-mails,
  notes, visits…; calls only when the user configured a calls folder),
- dated property events (works, notices, assemblies…).

Each source is read with one bounded query, so the cost is constant whatever
the size of the history (3 queries + 1 for user names).
"""

from datetime import datetime, time

from sqlmodel import Session, select

from app.models import ActivityLog, Contact, Event, Interaction, User
from app.services.activity import ACTION_ICONS
from app.services.interactions import (
    DIRECTION_LABELS,
    KIND_ICONS,
    KIND_LABELS,
    property_interaction_filter,
    utc_to_local,
)

PAGE_SIZE = 50
MAX_LIMIT = 500

FILTERS = {
    "": "Tout",
    "activity": "Actions",
    "email": "E-mails",
    "call": "Appels",
    "note": "Notes & autres échanges",
    "event": "Événements",
}

EVENT_KIND_LABELS = {
    "works": "Travaux",
    "notice": "Préavis",
    "assembly": "Assemblée générale",
    "inspection": "Visite / contrôle",
    "other": "Événement",
}


def timeline_filters(calls_enabled: bool) -> dict[str, str]:
    return {key: label for key, label in FILTERS.items() if calls_enabled or key != "call"}


def _activity_url(property_id: int, entry: ActivityLog) -> str | None:
    if entry.target_id is None or entry.action.endswith("_delete"):
        return None
    if entry.target_type == "document":
        return f"/properties/{property_id}/documents/{entry.target_id}/download"
    if entry.target_type == "photo":
        return f"/properties/{property_id}/photos"
    return None


def property_timeline(
    session: Session,
    property_id: int,
    user_id: int,
    *,
    include_calls: bool,
    kind: str = "",
    limit: int = PAGE_SIZE,
    emails: dict | None = None,
    gmail_index: int = 0,
) -> dict:
    """Return ``{"items": [...], "has_more": bool, "limit": int}``.

    ``limit`` grows by pages ("Voir plus"); each source fetches ``limit + 1``
    rows so we know whether older entries remain.
    """
    from app.services.mail_imap import gmail_message_url

    limit = max(1, min(int(limit or PAGE_SIZE), MAX_LIMIT))
    if kind not in FILTERS or (kind == "call" and not include_calls):
        kind = ""
    fetch = limit + 1
    entries: list[tuple[datetime, int, dict]] = []

    if kind in ("", "activity"):
        rows = session.exec(
            select(ActivityLog, User.name)
            .join(User, User.id == ActivityLog.user_id, isouter=True)
            .where(ActivityLog.property_id == property_id)
            .order_by(ActivityLog.occurred_at.desc(), ActivityLog.id.desc())
            .limit(fetch)
        ).all()
        for entry, user_name in rows:
            local = utc_to_local(entry.occurred_at)
            entries.append((local, 0, {
                "source": "activity",
                "icon": ACTION_ICONS.get(entry.action, "info"),
                "when": local.strftime("%d/%m/%Y %H:%M"),
                "title": entry.label,
                "detail": None,
                "actor": user_name,
                "url": _activity_url(property_id, entry),
                "external": False,
            }))

    if kind in ("", "email", "call", "note"):
        conditions = [property_interaction_filter(property_id), Contact.user_id == user_id]
        if kind == "email":
            conditions.append(Interaction.kind == "email")
        elif kind == "call":
            conditions.append(Interaction.kind == "call")
        elif kind == "note":
            conditions.append(Interaction.kind.not_in(("email", "call")))
        elif not include_calls:
            conditions.append(Interaction.kind != "call")
        rows = session.exec(
            select(Interaction, Contact.display_name)
            .join(Contact, Contact.id == Interaction.contact_id)
            .where(*conditions)
            .order_by(Interaction.occurred_at.desc(), Interaction.id.desc())
            .limit(fetch)
        ).all()
        emails = emails or {}
        for interaction, contact_name in rows:
            local = utc_to_local(interaction.occurred_at)
            label = KIND_LABELS.get(interaction.kind, interaction.kind)
            direction = DIRECTION_LABELS.get(interaction.direction, "")
            gmail_url = None
            if interaction.source == "gmail":
                account = emails.get(interaction.mail_account_id) or emails.get(None)
                gmail_url = gmail_message_url(
                    interaction.external_id, interaction.thread_ref, account, gmail_index
                )
            entries.append((local, 1, {
                "source": interaction.kind,
                "icon": KIND_ICONS.get(interaction.kind, "note"),
                "when": local.strftime("%d/%m/%Y %H:%M"),
                "title": f"{label}{' ' + direction.lower() if direction else ''} — {contact_name}",
                "detail": interaction.subject or interaction.summary,
                "actor": None,
                "url": gmail_url or f"/contacts/{interaction.contact_id}",
                "external": bool(gmail_url),
            }))

    if kind in ("", "event"):
        events = session.exec(
            select(Event)
            .where(Event.property_id == property_id)
            .order_by(Event.date.desc(), Event.id.desc())
            .limit(fetch)
        ).all()
        for event in events:
            moment = datetime.combine(event.date, time.min)
            kind_value = getattr(event.kind, "value", event.kind)
            entries.append((moment, 2, {
                "source": "event",
                "icon": ACTION_ICONS["event"],
                "when": event.date.strftime("%d/%m/%Y"),
                "title": f"{EVENT_KIND_LABELS.get(kind_value, 'Événement')} : {event.title}",
                "detail": event.description,
                "actor": None,
                "url": None,
                "external": False,
            }))

    entries.sort(key=lambda item: (item[0], -item[1]), reverse=True)
    return {
        "items": [item for _, _, item in entries[:limit]],
        "has_more": len(entries) > limit,
        "limit": limit,
        "kind": kind,
    }
