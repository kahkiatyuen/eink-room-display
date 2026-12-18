"""Pull bookings from any iCal (.ics) URL.

Works with a published Google or Outlook calendar address, school timetable systems,
and most booking tools.
"""

from datetime import date, datetime, time

import httpx
import icalendar
import recurring_ical_events

from app.models import Room
from app.sources.base import Event, SourceError


def parse_ics(data: bytes | str, start: datetime, end: datetime, tz) -> list[Event]:
    try:
        cal = icalendar.Calendar.from_ical(data)
    except ValueError as exc:
        raise SourceError(f"Not a valid iCal file: {exc}") from exc

    events: list[Event] = []
    for comp in recurring_ical_events.of(cal).between(start, end):
        if str(comp.get("STATUS", "")).upper() == "CANCELLED":
            continue
        transp = str(comp.get("TRANSP", "OPAQUE")).upper()
        if transp == "TRANSPARENT":
            continue
        s = comp.decoded("DTSTART")
        e = comp.decoded("DTEND") if comp.get("DTEND") else None
        if e is None and comp.get("DURATION"):
            e = s + comp.decoded("DURATION")
        s, e = _aware(s, tz), _aware(e or s, tz)
        if e <= s:
            continue
        organizer = ""
        if comp.get("ORGANIZER") is not None:
            org = comp.get("ORGANIZER")
            organizer = org.params.get("CN", "") or str(org).removeprefix("mailto:")
        uid = str(comp.get("UID", "")) or None
        if uid:
            uid = f"{uid}@{s.isoformat()}"
        events.append(
            Event(
                title=str(comp.get("SUMMARY", "")).strip() or "Booked",
                start=s,
                end=e,
                organizer=str(organizer),
                external_id=uid,
            )
        )
    return events


def _aware(value, tz) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=tz)
    if isinstance(value, date):  # all-day event
        return datetime.combine(value, time.min, tzinfo=tz)
    raise SourceError(f"Unsupported date value: {value!r}")


class ICalFeedSource:
    label = "iCal feed (URL)"
    fields = [
        ("url", "iCal URL", "An https:// or webcal:// address that returns an .ics file"),
    ]

    def __init__(self, tz):
        self.tz = tz

    def fetch(self, room: Room, start: datetime, end: datetime) -> list[Event]:
        url = (room.source_config or {}).get("url", "").strip()
        if not url:
            raise SourceError("No iCal URL set for this room")
        if url.startswith("webcal://"):
            url = "https://" + url.removeprefix("webcal://")
        try:
            resp = httpx.get(url, timeout=20, follow_redirects=True)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise SourceError(f"Could not download the iCal feed: {exc}") from exc
        return parse_ics(resp.content, start, end, self.tz)
