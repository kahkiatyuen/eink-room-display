"""Draw room screens as 1-bit PNGs for e-paper.

Drawing straight with Pillow keeps the server small (no headless browser) and gives
crisp 1-bit text. Layout is computed from the device's width and height, so the same
code serves 7.5 in (800x480) and 10.3 in (1872x1404) panels.
"""

import hashlib
import io
import os
from datetime import datetime
from functools import lru_cache

import qrcode
from PIL import Image, ImageDraw, ImageFont

from app.schedule import RoomState, Slot

WHITE, BLACK = 1, 0

FONT_DIRS = [
    os.path.join(os.path.dirname(os.path.dirname(__file__)), "fonts"),  # bundled DejaVu
    "/usr/share/fonts/truetype/dejavu",
    "/usr/share/fonts/dejavu",
    "/Library/Fonts",
    "C:/Windows/Fonts",
]
FONT_FILES = {
    "regular": ["DejaVuSans.ttf", "arial.ttf", "Arial.ttf"],
    "bold": ["DejaVuSans-Bold.ttf", "arialbd.ttf", "Arial Bold.ttf"],
}


@lru_cache(maxsize=64)
def font(size: int, weight: str = "regular") -> ImageFont.FreeTypeFont:
    for d in FONT_DIRS:
        for name in FONT_FILES[weight]:
            path = os.path.join(d, name)
            if os.path.exists(path):
                return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def _fit(draw: ImageDraw.ImageDraw, text: str, max_w: int, size: int, weight: str = "regular", min_size: int = 12):
    """Shrink text until it fits, then truncate with an ellipsis."""
    while size > min_size and draw.textlength(text, font=font(size, weight)) > max_w:
        size -= 2
    f = font(size, weight)
    if draw.textlength(text, font=f) <= max_w:
        return text, f
    while text and draw.textlength(text + "…", font=f) > max_w:
        text = text[:-1]
    return text.rstrip() + "…", f


def _wrap(d: ImageDraw.ImageDraw, text: str, max_w: int, size: int, weight: str, max_lines: int) -> list[str]:
    """Word-wrap at a fixed size; the last line gets an ellipsis if text is left over."""
    f = font(size, weight)
    words, lines, cur = text.split(), [], ""
    for i, word in enumerate(words):
        trial = f"{cur} {word}".strip()
        if d.textlength(trial, font=f) <= max_w or not cur:
            cur = trial
            continue
        lines.append(cur)
        cur = word
        if len(lines) == max_lines:
            cur = ""
            rest = " ".join([lines.pop()] + words[i:])
            lines.append(_fit(d, rest, max_w, size, weight, min_size=size)[0])
            break
    if cur:
        lines.append(_fit(d, cur, max_w, size, weight, min_size=size)[0])
    return lines or [""]


def _hm(dt: datetime) -> str:
    return dt.strftime("%H:%M")


