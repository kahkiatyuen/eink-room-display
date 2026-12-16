"""Microsoft 365 and Google connectors. These land in the next pull request."""

from datetime import datetime

from app.models import Room
from app.sources.base import Event, SourceError


class NotYetAvailableSource:
    def __init__(self, label: str, fields: list[tuple[str, str, str]]):
        self.label = label
        self.fields = fields

    def fetch(self, room: Room, start: datetime, end: datetime) -> list[Event]:
        raise SourceError(f"{self.label} is not available yet in this version")
