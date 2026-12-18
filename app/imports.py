"""Import timetables into the built-in scheduler from CSV or an iCal file."""

import csv
import io
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Booking, Room
from app.sources.base import Event
from app.sources.ical_feed import parse_ics

WEEKDAYS = {
    "mon": 0, "monday": 0, "tue": 1, "tues": 1, "tuesday": 1, "wed": 2, "wednesday": 2,
    "thu": 3, "thur": 3, "thurs": 3, "thursday": 3, "fri": 4, "friday": 4,
    "sat": 5, "saturday": 5, "sun": 6, "sunday": 6,
}

CSV_HELP = """Columns (header row required): room, date or day, start, end, title, organizer, from, until.
- room: the room's name or short code. Leave the column out when importing into one room.
- date: a single booking on YYYY-MM-DD. Or day: Mon to Sun, which repeats weekly.
- start, end: 24-hour time such as 08:30.
- from, until: date range for weekly rows (default: today for 13 weeks).
"""


@dataclass
class ImportResult:
    created: int = 0
    errors: list[str] = field(default_factory=list)


def _parse_time(value: str) -> time:
    value = value.strip()
    for fmt in ("%H:%M", "%H%M", "%H:%M:%S", "%I:%M %p", "%I:%M%p"):
        try:
            return datetime.strptime(value, fmt).time()
        except ValueError:
            continue
    raise ValueError(f"bad time '{value}'")


def _parse_date(value: str) -> date:
    value = value.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"bad date '{value}'")


def _find_room(db: Session, key: str) -> Room | None:
    key = key.strip()
    return db.scalar(select(Room).where((Room.slug == key.lower()) | (Room.name == key)))


def import_csv(
    db: Session, data: str, settings: Settings, default_room: Room | None = None, replace: bool = False
) -> ImportResult:
    tz = settings.tz
    result = ImportResult()
    reader = csv.DictReader(io.StringIO(data.lstrip("﻿")))
    if not reader.fieldnames:
        result.errors.append("The file is empty")
        return result
    reader.fieldnames = [f.strip().lower() for f in reader.fieldnames]

    rows: list[tuple[Room, Event]] = []
    today = datetime.now(tz).date()
    for lineno, row in enumerate(reader, start=2):
        row = {k: (v or "").strip() for k, v in row.items() if k}
        if not any(row.values()):
            continue
        try:
            room = _find_room(db, row["room"]) if row.get("room") else default_room
            if room is None:
                raise ValueError(f"unknown room '{row.get('room', '')}'")
            start_t, end_t = _parse_time(row["start"]), _parse_time(row["end"])
            if end_t <= start_t:
                raise ValueError("end is not after start")
            if row.get("date"):
                days = [_parse_date(row["date"])]
            elif row.get("day"):
                wd = WEEKDAYS.get(row["day"].lower())
                if wd is None:
                    raise ValueError(f"bad day '{row['day']}'")
                first = _parse_date(row["from"]) if row.get("from") else today
                last = _parse_date(row["until"]) if row.get("until") else first + timedelta(weeks=13)
                d = first + timedelta(days=(wd - first.weekday()) % 7)
                days = []
                while d <= last:
                    days.append(d)
                    d += timedelta(weeks=1)
            else:
                raise ValueError("needs a date or a day column")
        except (KeyError, ValueError) as exc:
            msg = f"missing column {exc}" if isinstance(exc, KeyError) else str(exc)
            result.errors.append(f"Line {lineno}: {msg}")
            continue
        for d in days:
            rows.append(
                (
                    room,
                    Event(
                        title=row.get("title", ""),
                        organizer=row.get("organizer", ""),
                        start=datetime.combine(d, start_t, tzinfo=tz),
                        end=datetime.combine(d, end_t, tzinfo=tz),
                    ),
                )
            )

    if result.errors:
        return result  # all or nothing, so a half-imported timetable never goes live

    if replace:
        for room_id in {r.id for r, _ in rows}:
            db.execute(delete(Booking).where(Booking.room_id == room_id, Booking.origin == "import"))
    for room, ev in rows:
        db.add(Booking(room_id=room.id, title=ev.title, organizer=ev.organizer, start=ev.start, end=ev.end, origin="import"))
    db.commit()
    result.created = len(rows)
    return result


def import_ics(db: Session, room: Room, data: bytes, settings: Settings, replace: bool = False) -> ImportResult:
    tz = settings.tz
    now = datetime.now(tz)
    start = datetime.combine(now.date(), time.min, tzinfo=tz)
    events = parse_ics(data, start, start + timedelta(days=366), tz)
    if replace:
        db.execute(delete(Booking).where(Booking.room_id == room.id, Booking.origin == "import"))
    for ev in events:
        db.add(
            Booking(
                room_id=room.id, title=ev.title, organizer=ev.organizer, start=ev.start, end=ev.end,
                origin="import", external_id=ev.external_id,
            )
        )
    db.commit()
    return ImportResult(created=len(events))
