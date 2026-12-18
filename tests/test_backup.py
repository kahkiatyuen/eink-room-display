from datetime import datetime, timedelta, timezone

from app import backup
from app.config import get_settings
from app.models import Booking, Device, Room


def _seed(db):
    room = Room(name="Orchid", slug="orchid", source_config={"x": 1})
    db.add(room)
    db.commit()
    start = datetime(2027, 1, 5, 9, 0, tzinfo=timezone.utc)
    db.add(Booking(room_id=room.id, title="Standup", start=start, end=start + timedelta(hours=1)))
    db.add(Device(mac="AA:BB:CC:DD:EE:01", api_key="k", friendly_id="ABCDEF", room_id=room.id))
    db.commit()
    return room


def test_backup_and_restore_roundtrip(db, settings):
    _seed(db)
    f = backup.create_backup(db, settings)
    db.query(Booking).delete()
    db.add(Room(name="Temp", slug="temp", source_config={}))
    db.commit()

    with open(backup.backup_path(settings, f.name), "rb") as fh:
        counts = backup.restore(db, settings, backup.read_backup(fh.read()))
    db.expire_all()
    assert counts["rooms"] == 1 and counts["bookings"] == 1 and counts["devices"] == 1
    assert [r.slug for r in db.query(Room).all()] == ["orchid"]
    b = db.query(Booking).one()
    assert b.start.hour == 9 and b.start.tzinfo is not None
    assert any(x.kind == "pre-restore" for x in backup.list_backups(settings))


def test_rejects_other_files(settings):
    import pytest
    with pytest.raises(backup.BackupError):
        backup.read_backup(b"hello")
    with pytest.raises(backup.BackupError):
        backup.backup_path(settings, "../etc/passwd")


def test_is_due(settings):
    tz = settings.tz
    wed = datetime(2026, 12, 16, 3, 0, tzinfo=tz)
    daily = {"frequency": "daily", "hour": 2, "keep": 7}
    assert backup.is_due(daily, None, wed)
    assert not backup.is_due(daily, wed.replace(hour=2, minute=5), wed)
    assert backup.is_due(daily, wed - timedelta(days=1), wed)
    weekly = {**daily, "frequency": "weekly"}
    assert not backup.is_due(weekly, datetime(2026, 12, 14, 2, 1, tzinfo=tz), wed)  # ran Monday
    monthly = {**daily, "frequency": "monthly"}
    assert not backup.is_due(monthly, datetime(2026, 12, 1, 2, 1, tzinfo=tz), wed)
    assert backup.is_due(monthly, datetime(2026, 11, 30, 2, 1, tzinfo=tz), wed)
    assert not backup.is_due({**daily, "frequency": "off"}, None, wed)


def test_prune_keeps_newest_scheduled(db, settings, monkeypatch):
    import os
    d = backup.backup_dir(settings)
    for n in os.listdir(d):
        os.remove(os.path.join(d, n))
    for i in range(5):
        open(os.path.join(d, f"backup-2026120{i + 1}-020000-auto.json.gz"), "wb").close()
    open(os.path.join(d, "backup-20261201-090000-manual.json.gz"), "wb").close()
    assert backup.prune(settings, 2) == 3
    names = [f.name for f in backup.list_backups(settings)]
    assert "backup-20261205-020000-auto.json.gz" in names and len(names) == 3


def test_backup_admin_page(admin, db):
    _seed(db)
    assert admin.post("/admin/backups/schedule", data={"frequency": "weekly", "hour": "3", "keep": "8"}).status_code == 200
    page = admin.get("/admin/backups").text
    assert 'value="weekly" selected' in page
    r = admin.post("/admin/backups/now")
    assert "created" in r.text
    name = next(f.name for f in backup.list_backups(get_settings()) if f.kind == "manual")
    dl = admin.get(f"/admin/backups/{name}")
    assert dl.status_code == 200
    r = admin.post("/admin/backups/upload-restore", files={"file": (name, dl.content, "application/gzip")})
    assert "Restored 1 rooms" in r.text
