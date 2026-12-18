"""Backups of everything in the database, as one gzipped JSON file.

The format is the same whether the server runs on PostgreSQL or SQLite, so a backup
from the cloud can be restored on-prem and the other way round. Files live in
BACKUP_DIR (default DATA_DIR/backups) and can be downloaded from the admin page.
"""

import gzip
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, insert, select, text
from sqlalchemy.orm import Session

from app import models  # noqa: F401  (registers tables)
from app.config import Settings
from app.db import Base
from app.models import AppSetting, UTCDateTime

log = logging.getLogger(__name__)

FORMAT_VERSION = 1
FREQUENCIES = {"off": "Off", "daily": "Daily", "weekly": "Weekly (Mondays)", "monthly": "Monthly (1st of the month)"}
DEFAULT_SCHEDULE = {"frequency": "daily", "hour": 2, "keep": 14}
NAME_RE = re.compile(r"^backup-(\d{8}-\d{6})-(auto|manual|pre-restore)\.json\.gz$")
# Tables a backup covers; schema bookkeeping such as alembic_version is left out.
SKIP_TABLES = {"alembic_version"}


class BackupError(Exception):
    pass


@dataclass
class BackupFile:
    name: str
    size: int
    created: datetime
    kind: str


def backup_dir(settings: Settings) -> str:
    path = settings.backup_dir or os.path.join(settings.data_dir, "backups")
    os.makedirs(path, exist_ok=True)
    return path


def get_schedule(db: Session) -> dict:
    row = db.get(AppSetting, "backup")
    return {**DEFAULT_SCHEDULE, **(row.value if row else {})}


def save_schedule(db: Session, frequency: str, hour: int, keep: int) -> dict:
    if frequency not in FREQUENCIES:
        raise BackupError("Unknown frequency")
    if not 0 <= hour <= 23:
        raise BackupError("Hour must be 0 to 23")
    if not 1 <= keep <= 365:
        raise BackupError("Keep between 1 and 365 backups")
    row = db.get(AppSetting, "backup") or AppSetting(key="backup", value={})
    prev = dict(row.value or {})
    row.value = {**prev, "frequency": frequency, "hour": hour, "keep": keep}
    db.merge(row)
    db.commit()
    return row.value


def _tables():
    return [t for t in Base.metadata.sorted_tables if t.name not in SKIP_TABLES]


def _encode(value):
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def dump(db: Session) -> dict:
    data = {}
    for table in _tables():
        rows = db.execute(select(table)).mappings().all()
        data[table.name] = [{k: _encode(v) for k, v in r.items()} for r in rows]
    revision = db.execute(text("SELECT version_num FROM alembic_version")).scalar() if _has_alembic(db) else None
    return {
        "format": FORMAT_VERSION,
        "schema_revision": revision,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "tables": data,
    }


def _has_alembic(db: Session) -> bool:
    try:
        db.execute(text("SELECT 1 FROM alembic_version"))
        return True
    except Exception:
        db.rollback()
        return False


def create_backup(db: Session, settings: Settings, kind: str = "manual") -> BackupFile:
    payload = json.dumps(dump(db), separators=(",", ":")).encode()
    stamp = datetime.now(settings.tz).strftime("%Y%m%d-%H%M%S")
    name = f"backup-{stamp}-{kind}.json.gz"
    path = os.path.join(backup_dir(settings), name)
    tmp = path + ".tmp"
    with gzip.open(tmp, "wb") as f:
        f.write(payload)
    os.replace(tmp, path)
    log.info("Backup written: %s", name)
    return _info(path, settings.tz)


def _info(path: str, tz) -> BackupFile:
    """The time comes from the file name (server time zone), so it survives copying the file."""
    name = os.path.basename(path)
    m = NAME_RE.match(name)
    created = datetime.strptime(m.group(1), "%Y%m%d-%H%M%S").replace(tzinfo=tz).astimezone(timezone.utc)
    return BackupFile(name=name, size=os.path.getsize(path), created=created, kind=m.group(2))


