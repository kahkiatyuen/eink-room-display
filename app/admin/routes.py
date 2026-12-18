import re
from datetime import datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import backup
from app.auth import check_credentials, require_admin
from app.config import Settings, get_settings
from app.db import get_db
from app.imports import CSV_HELP, import_csv, import_ics
from app.models import Booking, Device, DeviceLog, Room
from app.render.screen import render_room, to_png
from app.schedule import bookings_between, room_state
from app.sources.base import SourceError
from app.sources.registry import SOURCE_FIELDS, SOURCE_LABELS
from app.sync import sync_room
from app.templating import templates
from app.timeutil import as_utc

router = APIRouter(prefix="/admin")
Admin = Depends(require_admin)


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:80] or "room"


def _offline_after(settings: Settings) -> timedelta:
    return timedelta(seconds=settings.max_sleep_seconds * 3)


# --- sign in -------------------------------------------------------------------------


@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request, next: str = "/admin"):
    return templates.TemplateResponse(request, "admin/login.html", {"next": next, "error": None})


@router.post("/login")
def login(request: Request, username: str = Form(...), password: str = Form(...), next: str = Form("/admin")):
    if not check_credentials(username, password):
        return templates.TemplateResponse(
            request, "admin/login.html", {"next": next, "error": "Wrong username or password"}, status_code=401
        )
    request.session["admin"] = username
    return _redirect(next if next.startswith("/admin") else "/admin")


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return _redirect("/admin/login")


# --- dashboard -----------------------------------------------------------------------


