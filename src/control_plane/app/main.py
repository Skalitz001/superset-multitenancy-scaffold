import logging
import time
from ipaddress import ip_address, ip_network
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, text
from sqlalchemy.orm.exc import StaleDataError


from src.control_plane.app.api.routes import router
from src.control_plane.app.core.config import get_settings
from src.control_plane.app.core.logging import configure_logging
from src.control_plane.app.core.metrics import metrics_registry
from src.control_plane.app.core.request_context import new_request_id, new_span_id, new_trace_id, reset_request_id, reset_request_metadata, set_request_id, set_request_metadata, trace_id_from_traceparent
from src.control_plane.app.db.readiness import database_schema_revision_state
from src.control_plane.app.db.session import SessionLocal, engine
from src.control_plane.app.models.entities import InstanceHealthCheck, SupersetInstance, Tenant
from src.control_plane.app.provisioning.docker_provisioner import DockerProvisioner
from src.control_plane.app.security.csrf import BrowserCSRFMiddleware
from src.control_plane.app.security.request_limits import RequestBodyLimitMiddleware
from src.control_plane.app.security.rate_limits import RequestRateLimitMiddleware
from src.control_plane.app.security.redaction import redact_payload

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
app.add_middleware(RequestBodyLimitMiddleware, max_body_bytes=settings.max_request_body_bytes)
app.add_middleware(
    BrowserCSRFMiddleware,
    secure_cookie=settings.app_env.lower() in {"prod", "production"},
)
app.add_middleware(
    RequestRateLimitMiddleware,
    enabled=settings.app_env.lower() in {"prod", "production"},
    window_seconds=settings.rate_limit_window_seconds,
    trusted_proxy_cidrs=settings.trusted_proxy_cidrs,
    limits={
        "auth": settings.rate_limit_auth_requests,
        "credentials": settings.rate_limit_credentials_requests,
        "provisioning": settings.rate_limit_provisioning_requests,
    },
)
app.include_router(router, prefix="/api/v1")

static_dir = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=static_dir), name="static")


@app.exception_handler(StaleDataError)
async def stale_data_error_handler(_request: Request, _exc: StaleDataError):
    return JSONResponse(
        status_code=409,
        content={"detail": "Resource changed during this request; reload it and retry"},
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(_request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": redact_payload(exc.detail)},
        headers=exc.headers,
    )


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("Content-Security-Policy", "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; form-action 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Permissions-Policy", "camera=(), geolocation=(), microphone=(), payment=()")
    if settings.app_env.lower() in {"prod", "production"}:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


def _route_path(request: Request) -> str:
    route = request.scope.get("route")
    return getattr(route, "path", request.url.path)


def _source_ip(request: Request) -> str | None:
    peer = request.client.host if request.client else None
    if not peer:
        return None
    try:
        peer_address = ip_address(peer)
    except ValueError:
        return peer

    trusted_networks = []
    for raw_cidr in settings.trusted_proxy_cidrs.split(","):
        if raw_cidr.strip():
            try:
                trusted_networks.append(ip_network(raw_cidr.strip(), strict=False))
            except ValueError:
                continue
    if not any(peer_address in network for network in trusted_networks):
        return peer

    forwarded_chain = [value.strip() for value in request.headers.get("X-Forwarded-For", "").split(",") if value.strip()]
    for candidate in reversed(forwarded_chain + [peer]):
        try:
            candidate_address = ip_address(candidate)
        except ValueError:
            continue
        if not any(candidate_address in network for network in trusted_networks):
            return candidate
    return peer


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or new_request_id()
    token = set_request_id(request_id)
    trace_id = trace_id_from_traceparent(request.headers.get("traceparent")) or new_trace_id()
    metadata_token = set_request_metadata(
        source_ip=_source_ip(request),
        user_agent=request.headers.get("User-Agent"),
        trace_id=trace_id,
    )
    started_at = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
    except Exception:
        raise
    else:
        status_code = response.status_code
        response.headers["X-Request-ID"] = request_id
        response.headers["traceparent"] = f"00-{trace_id}-{new_span_id()}-01"
        return response
    finally:
        metrics_registry.observe_http_request(
            method=request.method,
            path=_route_path(request),
            status_code=status_code,
            duration_seconds=time.perf_counter() - started_at,
        )
        reset_request_metadata(metadata_token)
        reset_request_id(token)


@app.get("/healthz", tags=["public"])
def healthz():
    return {"status": "ok"}


@app.get("/readyz", tags=["public"])
def readyz():
    try:
        with engine.connect() as connection:
            connection.execute(text("select 1"))
            current_heads, expected_heads = database_schema_revision_state(connection)
            if current_heads != expected_heads:
                log.warning(
                    "database_schema_revision_mismatch",
                    extra={"current_heads": current_heads, "expected_heads": expected_heads},
                )
                raise HTTPException(status_code=503, detail="database schema is not at the expected migration head")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="database not ready") from exc
    return {"status": "ready"}


def _metrics_gauges() -> list[tuple[str, dict[str, str | int], int | float]]:
    db = SessionLocal()
    try:
        gauges: list[tuple[str, dict[str, str | int], int | float]] = []
        for status, count in db.query(Tenant.status, func.count(Tenant.id)).group_by(Tenant.status):
            gauges.append(("control_plane_tenants_total", {"status": status.value}, count))
        for status, count in db.query(SupersetInstance.status, func.count(SupersetInstance.id)).group_by(SupersetInstance.status):
            gauges.append(("control_plane_superset_instances_total", {"status": status.value}, count))
        for status, count in db.query(InstanceHealthCheck.status, func.count(InstanceHealthCheck.id)).group_by(InstanceHealthCheck.status):
            gauges.append(("control_plane_superset_health_checks_total", {"status": status}, count))
        return gauges
    finally:
        db.close()


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(metrics_registry.render(_metrics_gauges()), media_type="text/plain; version=0.0.4; charset=utf-8")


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