def list_backups(settings: Settings) -> list[BackupFile]:
    d = backup_dir(settings)
    files = [_info(os.path.join(d, n), settings.tz) for n in os.listdir(d) if NAME_RE.match(n)]
    return sorted(files, key=lambda f: f.name, reverse=True)


def backup_path(settings: Settings, name: str) -> str:
    if not NAME_RE.match(name):
        raise BackupError("Not a backup file name")
    path = os.path.join(backup_dir(settings), name)
    if not os.path.exists(path):
        raise BackupError("Backup not found")
    return path


def delete_backup(settings: Settings, name: str) -> None:
    os.remove(backup_path(settings, name))


def prune(settings: Settings, keep: int) -> int:
    """Keep the newest `keep` scheduled backups. Manual and pre-restore ones are kept until deleted."""
    autos = [f for f in list_backups(settings) if f.kind == "auto"]
    for f in autos[keep:]:
        os.remove(os.path.join(backup_dir(settings), f.name))
    return max(0, len(autos) - keep)


def read_backup(raw: bytes) -> dict:
    try:
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        data = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise BackupError("This file is not a backup from this server") from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT_VERSION or "tables" not in data:
        raise BackupError("This file is not a backup from this server")
    return data


def restore(db: Session, settings: Settings, data: dict) -> dict[str, int]:
    """Replace everything in the database with the backup. Takes a safety backup first."""
    current = db.execute(text("SELECT version_num FROM alembic_version")).scalar() if _has_alembic(db) else None
    if data.get("schema_revision") and current and data["schema_revision"] != current:
        raise BackupError(
            f"This backup is from database version {data['schema_revision']}, but the server is on {current}. "
            "Restore it on the matching server version."
        )
    create_backup(db, settings, kind="pre-restore")

    tables = _tables()
    counts: dict[str, int] = {}
    try:
        for table in reversed(tables):
            db.execute(delete(table))
        for table in tables:
            rows = data["tables"].get(table.name, [])
            if not rows:
                counts[table.name] = 0
                continue
            cols = {c.name: c for c in table.columns}
            clean = []
            for r in rows:
                row = {}
                for k, v in r.items():
                    if k not in cols:
                        continue
                    if v is not None and isinstance(cols[k].type, UTCDateTime):
                        v = datetime.fromisoformat(v)
                    row[k] = v
                clean.append(row)
            db.execute(insert(table), clean)
            counts[table.name] = len(clean)
        db.commit()
    except Exception as exc:
        db.rollback()
        raise BackupError(f"Restore failed, nothing was changed: {exc}") from exc
    _reset_sequences(db)
    return counts


def _reset_sequences(db: Session) -> None:
    """After inserting explicit ids, move PostgreSQL id sequences past the highest id."""
    if db.get_bind().dialect.name != "postgresql":
        return
    for table in _tables():
        if "id" in table.c and table.c.id.autoincrement and table.c.id.primary_key:
            db.execute(text(
                f"SELECT setval(pg_get_serial_sequence('{table.name}', 'id'), "
                f"COALESCE((SELECT MAX(id) FROM {table.name}), 0) + 1, false)"
            ))
    db.commit()


def is_due(schedule: dict, last_auto: datetime | None, now: datetime) -> bool:
    """True when a scheduled backup should run at local time `now`."""
    freq = schedule["frequency"]
    if freq == "off":
        return False
    slot = now.replace(hour=schedule["hour"], minute=0, second=0, microsecond=0)
    if slot > now:
        slot -= timedelta(days=1)
    if freq == "weekly":
        while slot.weekday() != 0:
            slot -= timedelta(days=1)
    elif freq == "monthly":
        while slot.day != 1:
            slot -= timedelta(days=1)
    return last_auto is None or last_auto < slot


def run_scheduled(session_factory, settings: Settings) -> None:
    with session_factory() as db:
        schedule = get_schedule(db)
        now = datetime.now(settings.tz)
        autos = [f for f in list_backups(settings) if f.kind == "auto"]
        last = autos[0].created.astimezone(settings.tz) if autos else None
        if not is_due(schedule, last, now):
            return
        create_backup(db, settings, kind="auto")
        prune(settings, schedule["keep"])
