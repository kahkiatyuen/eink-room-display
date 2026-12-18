"""Pull external calendars into the bookings table on a timer."""

import logging
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Booking, Room
from app.sources.base import SourceError
from app.sources.registry import get_source

log = logging.getLogger(__name__)

SYNC_DAYS_AHEAD = 7


def sync_room(db: Session, room: Room, settings: Settings) -> int:
    source = get_source(room.source_type, settings)
    if source is None:
        return 0
    tz = settings.tz
    start = datetime.combine(datetime.now(tz).date(), time.min, tzinfo=tz)
    end = start + timedelta(days=SYNC_DAYS_AHEAD)
    try:
        events = source.fetch(room, start, end)
    except SourceError as exc:
        room.sync_error = str(exc)
        db.commit()
        log.warning("Sync failed for room %s: %s", room.slug, exc)
        return 0

    db.execute(delete(Booking).where(Booking.room_id == room.id, Booking.origin == "sync"))
    for ev in events:
        db.add(
            Booking(
                room_id=room.id, title=ev.title, organizer=ev.organizer, start=ev.start, end=ev.end,
                origin="sync", external_id=ev.external_id,
            )
        )
    room.last_synced_at = datetime.now(timezone.utc)
    room.sync_error = None
    db.commit()
    return len(events)


def sync_all(session_factory, settings: Settings) -> None:
    with session_factory() as db:
        rooms = list(db.scalars(select(Room).where(Room.source_type != "builtin")))
        for room in rooms:
            try:
                sync_room(db, room, settings)
            except Exception:  # keep syncing other rooms
                db.rollback()
                log.exception("Unexpected error syncing room %s", room.slug)
