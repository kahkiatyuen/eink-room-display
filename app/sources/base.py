"""One interface for every kind of room calendar.

The renderer and the device API only ever read the `bookings` table. A connector's job
is to fill that table for one room, so adding a new calendar kind never touches screens.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app.models import Room


@dataclass
class Event:
    title: str
    start: datetime  # aware
    end: datetime  # aware
    organizer: str = ""
    external_id: str | None = None


class SourceError(Exception):
    """A connector could not fetch events. The message is shown on the admin page."""


class CalendarSource(Protocol):
    #: Short label used on the admin page.
    label: str
    #: Settings the admin fills in for this kind of source: (key, label, help text).
    fields: list[tuple[str, str, str]]

    def fetch(self, room: Room, start: datetime, end: datetime) -> list[Event]: ...
