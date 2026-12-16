"""Device API, compatible with TRMNL's open-source firmware (BYOS).

Flow: a new device calls /api/setup with its MAC address and gets an API key and a
pairing code. It then calls /api/display on every wake, which returns the image to show,
a filename the device uses to skip unchanged images, and the seconds to sleep.
"""

import json
import os
import re
import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db
from app.images import image_dir, save_image
from app.models import Device, DeviceLog
from app.render.screen import render_pairing, render_room, to_png
from app.schedule import room_state, seconds_until_next_wake

router = APIRouter()

MAC_RE = re.compile(r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$")
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I


def normalise_mac(raw: str | None) -> str | None:
    if not raw:
        return None
    mac = raw.strip().upper().replace("-", ":")
    return mac if MAC_RE.match(mac) else None


def _new_code(db: Session) -> str:
    while True:
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
        if not db.scalar(select(Device.id).where(Device.friendly_id == code)):
            return code


def _int_header(request: Request, name: str) -> int | None:
    try:
        return int(float(request.headers.get(name, "")))
    except ValueError:
        return None


def battery_percent(voltage: float | None) -> int | None:
    """Rough LiPo estimate: 3.3 V empty, 4.2 V full, roughly linear between."""
    if voltage is None or voltage <= 0:
        return None
    pct = (voltage - 3.3) / (4.2 - 3.3) * 100
    return max(0, min(100, round(pct)))


@router.get("/api/setup")
def setup(request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    mac = normalise_mac(request.headers.get("ID"))
    if mac is None:
        return JSONResponse({"status": 404, "message": "Missing or invalid ID header"}, status_code=404)
    device = db.scalar(select(Device).where(Device.mac == mac))
    if device is None:
        device = Device(mac=mac, api_key=secrets.token_urlsafe(24), friendly_id=_new_code(db))
        db.add(device)
    device.model = request.headers.get("Model", device.model or "")[:64]
    device.firmware_version = request.headers.get("FW-Version", device.firmware_version or "")[:32]
    device.width = _int_header(request, "Width") or device.width or 800
    device.height = _int_header(request, "Height") or device.height or 480
    db.commit()
    return {
        "status": 200,
        "api_key": device.api_key,
        "friendly_id": device.friendly_id,
        "image_url": None,
        "message": "Registered. Pair this screen on the admin page.",
    }


@router.get("/api/display")
def display(request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    token = request.headers.get("Access-Token", "")
    device = db.scalar(select(Device).where(Device.api_key == token)) if token else None
    if device is None:
        # Unknown key: ask the firmware to drop its key and run /api/setup again.
        return {"status": 500, "reset_firmware": True, "refresh_rate": settings.pairing_poll_seconds}

    now = datetime.now(timezone.utc)
    voltage = request.headers.get("Battery-Voltage")
    try:
        device.battery_voltage = float(voltage) if voltage else device.battery_voltage
    except ValueError:
        pass
    pct = _int_header(request, "Percent-Charged")
    device.battery_percent = pct if pct and 0 < pct <= 100 else battery_percent(device.battery_voltage)
    device.rssi = _int_header(request, "RSSI") or device.rssi
    device.firmware_version = request.headers.get("FW-Version", device.firmware_version)[:32]
    device.width = _int_header(request, "Width") or device.width
    device.height = _int_header(request, "Height") or device.height
    device.last_seen_at = now

    base = settings.base_url.rstrip("/")
    if device.room is None:
        img = render_pairing(device.friendly_id, f"{base}/admin", device.width, device.height)
        refresh = settings.pairing_poll_seconds
    else:
        state = room_state(db, device.room, now, settings)
        booking_url = f"{base}/book/{device.room.slug}" if device.room.accepts_bookings else None
        img = render_room(state, device.width, device.height, booking_url)
        refresh = seconds_until_next_wake(db, device.room, now, settings)

    data, digest = to_png(img)
    save_image(data, digest)
    device.last_image = digest
    db.commit()
    return {
        "status": 0,
        "image_url": f"{base}/images/{digest}.png",
        "filename": digest,
        "refresh_rate": refresh,
        "update_firmware": False,
        "firmware_url": None,
        "reset_firmware": False,
    }


@router.post("/api/log")
async def device_log(request: Request, db: Session = Depends(get_db)):
    token = request.headers.get("Access-Token", "")
    device = db.scalar(select(Device).where(Device.api_key == token)) if token else None
    if device is None:
        return JSONResponse({"status": 404}, status_code=404)
    body = (await request.body())[:20000].decode("utf-8", "replace")
    try:
        body = json.dumps(json.loads(body))
    except ValueError:
        pass
    db.add(DeviceLog(device_id=device.id, body=body))
    db.commit()
    return JSONResponse({"status": 204}, status_code=200)


@router.get("/images/{name}.png")
def image(name: str):
    if not re.fullmatch(r"[0-9a-f]{8,64}", name):
        return JSONResponse({"detail": "Not found"}, status_code=404)
    path = os.path.join(image_dir(), f"{name}.png")
    if not os.path.exists(path):
        return JSONResponse({"detail": "Not found"}, status_code=404)
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})
