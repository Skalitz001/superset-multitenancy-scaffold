import logging
from fastapi import FastAPI

from src.control_plane.app.api.routes import router
from src.control_plane.app.core.config import get_settings
from src.control_plane.app.core.logging import configure_logging

configure_logging()
settings = get_settings()
log = logging.getLogger("control_plane")

app = FastAPI(title=settings.app_name, version="0.1.0")
app.include_router(router, prefix="/api/v1")


@app.on_event("startup")
def startup_event():
    log.info("control_plane_started", extra={"env": settings.app_env})
