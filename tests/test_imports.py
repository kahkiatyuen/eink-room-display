from datetime import datetime, timedelta

from app.imports import import_csv, import_ics
from app.models import Booking, Room

ICS = b"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test//EN
BEGIN:VEVENT
UID:abc
DTSTART;TZID=Asia/Singapore:{d}T090000
DTEND;TZID=Asia/Singapore:{d}T100000
RRULE:FREQ=WEEKLY;COUNT=3
SUMMARY:Maths 3A
ORGANIZER;CN=Ms Tan:mailto:tan@example.com
END:VEVENT
BEGIN:VEVENT
UID:cancelled
DTSTART;TZID=Asia/Singapore:{d}T110000
DTEND;TZID=Asia/Singapore:{d}T120000
STATUS:CANCELLED
SUMMARY:Gone
END:VEVENT
END:VCALENDAR
"""


def _rooms(db):
    a = Room(name="Lab 1", slug="lab-1", source_config={})
    b = Room(name="Lab 2", slug="lab-2", source_config={})
    db.add_all([a, b])
    db.commit()
    return a, b


def test_csv_dated_and_weekly(db, settings):
    a, b = _rooms(db)
    csv = "room,date,day,start,end,title,organizer,from,until\n" \
          "lab-1,2027-01-05,,09:00,10:00,Physics,Mr Lim,,\n" \
          "Lab 2,,Mon,13:00,14:30,Chemistry,,2027-01-04,2027-01-25\n"
    res = import_csv(db, csv, settings)
    assert res.errors == [] and res.created == 1 + 4
    assert db.query(Booking).filter_by(room_id=b.id).count() == 4


def test_csv_errors_import_nothing(db, settings):
    _rooms(db)
    csv = "room,date,start,end,title\nlab-1,2027-01-05,09:00,10:00,ok\nnowhere,2027-01-05,09:00,10:00,bad\n"
    res = import_csv(db, csv, settings)
    assert res.created == 0 and "Line 3" in res.errors[0]
    assert db.query(Booking).count() == 0


def test_csv_replace(db, settings):
    a, _ = _rooms(db)
    csv = "date,start,end,title\n2027-01-05,09:00,10:00,One\n"
    import_csv(db, csv, settings, default_room=a)
    import_csv(db, csv.replace("One", "Two"), settings, default_room=a, replace=True)
    assert [b.title for b in db.query(Booking).all()] == ["Two"]


def test_ics_recurring_and_cancelled(db, settings):
    a, _ = _rooms(db)
    d = (datetime.now(settings.tz) + timedelta(days=1)).strftime("%Y%m%d")
    res = import_ics(db, a, ICS.replace(b"{d}", d.encode()), settings)
    assert res.created == 3
    b = db.query(Booking).first()
    assert b.title == "Maths 3A" and b.organizer == "Ms Tan"
