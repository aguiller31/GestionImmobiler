"""Activity log: what users did on a property, shown on the property timeline."""

from datetime import datetime, timezone

from sqlmodel import Session

from app.models import ActivityLog

# Names of SVG icons (app/static/icons.svg), rendered by partials/icons.html.
ACTION_ICONS = {
    "document_upload": "upload",
    "document_edit": "edit",
    "document_move": "folder",
    "document_delete": "trash",
    "photo_upload": "image",
    "photo_edit": "edit",
    "photo_move": "move",
    "photo_delete": "trash",
    "tenant_add": "key",
    "tenant_edit": "key",
    "tenant_delete": "key",
    "key_info": "info",
    "property_edit": "home",
    "event": "calendar",
    "rent_payment": "euro",
    "rent_revision": "euro",
    "charge_settlement": "receipt",
    "property_merge": "move",
    "expense_add": "receipt",
    "expense_delete": "trash",
    "task_add": "check",
    "task_done": "check",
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
        from app.services.api import dispatch

        dispatch(session, entry)
    return entry
