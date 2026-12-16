"""What a room's screen should show right now, and when the device should wake next."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Booking, Room
from app.timeutil import as_utc

# Wake this long after a booking boundary, so the screen has already flipped when people look.
BOUNDARY_GRACE = timedelta(seconds=20)


@dataclass
class Slot:
    title: str
    organizer: str
    start: datetime  # local time
    end: datetime  # local time


@dataclass
class RoomState:
    room_name: str
    location: str
    now: datetime  # local time
    current: Slot | None
    next: Slot | None
    today: list[Slot] = field(default_factory=list)
    free_until: datetime | None = None  # local time; None means free for the rest of the day

    @property
    def busy(self) -> bool:
        return self.current is not None


def _to_slot(b: Booking, settings: Settings) -> Slot:
    tz = settings.tz
    return Slot(
        title=b.title or "Booked",
        organizer=b.organizer or "",
        start=as_utc(b.start).astimezone(tz),
        end=as_utc(b.end).astimezone(tz),
    )


def bookings_between(db: Session, room_id: int, start: datetime, end: datetime) -> list[Booking]:
    stmt = (
        select(Booking)
        .where(Booking.room_id == room_id, Booking.end > start, Booking.start < end)
        .order_by(Booking.start)
    )
    return list(db.scalars(stmt))


def room_state(db: Session, room: Room, now: datetime, settings: Settings) -> RoomState:
    tz = settings.tz
    local_now = now.astimezone(tz)
    day_start = datetime.combine(local_now.date(), time.min, tzinfo=tz)
    day_end = day_start + timedelta(days=1)

    today = [_to_slot(b, settings) for b in bookings_between(db, room.id, day_start, day_end)]
    current = next((s for s in today if s.start <= local_now < s.end), None)
    upcoming = [s for s in today if s.start > local_now]
    nxt = upcoming[0] if upcoming else None

    free_until = None
    if current is None and nxt is not None:
        free_until = nxt.start

    return RoomState(
        room_name=room.name,
        location=room.location,
        now=local_now,
        current=current,
        next=nxt,
        today=today,
        free_until=free_until,
    )


def _is_working_time(local: datetime, settings: Settings) -> bool:
    return (
        local.weekday() in settings.working_day_set
        and settings.day_start_hour <= local.hour < settings.day_end_hour
    )


def _next_working_start(local: datetime, settings: Settings) -> datetime:
    """The next moment working hours begin, strictly after `local`."""
    tz = settings.tz
    day = local.date()
    for offset in range(0, 15):
        d = day + timedelta(days=offset)
        start = datetime.combine(d, time(settings.day_start_hour), tzinfo=tz)
        if d.weekday() in settings.working_day_set and start > local:
            return start
    # No working days configured: fall back to a daily check.
    return local + timedelta(days=1)


def seconds_until_next_wake(db: Session, room: Room | None, now: datetime, settings: Settings) -> int:
    """Event-driven wake: next booking boundary, capped by the safety interval.

    Outside working hours the device sleeps until the next working day starts, unless a
    booking starts or ends before then.
    """
    tz = settings.tz
    local_now = now.astimezone(tz)

    if not _is_working_time(local_now, settings):
        wake_at = _next_working_start(local_now, settings)
        if room is not None:
            for b in bookings_between(db, room.id, local_now, wake_at):
                for edge in (as_utc(b.start), as_utc(b.end)):
                    if local_now < edge < wake_at:
                        wake_at = edge
        return max(settings.min_sleep_seconds, int((wake_at - local_now + BOUNDARY_GRACE).total_seconds()))

    cap = local_now + timedelta(seconds=settings.max_sleep_seconds)
    day_end = datetime.combine(local_now.date(), time(settings.day_end_hour), tzinfo=tz)
    wake_at = min(cap, day_end)
    if room is not None:
        for b in bookings_between(db, room.id, local_now, wake_at):
            for edge in (as_utc(b.start), as_utc(b.end)):
                if local_now < edge < wake_at:
                    wake_at = edge
    secs = int((wake_at - local_now + BOUNDARY_GRACE).total_seconds())
    return max(settings.min_sleep_seconds, min(secs, settings.max_sleep_seconds + 60))
