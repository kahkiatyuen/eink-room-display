from functools import lru_cache
from zoneinfo import ZoneInfo

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All settings come from environment variables (or a .env file)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Public base URL that devices and browsers use, e.g. https://rooms.example.com
    base_url: str = "http://localhost:8000"
    database_url: str = "sqlite:///./data/rooms.db"
    data_dir: str = "./data"

    # Admin sign-in. OIDC with Entra ID or Google comes in a later release.
    admin_username: str = "admin"
    admin_password: str = "change-me"
    secret_key: str = "dev-secret-change-me"

    # Branding on the admin and booking pages. LOGO_PATH can point at another PNG or SVG file.
    brand_name: str = "GS System Pte Ltd"
    logo_path: str = ""

    # Where backup files go. Empty means DATA_DIR/backups.
    backup_dir: str = ""

    timezone: str = "Asia/Singapore"
    # Working hours in which devices wake regularly; outside them they sleep until the next start.
    day_start_hour: int = 7
    day_end_hour: int = 20
    working_days: str = "0,1,2,3,4"  # Monday=0

    # Longest a device sleeps during working hours, even if nothing is due to change.
    max_sleep_seconds: int = 1800
    min_sleep_seconds: int = 60
    # Poll interval for devices that are not yet paired to a room.
    pairing_poll_seconds: int = 60

    # How often calendar sources are pulled, in minutes.
    sync_interval_minutes: int = 5
    run_scheduler: bool = True

    # Battery percentage below which the admin page flags a device.
    low_battery_percent: int = 20

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def working_day_set(self) -> set[int]:
        return {int(d) for d in self.working_days.split(",") if d.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()
