import logging
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text


from src.control_plane.app.api.routes import router
from src.control_plane.app.core.config import get_settings
from src.control_plane.app.core.logging import configure_logging
from src.control_plane.app.core.request_context import new_request_id, reset_request_id, set_request_id
from src.control_plane.app.db.session import engine
from src.control_plane.app.provisioning.docker_provisioner import DockerProvisioner

configure_logging()
settings = get_settings()
log = logging.getLogger("control_plane")

app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    openapi_tags=[
        {"name": "public", "description": "Unauthenticated health and discovery endpoints."},
        {"name": "tenant-admin", "description": "Tenant-scoped administrator APIs."},
        {"name": "platform-admin", "description": "Platform operator APIs restricted to global Super Admin actors."},
        {"name": "service-only", "description": "Service-to-service APIs authenticated with service credentials."},
    ],
)
app.include_router(router, prefix="/api/v1")

static_dir = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=static_dir), name="static")


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or new_request_id()
    token = set_request_id(request_id)
    try:
        response = await call_next(request)
    finally:
        reset_request_id(token)
    response.headers["X-Request-ID"] = request_id
    return response


@app.get("/healthz", tags=["public"])
def healthz():
    return {"status": "ok"}


@app.get("/readyz", tags=["public"])
def readyz():
    try:
        with engine.connect() as connection:
            connection.execute(text("select 1"))
    except Exception as exc:
        raise HTTPException(status_code=503, detail="database not ready") from exc
    return {"status": "ready"}


@app.get("/admin", include_in_schema=False)
def admin_portal():
    return FileResponse(static_dir / "admin" / "index.html")


@app.on_event("startup")
def startup_event():
    log.info("control_plane_started", extra={"env": settings.app_env})
    if settings.base_superset_auto_start:
        try:
            DockerProvisioner().ensure_base_services_running()
        except Exception as exc:
            log.warning("base_superset_auto_start_failed: %s", exc)
