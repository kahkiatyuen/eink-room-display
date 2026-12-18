from datetime import datetime, timedelta

from app.models import Booking, Device, Room


def test_admin_requires_login(client):
    r = client.get("/admin", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/admin/login")


def test_wrong_password(client):
    r = client.post("/admin/login", data={"username": "admin", "password": "x"})
    assert r.status_code == 401


def test_room_crud_and_pairing(admin, db):
    r = admin.post("/admin/rooms/new", data={"name": "Orchid Room", "location": "L3", "source_type": "builtin",
                                             "booking_enabled": "on"}, follow_redirects=False)
    assert r.status_code == 303
    room = db.query(Room).one()
    assert room.slug == "orchid-room"
    assert admin.get(f"/admin/rooms/{room.id}").status_code == 200
    assert admin.get(f"/admin/rooms/{room.id}/preview.png").headers["content-type"] == "image/png"

    admin.get("/api/setup", headers={"ID": "11:22:33:44:55:66"})
    code = db.query(Device).one().friendly_id
    admin.post("/admin/pair", data={"code": code.lower(), "room_id": room.id})
    db.expire_all()
    assert db.query(Device).one().room_id == room.id
    assert admin.get("/admin").status_code == 200
    dev = db.query(Device).one()
    assert admin.get(f"/admin/devices/{dev.id}").status_code == 200


def test_source_fields_partial(admin):
    r = admin.get("/admin/rooms/source-fields?source_type=ical")
    assert 'name="cfg_url"' in r.text


def test_room_import_upload(admin, db):
    admin.post("/admin/rooms/new", data={"name": "Lab", "source_type": "builtin"})
    room = db.query(Room).one()
    csv = b"date,start,end,title\n2027-01-05,09:00,10:00,Physics\n"
    r = admin.post(f"/admin/rooms/{room.id}/import", files={"file": ("t.csv", csv, "text/csv")})
    assert r.status_code == 200 and "Imported 1 bookings" in r.text


def test_qr_booking_and_clash(client, db, settings):
    room = Room(name="Orchid", slug="orchid", source_config={}, booking_enabled=True, source_type="builtin")
    db.add(room)
    db.commit()
    tomorrow = (datetime.now(settings.tz) + timedelta(days=1)).date().isoformat()
    form = {"day": tomorrow, "start": "10:00", "minutes": "60", "name": "Alex", "title": "1:1"}
    r = client.post("/book/orchid", data=form, follow_redirects=False)
    assert r.status_code == 303
    r = client.post("/book/orchid", data={**form, "start": "10:30"})
    assert r.status_code == 409
    assert db.query(Booking).count() == 1
    assert "1:1" in client.get(f"/book/orchid?day={tomorrow}").text


def test_booking_refused_for_external_calendar(client, db, settings):
    db.add(Room(name="Board", slug="board", source_config={"url": "x"}, source_type="ical"))
    db.commit()
    tomorrow = (datetime.now(settings.tz) + timedelta(days=1)).date().isoformat()
    r = client.post("/book/board", data={"day": tomorrow, "start": "10:00", "minutes": "30", "name": "A"})
    assert r.status_code == 400


def test_logo_served_and_shown_on_login(client):
    r = client.get("/brand/logo")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert 'src="/brand/logo"' in client.get("/admin/login").text