@router.get("", response_class=HTMLResponse)
def dashboard(request: Request, user=Admin, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    rooms = list(db.scalars(select(Room).order_by(Room.name)))
    devices = list(db.scalars(select(Device).order_by(Device.room_id.is_(None).desc(), Device.name, Device.mac)))
    now = datetime.now(timezone.utc)
    states = {r.id: room_state(db, r, now, settings) for r in rooms}
    offline_before = now - _offline_after(settings)
    return templates.TemplateResponse(
        request,
        "admin/dashboard.html",
        {
            "rooms": rooms,
            "devices": devices,
            "states": states,
            "labels": SOURCE_LABELS,
            "offline_before": offline_before,
            "low_battery": settings.low_battery_percent,
            "as_utc": as_utc,
            "message": request.query_params.get("msg"),
        },
    )


@router.post("/pair")
def pair(code: str = Form(...), room_id: int = Form(...), user=Admin, db: Session = Depends(get_db)):
    device = db.scalar(select(Device).where(Device.friendly_id == code.strip().upper()))
    room = db.get(Room, room_id)
    if device is None or room is None:
        return _redirect("/admin?msg=No+screen+with+that+code")
    device.room_id = room.id
    if not device.name:
        device.name = room.name
    db.commit()
    return _redirect(f"/admin?msg=Paired+with+{room.name}.+The+screen+updates+within+a+minute")


# --- rooms ---------------------------------------------------------------------------


def _room_form(request: Request, room: Room | None, error: str | None = None, status_code: int = 200):
    return templates.TemplateResponse(
        request,
        "admin/room_form.html",
        {
            "room": room,
            "labels": SOURCE_LABELS,
            "fields": SOURCE_FIELDS,
            "error": error,
        },
        status_code=status_code,
    )


@router.get("/rooms/new", response_class=HTMLResponse)
def new_room(request: Request, user=Admin):
    return _room_form(request, None)


@router.get("/rooms/source-fields", response_class=HTMLResponse)
def source_fields(request: Request, source_type: str = "builtin", user=Admin):
    """HTMX partial: the settings inputs for the chosen calendar source."""
    return templates.TemplateResponse(
        request,
        "admin/_source_fields.html",
        {"fields": SOURCE_FIELDS.get(source_type, []), "config": {}},
    )


async def _save_room(request: Request, room: Room, db: Session) -> str | None:
    form = await request.form()
    name = str(form.get("name", "")).strip()
    if not name:
        return "Name is required"
    slug = slugify(str(form.get("slug", "")).strip() or name)
    clash = db.scalar(select(Room).where(Room.slug == slug, Room.id != (room.id or 0)))
    if clash:
        return f"Short code '{slug}' is already used by {clash.name}"
    source_type = str(form.get("source_type", "builtin"))
    if source_type not in SOURCE_LABELS:
        return "Unknown calendar source"
    room.name = name
    room.slug = slug
    room.location = str(form.get("location", "")).strip()
    room.source_type = source_type
    room.source_config = {key: str(form.get(f"cfg_{key}", "")).strip() for key, _, _ in SOURCE_FIELDS[source_type]}
    room.booking_enabled = form.get("booking_enabled") == "on"
    return None


@router.post("/rooms/new")
async def create_room(request: Request, user=Admin, db: Session = Depends(get_db)):
    room = Room(source_config={})
    error = await _save_room(request, room, db)
    if error:
        return _room_form(request, room, error, 400)
    db.add(room)
    db.commit()
    return _redirect(f"/admin/rooms/{room.id}")


@router.get("/rooms/{room_id}", response_class=HTMLResponse)
def room_detail(request: Request, room_id: int, user=Admin, db: Session = Depends(get_db),
                settings: Settings = Depends(get_settings)):
    room = db.get(Room, room_id)
    if room is None:
        return _redirect("/admin")
    tz = settings.tz
    start = datetime.combine(datetime.now(tz).date(), time.min, tzinfo=tz)
    bookings = bookings_between(db, room.id, start, start + timedelta(days=14))
    return templates.TemplateResponse(
        request,
        "admin/room.html",
        {
            "room": room,
            "bookings": bookings,
            "labels": SOURCE_LABELS,
            "csv_help": CSV_HELP,
            "message": request.query_params.get("msg"),
            "now_ts": int(datetime.now().timestamp()),
        },
    )


@router.get("/rooms/{room_id}/edit", response_class=HTMLResponse)
def edit_room(request: Request, room_id: int, user=Admin, db: Session = Depends(get_db)):
    room = db.get(Room, room_id)
    if room is None:
        return _redirect("/admin")
    return _room_form(request, room)


@router.post("/rooms/{room_id}/edit")
async def update_room(request: Request, room_id: int, user=Admin, db: Session = Depends(get_db),
                      settings: Settings = Depends(get_settings)):
    room = db.get(Room, room_id)
    if room is None:
        return _redirect("/admin")
    error = await _save_room(request, room, db)
    if error:
        db.rollback()
        return _room_form(request, room, error, 400)
    db.commit()
    if room.source_type != "builtin":
        sync_room(db, room, settings)
    return _redirect(f"/admin/rooms/{room.id}?msg=Saved")


@router.post("/rooms/{room_id}/delete")
def delete_room(room_id: int, user=Admin, db: Session = Depends(get_db)):
    room = db.get(Room, room_id)
    if room is not None:
        db.delete(room)
        db.commit()
    return _redirect("/admin?msg=Room+deleted")


@router.post("/rooms/{room_id}/sync")
def sync_now(room_id: int, user=Admin, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    room = db.get(Room, room_id)
    if room is None:
        return _redirect("/admin")
    n = sync_room(db, room, settings)
    msg = f"Sync+failed:+{room.sync_error}" if room.sync_error else f"Synced+{n}+bookings"
    return _redirect(f"/admin/rooms/{room.id}?msg={msg}")


@router.get("/rooms/{room_id}/preview.png")
def room_preview(room_id: int, width: int = 800, height: int = 480, user=Admin, db: Session = Depends(get_db),
                 settings: Settings = Depends(get_settings)):
    room = db.get(Room, room_id)
    if room is None:
        return Response(status_code=404)
    width, height = max(200, min(width, 2000)), max(200, min(height, 2000))
    state = room_state(db, room, datetime.now(timezone.utc), settings)
    url = f"{settings.base_url.rstrip('/')}/book/{room.slug}" if room.accepts_bookings else None
    data, _ = to_png(render_room(state, width, height, url))
    return Response(data, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.post("/rooms/{room_id}/bookings")
def add_booking(room_id: int, title: str = Form(""), organizer: str = Form(""), day: str = Form(...),
                start: str = Form(...), end: str = Form(...), user=Admin, db: Session = Depends(get_db),
                settings: Settings = Depends(get_settings)):
    room = db.get(Room, room_id)
    if room is None:
        return _redirect("/admin")
    tz = settings.tz
    try:
        d = datetime.strptime(day, "%Y-%m-%d").date()
        s = datetime.combine(d, datetime.strptime(start, "%H:%M").time(), tzinfo=tz)
        e = datetime.combine(d, datetime.strptime(end, "%H:%M").time(), tzinfo=tz)
    except ValueError:
        return _redirect(f"/admin/rooms/{room.id}?msg=Check+the+date+and+times")
    if e <= s:
        return _redirect(f"/admin/rooms/{room.id}?msg=End+must+be+after+start")
    db.add(Booking(room_id=room.id, title=title.strip(), organizer=organizer.strip(), start=s, end=e, origin="local"))
    db.commit()
    return _redirect(f"/admin/rooms/{room.id}?msg=Booking+added")


@router.post("/bookings/{booking_id}/delete")
def delete_booking(booking_id: int, user=Admin, db: Session = Depends(get_db)):
    b = db.get(Booking, booking_id)
    if b is None:
        return _redirect("/admin")
    room_id = b.room_id
    db.delete(b)
    db.commit()
    return _redirect(f"/admin/rooms/{room_id}?msg=Booking+deleted")


@router.post("/rooms/{room_id}/import")
async def import_room(room_id: int, file: UploadFile = File(...), replace: bool = Form(False), user=Admin,
                      db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    room = db.get(Room, room_id)
    if room is None:
        return _redirect("/admin")
    data = await file.read()
    name = (file.filename or "").lower()
    try:
        if name.endswith(".ics") or data.lstrip().startswith(b"BEGIN:VCALENDAR"):
            result = import_ics(db, room, data, settings, replace)
        else:
            result = import_csv(db, data.decode("utf-8-sig", "replace"), settings, room, replace)
    except SourceError as exc:
        return _redirect(f"/admin/rooms/{room.id}?msg=Import+failed:+{exc}")
    if result.errors:
        msg = "Nothing imported. " + "; ".join(result.errors[:5])
    else:
        msg = f"Imported {result.created} bookings"
    return _redirect(f"/admin/rooms/{room.id}?msg={msg}")


@router.post("/import")
async def import_all(file: UploadFile = File(...), replace: bool = Form(False), user=Admin,
                     db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    """CSV with a room column, for loading a whole school timetable at once."""
    data = await file.read()
    result = import_csv(db, data.decode("utf-8-sig", "replace"), settings, None, replace)
    if result.errors:
        msg = "Nothing imported. " + "; ".join(result.errors[:5])
    else:
        msg = f"Imported {result.created} bookings"
    return _redirect(f"/admin?msg={msg}")


# --- devices -------------------------------------------------------------------------


@router.get("/devices/{device_id}", response_class=HTMLResponse)
def device_detail(request: Request, device_id: int, user=Admin, db: Session = Depends(get_db)):
    device = db.get(Device, device_id)
    if device is None:
        return _redirect("/admin")
    rooms = list(db.scalars(select(Room).order_by(Room.name)))
    logs = list(
        db.scalars(select(DeviceLog).where(DeviceLog.device_id == device.id).order_by(DeviceLog.id.desc()).limit(20))
    )
    return templates.TemplateResponse(
        request, "admin/device.html", {"device": device, "rooms": rooms, "logs": logs,
                                       "message": request.query_params.get("msg")}
    )


@router.post("/devices/{device_id}")
def update_device(device_id: int, name: str = Form(""), room_id: str = Form(""), user=Admin,
                  db: Session = Depends(get_db)):
    device = db.get(Device, device_id)
    if device is None:
        return _redirect("/admin")
    device.name = name.strip()
    device.room_id = int(room_id) if room_id else None
    db.commit()
    return _redirect(f"/admin/devices/{device.id}?msg=Saved")


@router.post("/devices/{device_id}/delete")
def delete_device(device_id: int, user=Admin, db: Session = Depends(get_db)):
    device = db.get(Device, device_id)
    if device is not None:
        db.delete(device)
        db.commit()
    return _redirect("/admin?msg=Screen+removed.+It+will+show+a+new+pairing+code+on+its+next+wake")


@router.get("/stats.json")
def stats(user=Admin, db: Session = Depends(get_db)):
    return {
        "rooms": db.scalar(select(func.count(Room.id))),
        "devices": db.scalar(select(func.count(Device.id))),
        "bookings": db.scalar(select(func.count(Booking.id))),
    }


# --- backups -------------------------------------------------------------------------


@router.get("/backups", response_class=HTMLResponse)
def backups_page(request: Request, user=Admin, db: Session = Depends(get_db),
                 settings: Settings = Depends(get_settings)):
    return templates.TemplateResponse(
        request,
        "admin/backups.html",
        {
            "schedule": backup.get_schedule(db),
            "frequencies": backup.FREQUENCIES,
            "files": backup.list_backups(settings),
            "message": request.query_params.get("msg"),
        },
    )


@router.post("/backups/schedule")
def backups_schedule(frequency: str = Form(...), hour: int = Form(...), keep: int = Form(...), user=Admin,
                     db: Session = Depends(get_db)):
    try:
        backup.save_schedule(db, frequency, hour, keep)
    except backup.BackupError as exc:
        return _redirect(f"/admin/backups?msg={exc}")
    return _redirect("/admin/backups?msg=Backup+schedule+saved")


@router.post("/backups/now")
def backups_now(user=Admin, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    f = backup.create_backup(db, settings, kind="manual")
    return _redirect(f"/admin/backups?msg=Backup+{f.name}+created")


@router.get("/backups/{name}")
def backups_download(name: str, user=Admin, settings: Settings = Depends(get_settings)):
    try:
        path = backup.backup_path(settings, name)
    except backup.BackupError:
        return Response(status_code=404)
    return FileResponse(path, media_type="application/gzip", filename=name)


@router.post("/backups/{name}/delete")
def backups_delete(name: str, user=Admin, settings: Settings = Depends(get_settings)):
    try:
        backup.delete_backup(settings, name)
    except backup.BackupError as exc:
        return _redirect(f"/admin/backups?msg={exc}")
    return _redirect("/admin/backups?msg=Backup+deleted")


def _restore_msg(counts: dict[str, int]) -> str:
    return (f"Restored {counts.get('rooms', 0)} rooms, {counts.get('devices', 0)} screens and "
            f"{counts.get('bookings', 0)} bookings. The previous data was saved as a pre-restore backup.")


@router.post("/backups/{name}/restore")
def backups_restore(name: str, user=Admin, db: Session = Depends(get_db),
                    settings: Settings = Depends(get_settings)):
    try:
        with open(backup.backup_path(settings, name), "rb") as f:
            counts = backup.restore(db, settings, backup.read_backup(f.read()))
    except backup.BackupError as exc:
        return _redirect(f"/admin/backups?msg={exc}")
    return _redirect(f"/admin/backups?msg={_restore_msg(counts)}")


@router.post("/backups/upload-restore")
async def backups_upload_restore(file: UploadFile = File(...), user=Admin, db: Session = Depends(get_db),
                                 settings: Settings = Depends(get_settings)):
    try:
        counts = backup.restore(db, settings, backup.read_backup(await file.read()))
    except backup.BackupError as exc:
        return _redirect(f"/admin/backups?msg={exc}")
    return _redirect(f"/admin/backups?msg={_restore_msg(counts)}")
