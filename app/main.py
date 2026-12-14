"""Gaadi Sathi: vehicle compliance intake.

Run locally:  ./scripts/run_local.sh
API docs:     http://127.0.0.1:8000/docs
"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import get_settings
from .routers import health, intake, reminders, vehicles, webhooks

STATIC_DIR = Path(__file__).parent / "static"


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description=(
            "Vehicle compliance intake for two-wheeler owners: stage what was told, "
            "confirm it, then track insurance, PUC and licence expiry."
        ),
    )
    app.include_router(health.router)
    app.include_router(intake.router)
    app.include_router(vehicles.router)
    app.include_router(reminders.router)
    app.include_router(webhooks.router)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def dashboard() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app


app = create_app()
