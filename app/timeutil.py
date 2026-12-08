"""Time helpers. The database stores naive UTC datetimes (SQLite has no time zones)."""

from datetime import UTC, datetime


def utcnow() -> datetime:
    """The current time as a naive UTC datetime (replaces the deprecated datetime.utcnow())."""
    return datetime.now(UTC).replace(tzinfo=None)
