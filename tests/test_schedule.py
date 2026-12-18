from datetime import datetime, timedelta

from app.models import Booking, Room
from app.schedule import room_state, seconds_until_next_wake


def _room(db):
    room = Room(name="Orchid", slug="orchid", source_config={})
    db.add(room)
    db.commit()
    return room


def test_state_busy_and_free(db, settings):
    tz = settings.tz
    room = _room(db)
    base = datetime(2026, 12, 16, 0, 0, tzinfo=tz)  # a Wednesday
    db.add(Booking(room_id=room.id, title="Standup", start=base.replace(hour=9), end=base.replace(hour=10)))
    db.add(Booking(room_id=room.id, title="Review", start=base.replace(hour=14), end=base.replace(hour=15)))
    db.commit()

    s = room_state(db, room, base.replace(hour=9, minute=30), settings)
    assert s.busy and s.current.title == "Standup" and s.next.title == "Review"

    s = room_state(db, room, base.replace(hour=11), settings)
    assert not s.busy and s.free_until.hour == 14

    s = room_state(db, room, base.replace(hour=16), settings)
    assert not s.busy and s.free_until is None and len(s.today) == 2


def test_wake_at_next_boundary(db, settings):
    tz = settings.tz
    room = _room(db)
    now = datetime(2026, 12, 16, 9, 50, tzinfo=tz)
    db.add(Booking(room_id=room.id, title="x", start=now + timedelta(minutes=5), end=now + timedelta(minutes=35)))
    db.commit()
    secs = seconds_until_next_wake(db, room, now, settings)
    assert 5 * 60 <= secs <= 5 * 60 + 30


def test_wake_capped_by_safety_interval(db, settings):
    room = _room(db)
    now = datetime(2026, 12, 16, 9, 0, tzinfo=settings.tz)
    secs = seconds_until_next_wake(db, room, now, settings)
    assert secs <= settings.max_sleep_seconds + 60


def test_sleeps_over_weekend(db, settings):
    room = _room(db)
    friday_evening = datetime(2026, 12, 18, 21, 0, tzinfo=settings.tz)
    secs = seconds_until_next_wake(db, room, friday_evening, settings)
    wake = friday_evening + timedelta(seconds=secs)
    assert wake.weekday() == 0 and wake.hour == settings.day_start_hour


def test_overnight_booking_edge_wakes_device(db, settings):
    room = _room(db)
    night = datetime(2026, 12, 16, 22, 0, tzinfo=settings.tz)
    db.add(Booking(room_id=room.id, title="Early", start=night + timedelta(hours=8), end=night + timedelta(hours=9)))
    db.commit()
    secs = seconds_until_next_wake(db, room, night, settings)
    wake = night + timedelta(seconds=secs)
    assert wake.hour == 6 or (wake.hour == 7 and wake.minute == 0)
