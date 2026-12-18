from datetime import datetime
from pathlib import Path

from fastapi.templating import Jinja2Templates

from app.config import get_settings
from app.timeutil import as_utc

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def local(dt: datetime | None, fmt: str = "%d %b %H:%M") -> str:
    if dt is None:
        return "never"
    return as_utc(dt).astimezone(get_settings().tz).strftime(fmt)


def ago(dt: datetime | None) -> str:
    if dt is None:
        return "never"
    secs = (datetime.now(as_utc(dt).tzinfo) - as_utc(dt)).total_seconds()
    if secs < 90:
        return "just now"
    if secs < 5400:
        return f"{int(secs // 60)} min ago"
    if secs < 172800:
        return f"{int(secs // 3600)} h ago"
    return f"{int(secs // 86400)} days ago"


templates.env.globals["brand_name"] = get_settings().brand_name
templates.env.filters["local"] = local
templates.env.filters["ago"] = ago
