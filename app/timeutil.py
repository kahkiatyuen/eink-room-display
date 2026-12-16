from datetime import datetime, timezone


def as_utc(dt: datetime) -> datetime:
    """Return an aware UTC datetime. SQLite hands back naive values, which are stored as UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)
