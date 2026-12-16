"""Booking page reached from the QR code on a room's screen. No sign-in for the pilot."""

from datetime import datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db
from app.models import Booking, Room
from app.schedule import bookings_between, room_state
from app.templating import templates
from app.timeutil import as_utc

router = APIRouter()

DURATIONS = [15, 30, 45, 60, 90, 120]
DAYS_AHEAD = 14


def _room(db: Session, slug: str) -> Room | None:
    return db.scalar(select(Room).where(Room.slug == slug))


def _page(request: Request, room: Room, db: Session, settings: Settings, day: str | None,
          error: str | None = None, done: str | None = None, status_code: int = 200):
    tz = settings.tz
    today = datetime.now(tz).date()
    try:
        d = datetime.strptime(day, "%Y-%m-%d").date() if day else today
    except ValueError:
        d = today
    start = datetime.combine(d, time.min, tzinfo=tz)
    bookings = bookings_between(db, room.id, start, start + timedelta(days=1))
    return templates.TemplateResponse(
        request,
        "booking/room.html",
        {
            "room": room,
            "state": room_state(db, room, datetime.now(timezone.utc), settings),
            "bookings": bookings,
            "day": d,
            "days": [today + timedelta(days=i) for i in range(DAYS_AHEAD)],
            "durations": DURATIONS,
            "error": error,
            "done": done,
            "default_start": _next_quarter(datetime.now(tz)).strftime("%H:%M"),
        },
        status_code=status_code,
    )


def _next_quarter(dt: datetime) -> datetime:
    dt = dt.replace(second=0, microsecond=0)
    return dt + timedelta(minutes=(15 - dt.minute % 15) % 15)


@router.get("/book/{slug}", response_class=HTMLResponse)
def booking_page(request: Request, slug: str, day: str | None = None, db: Session = Depends(get_db),
                 settings: Settings = Depends(get_settings)):
    room = _room(db, slug)
    if room is None:
        return HTMLResponse("Room not found", status_code=404)
    return _page(request, room, db, settings, day, done=request.query_params.get("done"))


@router.post("/book/{slug}", response_class=HTMLResponse)
def make_booking(request: Request, slug: str, day: str = Form(...), start: str = Form(...),
                 minutes: int = Form(...), title: str = Form(""), name: str = Form(...),
                 db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    room = _room(db, slug)
    if room is None:
        return HTMLResponse("Room not found", status_code=404)
    if not room.accepts_bookings:
        return _page(request, room, db, settings, day, "This room can't be booked here", status_code=400)
    tz = settings.tz
    name, title = name.strip()[:200], title.strip()[:300]
    if not name:
        return _page(request, room, db, settings, day, "Please enter your name", status_code=400)
    if minutes not in DURATIONS:
        return _page(request, room, db, settings, day, "Pick a duration from the list", status_code=400)
    try:
        d = datetime.strptime(day, "%Y-%m-%d").date()
        s = datetime.combine(d, datetime.strptime(start, "%H:%M").time(), tzinfo=tz)
    except ValueError:
        return _page(request, room, db, settings, day, "Check the date and time", status_code=400)
    e = s + timedelta(minutes=minutes)
    now = datetime.now(tz)
    if e <= now:
        return _page(request, room, db, settings, day, "That time has already passed", status_code=400)
    if d > now.date() + timedelta(days=DAYS_AHEAD):
        return _page(request, room, db, settings, day, f"Book up to {DAYS_AHEAD} days ahead", status_code=400)
    clash = bookings_between(db, room.id, s, e)
    if clash:
        c = clash[0]
        when = f"{as_utc(c.start).astimezone(tz):%H:%M}–{as_utc(c.end).astimezone(tz):%H:%M}"
        return _page(request, room, db, settings, day, f"The room is already booked {when}", status_code=409)
    db.add(Booking(room_id=room.id, title=title or f"Booked by {name}", organizer=name, start=s, end=e,
                   origin="local"))
    db.commit()
    return RedirectResponse(f"/book/{room.slug}?day={d}&done={s:%H:%M}", status_code=303)
