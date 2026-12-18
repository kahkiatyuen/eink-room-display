import logging
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse
from starlette.middleware.sessions import SessionMiddleware

from app.admin.routes import router as admin_router
from app.api.device import router as device_router
from app.backup import run_scheduled
from app.auth import LoginRequired, login_redirect
from app.booking.routes import router as booking_router
from app.config import get_settings
from app.db import SessionLocal
from app.images import prune_images
from app.sync import sync_all

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    if settings.admin_password == "change-me":
        log.warning("ADMIN_PASSWORD is still the default. Set it in .env before going live.")
    scheduler = None
    if settings.run_scheduler:
        scheduler = BackgroundScheduler(timezone=settings.timezone)
        scheduler.add_job(sync_all, "interval", minutes=settings.sync_interval_minutes,
                          args=[SessionLocal, settings], id="sync", next_run_time=None, max_instances=1,
                          coalesce=True)
        scheduler.add_job(prune_images, "interval", hours=6, id="prune")
        # Checks every 10 minutes whether the backup schedule set on the admin page is due.
        scheduler.add_job(run_scheduled, "interval", minutes=10, args=[SessionLocal, settings], id="backup",
                          max_instances=1, coalesce=True)
        scheduler.start()
        # First sync shortly after start, without blocking startup.
        scheduler.modify_job("sync", next_run_time=datetime.now(settings.tz))
    yield
    if scheduler:
        scheduler.shutdown(wait=False)


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="E-ink room display server", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        same_site="lax",
        https_only=settings.base_url.startswith("https://"),
        max_age=12 * 3600,
    )
    app.add_exception_handler(LoginRequired, login_redirect)
    app.include_router(device_router)
    app.include_router(admin_router)
    app.include_router(booking_router)

    @app.get("/brand/logo", include_in_schema=False)
    def logo():
        path = settings.logo_path or str(Path(__file__).parent / "static" / "logo.png")
        return FileResponse(path, headers={"Cache-Control": "public, max-age=3600"})

    @app.get("/", include_in_schema=False)
    def root():
        return RedirectResponse("/admin")

    @app.get("/healthz", include_in_schema=False)
    def health():
        return {"ok": True}

    return app


app = create_app()