def _qr(url: str, box: int) -> Image.Image:
    qr = qrcode.QRCode(border=1, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("1")
    return img.resize((box, box), Image.NEAREST)


def render_room(state: RoomState, width: int = 800, height: int = 480, booking_url: str | None = None) -> Image.Image:
    img = Image.new("1", (width, height), WHITE)
    d = ImageDraw.Draw(img)
    u = height / 480  # layout unit, 1.0 on an 800x480 screen
    pad = int(24 * u)
    left_w = int(width * 0.58)

    # Status band across the top of the left column: black when in use, so it reads from across a corridor.
    band_h = int(172 * u)
    busy = state.busy
    if busy:
        d.rectangle([0, 0, left_w, band_h], fill=BLACK)
    fg = WHITE if busy else BLACK

    name, f = _fit(d, state.room_name, left_w - 2 * pad, int(40 * u), "bold")
    d.text((pad, pad), name, font=f, fill=fg)
    status = "IN USE" if busy else "AVAILABLE"
    d.text((pad, pad + int(46 * u)), status, font=font(int(52 * u), "bold"), fill=fg)
    if busy:
        sub = f"until {_hm(state.current.end)}"
    elif state.free_until:
        sub = f"until {_hm(state.free_until)}"
    else:
        sub = "for the rest of the day"
    d.text((pad, pad + int(112 * u)), sub, font=font(int(26 * u)), fill=fg)
    if not busy:
        d.line([0, band_h, left_w, band_h], fill=BLACK, width=max(2, int(3 * u)))

    # Now / next detail
    y = band_h + int(20 * u)
    if state.current:
        y = _slot_block(d, "Now", state.current, pad, y, left_w - 2 * pad, u)
    if state.next:
        y = _slot_block(d, "Next", state.next, pad, y, left_w - 2 * pad, u, max_lines=1, organizer=False)
    if not state.current and not state.next:
        d.text((pad, y), "No more bookings today", font=font(int(24 * u)), fill=BLACK)

    # Footer: last updated time, location, and booking QR code
    foot = f"Updated {_hm(state.now)}"
    if state.location:
        foot = f"{state.location} · {foot}"
    foot, ff = _fit(d, foot, left_w - 2 * pad - int(110 * u), int(18 * u))
    d.text((pad, height - pad - int(18 * u)), foot, font=ff, fill=BLACK)

    # Right column: today's list
    d.line([left_w, 0, left_w, height], fill=BLACK, width=max(2, int(2 * u)))
    x = left_w + pad
    col_w = width - x - pad
    d.text((x, pad), state.now.strftime("%a %d %b"), font=font(int(26 * u), "bold"), fill=BLACK)
    y = pad + int(46 * u)
    qr_box = int(96 * u) if booking_url else 0
    bottom = height - pad - (qr_box + int(8 * u) if qr_box else 0)
    row_h = int(52 * u)
    shown = [s for s in state.today if s.end > state.now]
    for i, s in enumerate(shown):
        if y + row_h > bottom:
            more = len(shown) - i
            d.text((x, y), f"+ {more} more", font=font(int(18 * u)), fill=BLACK)
            break
        is_now = state.current is s
        if is_now:
            d.rectangle([left_w + 2, y - int(4 * u), width, y + row_h - int(8 * u)], fill=BLACK)
        c = WHITE if is_now else BLACK
        d.text((x, y), f"{_hm(s.start)}–{_hm(s.end)}", font=font(int(18 * u), "bold"), fill=c)
        t, tf = _fit(d, s.title, col_w, int(20 * u), min_size=int(20 * u))
        d.text((x, y + int(22 * u)), t, font=tf, fill=c)
        y += row_h
    if not shown:
        d.text((x, y), "Nothing booked", font=font(int(20 * u)), fill=BLACK)

    if booking_url:
        q = _qr(booking_url, qr_box)
        qx, qy = width - pad - qr_box, height - pad - qr_box
        img.paste(q, (qx, qy))
        label = "Scan to book"
        lw = d.textlength(label, font=font(int(14 * u)))
        d.text((qx - lw - int(8 * u), qy + qr_box - int(16 * u)), label, font=font(int(14 * u)), fill=BLACK)
    return img


def _slot_block(d: ImageDraw.ImageDraw, label: str, s: Slot, x: int, y: int, w: int, u: float,
                max_lines: int = 2, organizer: bool = True) -> int:
    d.text((x, y), f"{label}  {_hm(s.start)}–{_hm(s.end)}", font=font(int(20 * u), "bold"), fill=BLACK)
    y += int(28 * u)
    for line in _wrap(d, s.title, w, int(28 * u), "bold", max_lines=max_lines):
        d.text((x, y), line, font=font(int(28 * u), "bold"), fill=BLACK)
        y += int(34 * u)
    y += int(4 * u)
    if organizer and s.organizer:
        o, of = _fit(d, s.organizer, w, int(20 * u), min_size=int(20 * u))
        d.text((x, y), o, font=of, fill=BLACK)
        y += int(30 * u)
    return y + int(10 * u)


def render_pairing(code: str, admin_url: str, width: int = 800, height: int = 480) -> Image.Image:
    img = Image.new("1", (width, height), WHITE)
    d = ImageDraw.Draw(img)
    u = height / 480
    title = "Pair this screen"
    tf = font(int(40 * u), "bold")
    d.text(((width - d.textlength(title, font=tf)) / 2, int(70 * u)), title, font=tf, fill=BLACK)
    cf = font(int(96 * u), "bold")
    d.text(((width - d.textlength(code, font=cf)) / 2, int(150 * u)), code, font=cf, fill=BLACK)
    hint, hf = _fit(d, f"Enter this code at {admin_url}", width - int(80 * u), int(24 * u))
    d.text(((width - d.textlength(hint, font=hf)) / 2, int(300 * u)), hint, font=hf, fill=BLACK)
    return img


def to_png(img: Image.Image) -> tuple[bytes, str]:
    """PNG bytes plus a short content hash, used as the device's cache filename."""
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    data = buf.getvalue()
    return data, hashlib.sha256(data).hexdigest()[:20]
