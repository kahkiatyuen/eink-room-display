from app.config import Settings
from app.sources.base import CalendarSource
from app.sources.ical_feed import ICalFeedSource
from app.sources.pending import NotYetAvailableSource

BUILTIN = "builtin"

SOURCE_LABELS: dict[str, str] = {
    BUILTIN: "Built-in scheduler (booking page, CSV or iCal import)",
    "ical": "iCal feed (URL)",
    "m365_room": "Microsoft 365 room mailbox (coming next)",
    "m365_calendar": "Microsoft 365 calendar (coming next)",
    "google": "Google Calendar (coming next)",
}

SOURCE_FIELDS: dict[str, list[tuple[str, str, str]]] = {
    BUILTIN: [],
    "ical": ICalFeedSource.fields,
    "m365_room": [("mailbox", "Room mailbox address", "e.g. room-orchid@company.com")],
    "m365_calendar": [("calendar", "Calendar owner address", "The user or shared mailbox")],
    "google": [("calendar_id", "Calendar ID", "e.g. c_abc123@resource.calendar.google.com")],
}


def get_source(source_type: str, settings: Settings) -> CalendarSource | None:
    """Return the connector for a room, or None for the built-in scheduler."""
    if source_type == BUILTIN:
        return None
    if source_type == "ical":
        return ICalFeedSource(settings.tz)
    if source_type in SOURCE_LABELS:
        return NotYetAvailableSource(SOURCE_LABELS[source_type], SOURCE_FIELDS[source_type])
    raise ValueError(f"Unknown source type: {source_type}")
