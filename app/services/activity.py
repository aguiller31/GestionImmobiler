"""Activity log: what users did on a property, shown on the property timeline."""

from datetime import datetime, timezone

from sqlmodel import Session

from app.models import ActivityLog

ACTION_ICONS = {
    "document_upload": "📄",
    "document_edit": "✏️",
    "document_move": "📁",
    "document_delete": "🗑️",
    "photo_upload": "🖼️",
    "photo_edit": "🖼️",
    "photo_move": "↪️",
    "photo_delete": "🗑️",
    "tenant_add": "🔑",
    "tenant_edit": "🔑",
    "tenant_delete": "🔑",
    "key_info": "ℹ️",
    "property_edit": "🏠",
    "event": "📅",
    "rent_payment": "💶",
}


def log_activity(
    session: Session,
    property_id: int,
    user_id: int | None,
    action: str,
    label: str,
    target_type: str | None = None,
    target_id: int | None = None,
    *,
    commit: bool = True,
) -> ActivityLog:
    """Record one action. Called by route handlers after the change succeeded, so
    a failed operation never leaves a misleading entry."""
    entry = ActivityLog(
        property_id=property_id,
        user_id=user_id,
        occurred_at=datetime.now(timezone.utc).replace(tzinfo=None),
        action=action[:32],
        label=(label or "").strip()[:300] or action,
        target_type=target_type,
        target_id=target_id,
    )
    session.add(entry)
    if commit:
        session.commit()
    return entry
