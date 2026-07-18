import hashlib
import json
import logging
import re
import secrets as secret_gen
import socket
import time
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from urllib.parse import urlsplit
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import and_, or_, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from src.control_plane.app.db.session import get_db, SessionLocal
from src.control_plane.app.core.alerting import emit_alert, record_auth_failure
from src.control_plane.app.core.config import get_settings
from src.control_plane.app.core.metrics import metrics_registry
from src.control_plane.app.core.request_context import get_request_id, reset_request_id, set_request_id
from src.control_plane.app.core.tenant_routing import build_tenant_url
from src.control_plane.app.integrations.superset_client import SupersetClient, SupersetClientError, SupersetCredentials
from src.control_plane.app.models.entities import InstanceHealthCheck, OutboxEvent, PlatformRole, RevokedSession, ProvisioningIdempotencyKey, ProvisioningJob, Secret, ServiceToken, Status, SupersetInstance, Tenant, User, UserTenantRole, utc_now
from src.control_plane.app.provisioning.docker_provisioner import DockerProvisioner
from src.control_plane.app.provisioning.local_files import write_tenant_superset_config
from src.control_plane.app.provisioning.superset import SupersetProvisioner
from src.control_plane.app.schemas.entities import (
    InstanceCreate,
    InstanceHealthCheckRead,
    InstanceLifecycleUpdate,
    InstanceRead,
    InstanceProvisionRequest,
    LocalProvisionPrepareRequest,
    SupersetCredentialIssueRequest,
    SupersetCredentialIssueResponse,
    ProvisioningDryRunRequest,
    RoleAssignmentCreate,
    RoleAssignmentRead,
    SecretRead,
    ServiceTokenIssueResponse,
    SupersetAdminAuthRequest,
    SupersetAdminProbeRequest,
    SupersetAdminSecretCreate,
    SupersetAssetResponse,
    SupersetChartCreate,
    SupersetDatabaseCreate,
    SupersetDatasetCreate,
    SupersetHealthRequest,
    SupersetLoginProbeRequest,
    SupersetLaunchAccessRequest,
    SupersetRolePermissionSyncRequest,
    SupersetRolePermissionSyncResponse,
    SupersetUserSyncRequest,
    SupersetUserSyncResponse,
    SupersetUserRevokeRequest,
    SupersetUserRevokeResponse,
    TenantCreate,
    TenantRead,
    TenantStatusUpdate,
    UserCreate,
    UserRead,
    UserStatusUpdate,
)
from src.control_plane.app.security.auth import Actor, ServiceIdentity, get_current_actor, require_service_api_key
from src.control_plane.app.security.hierarchy import ADMIN_RANK, can_assign_role, can_manage_tenant, get_descendant_tenant_ids, get_highest_scope_rank, has_global_super_admin
from src.control_plane.app.security.oidc import BROWSER_SESSION_COOKIE, OIDCAuthenticationError, OIDC_CALLBACK_PATH, OIDC_FLOW_COOKIE, build_authorization_request, complete_authorization, issue_browser_session
from src.control_plane.app.security.redaction import redact_sensitive_text
from src.control_plane.app.services.audit import record_audit_event
from src.control_plane.app.services.instance_lifecycle import allowed_instance_transitions
from src.control_plane.app.services.secrets import bulk_reencrypt_local_secrets, delete_provisioning_admin_secret, delete_secret_reference, load_provisioning_admin_secret, load_superset_admin_secret, store_provisioning_admin_secret, store_superset_admin_secret, store_superset_service_token, store_superset_user_secret
from src.control_plane.app.services.superset_permission_sync import copy_superset_role_permissions_local
from src.control_plane.app.security.service_tokens import issue_service_token
from src.control_plane.app.services.superset_sync import BASE_ROLE_BY_PLATFORM_ROLE, revoke_superset_user_access, sync_control_plane_user_to_superset, tenant_role_name, username_from_email

router = APIRouter()
log = logging.getLogger("control_plane.api")

ALLOWED_DATA_SOURCE_SCHEMES = {
    "postgresql",
    "postgresql+psycopg",
    "postgresql+psycopg2",
    "mysql",
    "mysql+pymysql",
    "mssql",
    "mssql+pymssql",
    "mssql+pyodbc",
    "oracle",
    "oracle+cx_oracle",
    "redshift",
    "snowflake",
    "bigquery",
    "trino",
    "presto",
}

PROVISIONING_ALLOCATOR_LOCK_KEY = 0x5355504552534554
TENANT_REDIS_DB_MIN = 1
TENANT_REDIS_DB_MAX = 15
SUPERSET_ACCESS_REVOCATION_EVENT_TYPE = "superset.access_revocation_requested"
SUPERSET_ACCESS_REVOCATION_AGGREGATE_TYPE = "superset_instance_user"


def require_non_production_route() -> None:
    if get_settings().app_env.lower() in {"prod", "production"}:
        raise HTTPException(status_code=404, detail="Not found")


BLOCKED_DATA_SOURCE_HOSTS = {
    "localhost",
    "ip6-localhost",
    "metadata.google.internal",
}
BLOCKED_DATA_SOURCE_IPS = {
    "169.254.169.254",
    "100.100.100.200",
    "fd00:ec2::254",
}


def _resolve_data_source_addresses(host: str, port: int) -> set:
    try:
        records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise HTTPException(status_code=422, detail="Data source host could not be resolved") from exc

    addresses = set()
    for record in records:
        sockaddr = record[4]
        if sockaddr:
            addresses.add(ip_address(sockaddr[0]))
    if not addresses:
        raise HTTPException(status_code=422, detail="Data source host did not resolve to an address")
    return addresses


def _provisioning_request_hash(payload: InstanceProvisionRequest) -> str:
    canonical_payload = json.dumps(
        payload.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical_payload).hexdigest()


def _validate_idempotency_key(key: str | None) -> str | None:
    if key is None:
        if get_settings().app_env.lower() in {"prod", "production"}:
            raise HTTPException(status_code=400, detail="Idempotency-Key header is required for provisioning")
        return None
    if not key.strip() or len(key) > 255 or any(character.isspace() for character in key):
        raise HTTPException(status_code=422, detail="Idempotency-Key must be a non-empty token of at most 255 characters")
    return key


def _lock_provisioning_allocator(db: Session) -> None:
    """Serialize port and Redis allocation across control-plane processes."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(
            text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": PROVISIONING_ALLOCATOR_LOCK_KEY},
        )


def _set_provisioning_job_state(
    db: Session,
    job_id: int | None,
    *,
    status: str | None = None,
    current_step: str | None = None,
    last_error: str | None = None,
    clear_error: bool = False,
    started: bool = False,
    completed: bool = False,
    increment_attempt: bool = False,
) -> None:
    if job_id is None:
        return
    job = db.get(ProvisioningJob, job_id)
    if not job:
        return
    now = utc_now()
    if status is not None:
        job.status = status
    if current_step is not None:
        job.current_step = current_step
    if clear_error:
        job.last_error = None
    elif last_error is not None:
        job.last_error = last_error
    if increment_attempt:
        job.attempt_count += 1
    if started:
        job.started_at = now
        job.lease_expires_at = now + timedelta(minutes=30)
    if completed:
        job.completed_at = now
        job.lease_expires_at = None
    db.commit()


def _metadata_db_ref_for_slug(resource_slug: str) -> str:
    return f"superset_{resource_slug.replace('-', '_')}"


def _resource_slug_from_metadata_ref(instance: SupersetInstance, tenant: Tenant) -> str:
    ref = instance.metadata_db_ref or ""
    if ref.startswith("superset_") and "://" not in ref:
        return ref.removeprefix("superset_").replace("_", "-")
    return tenant.slug


def _new_instance_resource_slug(db: Session, tenant: Tenant, instance_id: int, had_existing: bool) -> str:
    if not had_existing:
        return tenant.slug
    return f"{tenant.slug}-{instance_id}"


def _released_deleted_tenant_slug(db: Session, tenant: Tenant) -> str:
    base = f"deleted-{tenant.id}-{tenant.slug}"
    candidate = base[:120]
    suffix = 1
    while db.query(Tenant.id).filter(Tenant.slug == candidate, Tenant.id != tenant.id).first():
        suffix_text = f"-{suffix}"
        candidate = f"{base[:120 - len(suffix_text)]}{suffix_text}"
        suffix += 1
    return candidate


def _deprovision_instance_resources(instance: SupersetInstance, tenant: Tenant) -> str:
    resource_slug = _resource_slug_from_metadata_ref(instance, tenant)
    if instance.deployment_type == "docker":
        DockerProvisioner().deprovision(resource_slug)
    return resource_slug


def _delete_instance_secrets(db: Session, instance: SupersetInstance) -> int:
    _revoke_instance_service_tokens(db, instance.id)
    secrets = db.query(Secret).filter(
        or_(
            and_(
                Secret.target_type == "superset_instance",
                Secret.target_id == str(instance.id),
            ),
            and_(
                Secret.target_type == "superset_instance_user",
                Secret.target_id.startswith(f"{instance.id}:"),
            ),
        ),
    ).all()
    for secret in secrets:
        delete_secret_reference(secret.ciphertext)
        db.delete(secret)
    return len(secrets)


def _revoke_instance_service_tokens(db: Session, instance_id: int) -> int:
    return (
        db.query(ServiceToken)
        .filter(ServiceToken.instance_id == instance_id, ServiceToken.revoked_at.is_(None))
        .update({ServiceToken.revoked_at: utc_now()}, synchronize_session="fetch")
    )


def _delete_user_instance_secrets(db: Session, *, tenant_id: int, user_id: int) -> int:
    instance_ids = [
        row[0]
        for row in db.query(SupersetInstance.id).filter(SupersetInstance.tenant_id == tenant_id).all()
    ]
    removed = 0
    for instance_id in instance_ids:
        user_target = f"{instance_id}:{user_id}"
        secrets = (
            db.query(Secret)
            .filter(
                Secret.target_type == "superset_instance_user",
                or_(Secret.target_id == user_target, Secret.target_id.startswith(user_target + ":")),
            )
            .all()
        )
        for secret in secrets:
            delete_secret_reference(secret.ciphertext)
            db.delete(secret)
            removed += 1
    return removed


def _queue_superset_access_revocations(
    db: Session,
    *,
    tenant_id: int,
    user_id: int,
    actor_user_id: int,
    revocation_key: str,
) -> list[int]:
    """Queue one durable revoke operation for each non-deleted tenant instance.

    The event contains identity and secret-reference metadata only.  The admin
    password remains in the managed secret store and is loaded by the worker at
    execution time.
    """
    user = db.get(User, user_id)
    if not user:
        return []

    instances = (
        db.query(SupersetInstance)
        .filter(
            SupersetInstance.tenant_id == tenant_id,
            SupersetInstance.status != Status.deleted,
        )
        .order_by(SupersetInstance.id)
        .all()
    )
    event_ids: list[int] = []
    for instance in instances:
        admin_secret = (
            db.query(Secret)
            .filter(
                Secret.target_type == "superset_instance",
                Secret.target_id == str(instance.id),
                Secret.name == "superset_admin_credentials",
            )
            .order_by(Secret.rotated_at.desc().nullslast(), Secret.created_at.desc())
            .first()
        )
        event = OutboxEvent(
            event_type=SUPERSET_ACCESS_REVOCATION_EVENT_TYPE,
            aggregate_type=SUPERSET_ACCESS_REVOCATION_AGGREGATE_TYPE,
            aggregate_id=f"{instance.id}:{user_id}:{revocation_key}",
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            payload_json=json.dumps(
                {
                    "instance_id": instance.id,
                    "tenant_id": tenant_id,
                    "user_id": user_id,
                    "user_email": user.email,
                    "admin_secret_id": admin_secret.id if admin_secret else None,
                },
                sort_keys=True,
            ),
        )
        db.add(event)
        db.flush()
        event_ids.append(event.id)
    return event_ids


def _queue_user_status_revocations(
    db: Session,
    *,
    user_id: int,
    actor_user_id: int,
    status: Status,
) -> tuple[list[int], int]:
    tenant_ids = [
        row[0]
        for row in (
            db.query(UserTenantRole.tenant_id)
            .filter(UserTenantRole.user_id == user_id)
            .distinct()
            .all()
        )
    ]
    revocation_event_ids: list[int] = []
    removed_credentials = 0
    revocation_key = f"user-status-{status.value}-{secret_gen.token_hex(12)}"
    for tenant_id in tenant_ids:
        revocation_event_ids.extend(
            _queue_superset_access_revocations(
                db,
                tenant_id=tenant_id,
                user_id=user_id,
                actor_user_id=actor_user_id,
                revocation_key=revocation_key,
            )
        )
        removed_credentials += _delete_user_instance_secrets(
            db,
            tenant_id=tenant_id,
            user_id=user_id,
        )
    return revocation_event_ids, removed_credentials


def _queue_tenant_status_revocations(
    db: Session,
    *,
    tenant_id: int,
    actor_user_id: int,
    status: Status,
) -> tuple[list[int], int]:
    user_ids = [
        row[0]
        for row in (
            db.query(UserTenantRole.user_id)
            .filter(UserTenantRole.tenant_id == tenant_id)
            .distinct()
            .all()
        )
    ]
    revocation_event_ids: list[int] = []
    removed_credentials = 0
    revocation_key = f"tenant-status-{status.value}-{secret_gen.token_hex(12)}"
    for user_id in user_ids:
        revocation_event_ids.extend(
            _queue_superset_access_revocations(
                db,
                tenant_id=tenant_id,
                user_id=user_id,
                actor_user_id=actor_user_id,
                revocation_key=revocation_key,
            )
        )
        removed_credentials += _delete_user_instance_secrets(
            db,
            tenant_id=tenant_id,
            user_id=user_id,
        )
    return revocation_event_ids, removed_credentials


def _require_instance_context(
    db: Session,
    instance: SupersetInstance,
    *,
    allowed_statuses: set[Status],
) -> Tenant:
    if instance.status not in allowed_statuses:
        raise HTTPException(status_code=409, detail="Superset instance is not active")
    tenant = db.get(Tenant, instance.tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    if tenant.status != Status.active:
        raise HTTPException(status_code=409, detail="Tenant is not active")
    return tenant


def _require_active_instance_context(db: Session, instance: SupersetInstance) -> Tenant:
    return _require_instance_context(db, instance, allowed_statuses={Status.active})


def _require_secret_bootstrap_context(db: Session, instance: SupersetInstance) -> Tenant:
    return _require_instance_context(
        db,
        instance,
        allowed_statuses={Status.provisioning, Status.active},
    )


def _require_active_user(user: User) -> None:
    if user.status != Status.active:
        raise HTTPException(status_code=409, detail="User is not active")


def _visible_tenant_ids(db: Session, actor: Actor) -> set[int] | None:
    if has_global_super_admin(db, actor.user_id):
        return None
    rows = db.query(UserTenantRole.tenant_id).filter(UserTenantRole.user_id == actor.user_id).all()
    visible: set[int] = set()
    for (tenant_id,) in rows:
        visible.update(get_descendant_tenant_ids(db, tenant_id))
    return visible


def _require_global_super_admin(db: Session, actor: Actor) -> None:
    if not has_global_super_admin(db, actor.user_id):
        raise HTTPException(status_code=403, detail="Only Super Admin can use this operator endpoint")


def _apply_pagination(query, limit: int, offset: int):
    return query.offset(offset).limit(limit)


def _split_configured_hosts(raw_hosts: str) -> set[str]:
    return {host.strip().rstrip(".").lower() for host in raw_hosts.split(",") if host.strip()}


def _configured_data_source_hosts() -> set[str]:
    return _split_configured_hosts(get_settings().allowed_data_source_hosts)


def _configured_internal_data_source_hosts() -> set[str]:
    settings = get_settings()
    hosts = _split_configured_hosts(settings.blocked_data_source_hosts)
    database_host = urlsplit(settings.database_url).hostname
    if database_host:
        hosts.add(database_host.rstrip(".").lower())
    return hosts


def _redact_data_source_uri(sqlalchemy_uri: str) -> str:
    parsed = urlsplit(sqlalchemy_uri)
    hostname = parsed.hostname or ""
    if ":" in hostname and not hostname.startswith("["):
        hostname = f"[{hostname}]"
    hostport = hostname
    if parsed.port is not None:
        hostport = f"{hostport}:{parsed.port}"
    if parsed.username or parsed.password:
        hostport = f"***:***@{hostport}"
    return parsed._replace(netloc=hostport, query="", fragment="").geturl()


def _validate_data_source_uri(sqlalchemy_uri: str) -> None:
    parsed = urlsplit(sqlalchemy_uri)
    if not parsed.scheme or parsed.scheme.lower() not in ALLOWED_DATA_SOURCE_SCHEMES:
        raise HTTPException(status_code=422, detail="Unsupported data source URI scheme")

    hostname = parsed.hostname
    if not hostname:
        raise HTTPException(status_code=422, detail="Data source URI must include a hostname")

    normalized_host = hostname.rstrip(".").lower()
    if normalized_host in BLOCKED_DATA_SOURCE_HOSTS:
        raise HTTPException(status_code=422, detail="Data source host is not allowed")

    try:
        host_ip = ip_address(normalized_host)
    except ValueError:
        host_ip = None
    if host_ip:
        if (
            host_ip.is_loopback
            or host_ip.is_link_local
            or host_ip.is_unspecified
            or host_ip.is_multicast
            or host_ip.is_reserved
            or str(host_ip) in BLOCKED_DATA_SOURCE_IPS
        ):
            raise HTTPException(status_code=422, detail="Data source host is not allowed")

    allowed_hosts = _configured_data_source_hosts()
    internal_hosts = _configured_internal_data_source_hosts()
    if normalized_host in internal_hosts and normalized_host not in allowed_hosts:
        raise HTTPException(status_code=422, detail="Data source host targets an internal control-plane service")
    if allowed_hosts and normalized_host not in allowed_hosts:
        raise HTTPException(status_code=422, detail="Data source host is not in the allowlist")
    settings = get_settings()
    if settings.app_env.lower() in {"prod", "production"}:
        if not allowed_hosts:
            raise HTTPException(status_code=422, detail="Production data-source host allowlist is not configured")
        try:
            destination_port = parsed.port or 0
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Data source URI has an invalid port") from exc
        for address in _resolve_data_source_addresses(normalized_host, destination_port):
            if str(address) in BLOCKED_DATA_SOURCE_IPS:
                raise HTTPException(status_code=422, detail="Data source host resolved to a metadata service address")
            if address.is_link_local or address.is_unspecified or address.is_multicast or address.is_reserved:
                raise HTTPException(status_code=422, detail="Data source host resolved to a forbidden address")
            if (address.is_loopback or address.is_private) and normalized_host not in allowed_hosts:
                raise HTTPException(status_code=422, detail="Data source host resolved to an unapproved private address")


def _user_visible_tenant_ids(db: Session, user_id: int) -> set[int]:
    rows = db.query(UserTenantRole.tenant_id).filter(UserTenantRole.user_id == user_id).all()
    return {tenant_id for (tenant_id,) in rows}


def _require_tenant_visible(db: Session, actor: Actor, tenant: Tenant) -> None:
    visible_tenant_ids = _visible_tenant_ids(db, actor)
    if visible_tenant_ids is not None and tenant.id not in visible_tenant_ids:
        raise HTTPException(status_code=404, detail="Tenant not found")


def _require_user_visible_for_binding(db: Session, actor: Actor, user: User, action: str) -> None:
    if has_global_super_admin(db, actor.user_id):
        return
    actor_visible = _visible_tenant_ids(db, actor) or set()
    user_visible = _user_visible_tenant_ids(db, user.id)
    if actor_visible.intersection(user_visible):
        return
    if not user_visible:
        return
    raise HTTPException(status_code=404, detail="User not found")


def _resolve_instance_owner(db: Session, actor: Actor, tenant: Tenant, owner_user_id: int | None) -> int:
    resolved_owner_id = owner_user_id or actor.user_id
    owner = db.get(User, resolved_owner_id)
    if not owner:
        raise HTTPException(status_code=404, detail="Owner user not found")
    if owner.status != Status.active:
        raise HTTPException(status_code=409, detail="Owner user is not active")
    if not has_global_super_admin(db, actor.user_id) and get_highest_scope_rank(db, owner.id, tenant.id) is None:
        raise HTTPException(status_code=403, detail="Owner user is outside the target tenant scope")
    return owner.id


def _validate_tenant_owner(db: Session, actor: Actor, owner_user_id: int | None, scope_tenant_id: int | None) -> int | None:
    if owner_user_id is None:
        return None
    owner = db.get(User, owner_user_id)
    if not owner:
        raise HTTPException(status_code=404, detail="Owner user not found")
    if owner.status != Status.active:
        raise HTTPException(status_code=409, detail="Owner user is not active")
    if scope_tenant_id is not None and not has_global_super_admin(db, actor.user_id):
        if get_highest_scope_rank(db, owner.id, scope_tenant_id) is None:
            raise HTTPException(status_code=403, detail="Owner user is outside the target tenant scope")
    return owner.id


def _require_instance_visible(db: Session, actor: Actor, instance: SupersetInstance, action: str) -> None:
    visible_tenant_ids = _visible_tenant_ids(db, actor)
    if visible_tenant_ids is not None and instance.tenant_id not in visible_tenant_ids:
        raise HTTPException(status_code=404, detail="Instance not found")


@router.get("/auth/oidc/login", tags=["public"])
def oidc_login(
    next_path: str | None = Query(default=None, alias="next", max_length=2048),
):
    settings = get_settings()
    if not settings.oidc_enabled:
        raise HTTPException(status_code=404, detail="OIDC login is not enabled")
    try:
        authorization_url, flow_cookie = build_authorization_request(settings, next_path=next_path)
    except (OIDCAuthenticationError, ValueError):
        record_auth_failure("oidc_discovery_failed")
        raise HTTPException(status_code=503, detail="Identity provider is unavailable")
    response = RedirectResponse(authorization_url, status_code=302)
    response.set_cookie(
        OIDC_FLOW_COOKIE,
        flow_cookie,
        max_age=600,
        path=OIDC_CALLBACK_PATH,
        secure=settings.app_env.lower() in {"prod", "production"},
        httponly=True,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/auth/oidc/callback", tags=["public"])
def oidc_callback(
    request: Request,
    code: str | None = Query(default=None, max_length=4096),
    state: str | None = Query(default=None, max_length=512),
    error: str | None = Query(default=None, max_length=255),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    if not settings.oidc_enabled:
        raise HTTPException(status_code=404, detail="OIDC login is not enabled")
    flow_cookie = request.cookies.get(OIDC_FLOW_COOKIE)
    if error or not flow_cookie or not code or not state:
        record_auth_failure("oidc_callback_rejected")
        raise HTTPException(status_code=401, detail="OIDC login failed")
    try:
        claims, next_path = complete_authorization(
            settings,
            flow_cookie=flow_cookie,
            state=state,
            code=code,
        )
        user = (
            db.query(User)
            .filter(User.external_identity_id == claims["sub"], User.status == Status.active)
            .first()
        )
        if user is None:
            raise OIDCAuthenticationError("OIDC subject is not an active control-plane user")
        session_token, expires_at = issue_browser_session(
            settings,
            subject=claims["sub"],
            identity_expires_at=claims["exp"],
        )
    except (OIDCAuthenticationError, TypeError, ValueError):
        record_auth_failure("oidc_callback_validation_failed")
        raise HTTPException(status_code=401, detail="OIDC login failed")

    record_audit_event(
        db,
        action="auth.oidc_login",
        target_type="user",
        target_id=str(user.id),
        actor_user_id=user.id,
        payload={"identity_provider": settings.oidc_issuer_url},
        commit=False,
    )
    db.commit()
    response = RedirectResponse(next_path, status_code=303)
    secure_cookie = settings.app_env.lower() in {"prod", "production"}
    response.set_cookie(
        BROWSER_SESSION_COOKIE,
        session_token,
        max_age=max(0, expires_at - int(time.time())),
        path="/",
        secure=secure_cookie,
        httponly=True,
        samesite="lax",
    )
    response.delete_cookie(
        OIDC_FLOW_COOKIE,
        path=OIDC_CALLBACK_PATH,
        secure=secure_cookie,
        httponly=True,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/auth/session", tags=["public"])
def current_browser_session(actor: Actor = Depends(get_current_actor)):
    return {
        "id": actor.user.id,
        "email": actor.user.email,
        "display_name": actor.user.display_name,
        "status": actor.user.status.value,
        "auth_mode": "browser_session" if actor.session_id else "development",
    }


@router.post("/auth/logout", status_code=204, tags=["public"])
def logout_current_session(
    response: Response,
    db: Session = Depends(get_db),
    actor: Actor = Depends(get_current_actor),
):
    if actor.session_id and actor.session_expires_at:
        existing = db.query(RevokedSession).filter(RevokedSession.jti == actor.session_id).first()
        if not existing:
            db.add(
                RevokedSession(
                    jti=actor.session_id,
                    user_id=actor.user_id,
                    expires_at=datetime.fromtimestamp(actor.session_expires_at, tz=UTC),
                )
            )
            record_audit_event(
                db,
                action="auth.session_revoked",
                target_type="session",
                target_id=hashlib.sha256(actor.session_id.encode("utf-8")).hexdigest(),
                actor_user_id=actor.user_id,
                payload={"reason": "logout"},
                commit=False,
            )
            db.commit()
    settings = get_settings()
    response.delete_cookie(
        BROWSER_SESSION_COOKIE,
        path="/",
        secure=settings.app_env.lower() in {"prod", "production"},
        httponly=True,
        samesite="lax",
    )
    return None


@router.get("/health", tags=["public"])
def health():
    return {"status": "ok"}


@router.post("/users", response_model=UserRead, status_code=201, tags=["tenant-admin"])
def create_user(payload: UserCreate, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    if not has_global_super_admin(db, actor.user_id):
        raise HTTPException(status_code=403, detail="Only Super Admin can create users")
    if get_settings().app_env.lower() in {"prod", "production"} and not payload.external_identity_id:
        raise HTTPException(status_code=422, detail="external_identity_id is required for production users")
    if db.query(User).filter(User.email == payload.email).first():
        raise HTTPException(status_code=409, detail="User email already exists")
    if payload.external_identity_id and db.query(User).filter(User.external_identity_id == payload.external_identity_id).first():
        raise HTTPException(status_code=409, detail="External identity already belongs to a user")
    user = User(**payload.model_dump(), created_by=actor.user_id)
    db.add(user)
    db.flush()
    db.refresh(user)
    record_audit_event(db, action="user.created", target_type="user", target_id=user.id, actor_user_id=actor.user_id, payload={"email": user.email}, commit=False)
    db.commit()
    return user


@router.get("/users", response_model=list[UserRead], tags=["tenant-admin"])
def list_users(q: str | None = Query(None, min_length=1, max_length=120), limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0), db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    visible_tenant_ids = _visible_tenant_ids(db, actor)
    if visible_tenant_ids is None:
        query = db.query(User)
        if q:
            pattern = f"%{q}%"
            query = query.filter(or_(User.email.ilike(pattern), User.display_name.ilike(pattern)))
        return _apply_pagination(query.order_by(User.id), limit, offset).all()
    query = (
        db.query(User)
        .outerjoin(UserTenantRole, UserTenantRole.user_id == User.id)
        .filter((User.id == actor.user_id) | (UserTenantRole.tenant_id.in_(visible_tenant_ids)))
        .distinct()
        .order_by(User.id)
    )
    if q:
        pattern = f"%{q}%"
        query = query.filter(or_(User.email.ilike(pattern), User.display_name.ilike(pattern)))
    return _apply_pagination(query, limit, offset).all()


@router.patch("/users/{user_id}/status", response_model=UserRead, tags=["platform-admin"])
def update_user_status(
    user_id: int,
    payload: UserStatusUpdate,
    db: Session = Depends(get_db),
    actor: Actor = Depends(get_current_actor),
):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    _require_global_super_admin(db, actor)
    if user.status == Status.deleted:
        raise HTTPException(status_code=409, detail="Deleted users cannot be reactivated")
    next_status = Status(payload.status)
    if next_status == user.status:
        return user
    if next_status != Status.active and has_global_super_admin(db, user.id):
        active_global_super_admins = (
            db.query(User.id)
            .join(UserTenantRole, UserTenantRole.user_id == User.id)
            .join(PlatformRole, UserTenantRole.role_id == PlatformRole.id)
            .filter(
                User.status == Status.active,
                PlatformRole.level_rank >= 100,
            )
            .distinct()
            .count()
        )
        if active_global_super_admins <= 1:
            raise HTTPException(status_code=409, detail="At least one active global Super Admin is required")
    revocation_event_ids: list[int] = []
    removed_credentials = 0
    if next_status != Status.active:
        revocation_event_ids, removed_credentials = _queue_user_status_revocations(
            db,
            user_id=user.id,
            actor_user_id=actor.user_id,
            status=next_status,
        )
    previous_status = user.status.value
    user.status = next_status
    db.flush()
    record_audit_event(
        db,
        action="user.status_updated",
        target_type="user",
        target_id=user.id,
        actor_user_id=actor.user_id,
        payload={
            "previous_status": previous_status,
            "next_status": next_status.value,
            "removed_superset_credentials": removed_credentials,
            "superset_revocation_event_ids": revocation_event_ids,
        },
        commit=False,
    )
    db.commit()
    db.refresh(user)
    return user


@router.post("/tenants", response_model=TenantRead, status_code=201, tags=["tenant-admin"])
def create_tenant(payload: TenantCreate, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    if db.query(Tenant).filter(Tenant.slug == payload.slug).first():
        raise HTTPException(status_code=409, detail="Tenant slug already exists")
    if payload.parent_tenant_id is None:
        if not has_global_super_admin(db, actor.user_id):
            raise HTTPException(status_code=403, detail="Only Super Admin can create root tenants")
    elif not db.get(Tenant, payload.parent_tenant_id):
        raise HTTPException(status_code=404, detail="Parent tenant not found")
    elif (
        (visible_tenant_ids := _visible_tenant_ids(db, actor)) is not None
        and payload.parent_tenant_id not in visible_tenant_ids
    ):
        raise HTTPException(status_code=404, detail="Parent tenant not found")
    elif db.get(Tenant, payload.parent_tenant_id).status != Status.active:
        raise HTTPException(status_code=409, detail="Parent tenant is not active")
    elif not can_manage_tenant(db, actor.user_id, payload.parent_tenant_id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot manage the parent tenant")
    _validate_tenant_owner(db, actor, payload.owner_user_id, payload.parent_tenant_id)
    tenant = Tenant(**payload.model_dump(), created_by=actor.user_id)
    db.add(tenant)
    db.flush()
    db.refresh(tenant)
    record_audit_event(db, action="tenant.created", target_type="tenant", target_id=tenant.id, actor_user_id=actor.user_id, tenant_id=tenant.id, payload={"slug": tenant.slug}, commit=False)
    db.commit()
    return tenant


@router.get("/tenants", response_model=list[TenantRead], tags=["tenant-admin"])
def list_tenants(q: str | None = Query(None, min_length=1, max_length=120), limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0), db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    query = db.query(Tenant).filter(Tenant.status != Status.deleted)
    visible_tenant_ids = _visible_tenant_ids(db, actor)
    if visible_tenant_ids is not None:
        if not visible_tenant_ids:
            return []
        query = query.filter(Tenant.id.in_(visible_tenant_ids))
    if q:
        pattern = f"%{q}%"
        query = query.filter(or_(Tenant.name.ilike(pattern), Tenant.slug.ilike(pattern)))
    return _apply_pagination(query.order_by(Tenant.id), limit, offset).all()


@router.patch("/tenants/{tenant_id}/status", response_model=TenantRead, tags=["tenant-admin"])
def update_tenant_status(
    tenant_id: int,
    payload: TenantStatusUpdate,
    db: Session = Depends(get_db),
    actor: Actor = Depends(get_current_actor),
):
    tenant = db.get(Tenant, tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    _require_tenant_visible(db, actor, tenant)
    if not can_manage_tenant(db, actor.user_id, tenant.id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot update this tenant")
    if tenant.status == Status.deleted:
        raise HTTPException(status_code=409, detail="Deleted tenants cannot be reactivated")
    next_status = Status(payload.status)
    if next_status == tenant.status:
        return tenant
    if next_status == Status.active and tenant.parent_tenant_id:
        parent = db.get(Tenant, tenant.parent_tenant_id)
        if not parent or parent.status != Status.active:
            raise HTTPException(status_code=409, detail="Parent tenant is not active")
    revocation_event_ids: list[int] = []
    removed_credentials = 0
    if next_status != Status.active:
        revocation_event_ids, removed_credentials = _queue_tenant_status_revocations(
            db,
            tenant_id=tenant.id,
            actor_user_id=actor.user_id,
            status=next_status,
        )
    previous_status = tenant.status.value
    tenant.status = next_status
    db.flush()
    record_audit_event(
        db,
        action="tenant.status_updated",
        target_type="tenant",
        target_id=tenant.id,
        actor_user_id=actor.user_id,
        tenant_id=tenant.id,
        payload={
            "previous_status": previous_status,
            "next_status": next_status.value,
            "removed_superset_credentials": removed_credentials,
            "superset_revocation_event_ids": revocation_event_ids,
        },
        commit=False,
    )
    db.commit()
    db.refresh(tenant)
    return tenant


@router.delete("/tenants/{tenant_id}", response_model=TenantRead, tags=["tenant-admin"])
def delete_tenant(tenant_id: int, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    tenant = db.get(Tenant, tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    _require_tenant_visible(db, actor, tenant)
    if not can_manage_tenant(db, actor.user_id, tenant.id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot delete this tenant")
    if tenant.status == Status.deleted:
        raise HTTPException(status_code=400, detail="Tenant is already deleted")

    active_children = (
        db.query(Tenant.id)
        .filter(Tenant.parent_tenant_id == tenant.id, Tenant.status != Status.deleted)
        .first()
    )
    if active_children:
        raise HTTPException(status_code=409, detail="Delete child organizations before deleting this organization")

    active_instances = (
        db.query(SupersetInstance.id)
        .filter(SupersetInstance.tenant_id == tenant.id, SupersetInstance.status != Status.deleted)
        .first()
    )
    if active_instances:
        raise HTTPException(status_code=409, detail="Delete this organization's instances before deleting the organization")

    removed_assignments = db.query(UserTenantRole).filter(UserTenantRole.tenant_id == tenant.id).delete(synchronize_session=False)
    original_slug = tenant.slug
    tenant.slug = _released_deleted_tenant_slug(db, tenant)
    tenant.status = Status.deleted
    db.flush()
    db.refresh(tenant)
    record_audit_event(
        db,
        action="tenant.deleted",
        target_type="tenant",
        target_id=tenant.id,
        actor_user_id=actor.user_id,
        tenant_id=tenant.id,
        payload={"slug": original_slug, "released_slug": tenant.slug, "removed_role_assignments": removed_assignments},
        commit=False,
    )
    db.commit()
    return tenant


@router.post("/instances", response_model=InstanceRead, status_code=201, tags=["tenant-admin"])
def register_instance(payload: InstanceCreate, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    tenant = db.get(Tenant, payload.tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    _require_tenant_visible(db, actor, tenant)
    if not can_manage_tenant(db, actor.user_id, tenant.id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot register instances for this tenant")
    instance_data = payload.model_dump()
    instance_data["owner_user_id"] = _resolve_instance_owner(db, actor, tenant, payload.owner_user_id)
    instance = SupersetInstance(**instance_data)
    db.add(instance)
    db.flush()
    db.refresh(instance)
    record_audit_event(db, action="instance.registered", target_type="superset_instance", target_id=instance.id, actor_user_id=actor.user_id, tenant_id=instance.tenant_id, payload={"url": instance.url}, commit=False)
    db.commit()
    return instance


@router.get("/instances", response_model=list[InstanceRead], tags=["tenant-admin"])
def list_instances(q: str | None = Query(None, min_length=1, max_length=120), limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0), db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    query = db.query(SupersetInstance).filter(SupersetInstance.status != Status.deleted)
    visible_tenant_ids = _visible_tenant_ids(db, actor)
    if visible_tenant_ids is not None:
        if not visible_tenant_ids:
            return []
        query = query.filter(SupersetInstance.tenant_id.in_(visible_tenant_ids))
    if q:
        pattern = f"%{q}%"
        query = query.filter(
            or_(
                SupersetInstance.url.ilike(pattern),
                SupersetInstance.deployment_type.ilike(pattern),
                SupersetInstance.version.ilike(pattern),
            )
        )
    return _apply_pagination(query.order_by(SupersetInstance.id), limit, offset).all()


@router.delete("/instances/{instance_id}", response_model=InstanceRead, tags=["tenant-admin"])
def delete_instance(instance_id: int, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    instance = db.get(SupersetInstance, instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    _require_instance_visible(db, actor, instance, "manage")
    if not can_manage_tenant(db, actor.user_id, instance.tenant_id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot delete this instance")
    if instance.status == Status.deleted:
        raise HTTPException(status_code=400, detail="Instance is already deleted")

    tenant = db.get(Tenant, instance.tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")

    previous_status = instance.status.value if isinstance(instance.status, Status) else str(instance.status)
    try:
        resource_slug = _deprovision_instance_resources(instance, tenant)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to stop instance containers: {exc}") from exc

    instance.status = Status.deleted
    instance.allocated_port = None
    instance.allocated_redis_db = None
    removed_secrets = _delete_instance_secrets(db, instance)
    db.commit()
    db.refresh(instance)
    record_audit_event(
        db,
        action="instance.deleted",
        target_type="superset_instance",
        target_id=instance.id,
        actor_user_id=actor.user_id,
        tenant_id=instance.tenant_id,
        payload={"url": instance.url, "previous_status": previous_status, "instance_slug": resource_slug, "removed_secrets": removed_secrets},
    )
    return instance


def _issue_instance_service_token(
    instance_id: int,
    *,
    rotate: bool,
    db: Session,
    actor: Actor,
) -> ServiceTokenIssueResponse:
    _require_global_super_admin(db, actor)
    instance = db.get(SupersetInstance, instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    tenant = _require_instance_context(
        db,
        instance,
        allowed_statuses={Status.provisioning, Status.active},
    )
    now = utc_now()
    current_tokens = (
        db.query(ServiceToken)
        .filter(
            ServiceToken.instance_id == instance.id,
            ServiceToken.revoked_at.is_(None),
            ServiceToken.expires_at > now,
        )
        .all()
    )
    if current_tokens and not rotate:
        raise HTTPException(status_code=409, detail="An active service token already exists; use the rotate endpoint")
    issued = None
    secret = None
    try:
        for current in current_tokens:
            current.revoked_at = now
        issued = issue_service_token(instance=instance, tenant=tenant, settings=get_settings())
        secret = store_superset_service_token(
            db,
            instance=instance,
            token=issued.token,
            actor_user_id=actor.user_id,
            commit=False,
        )
        db.add(
            ServiceToken(
                instance_id=instance.id,
                tenant_id=tenant.id,
                jti=issued.jti,
                expires_at=issued.expires_at,
                created_by=actor.user_id,
            )
        )
        record_audit_event(
            db,
            action="service_token.rotated" if current_tokens else "service_token.issued",
            target_type="superset_instance",
            target_id=instance.id,
            actor_user_id=actor.user_id,
            tenant_id=tenant.id,
            payload={
                "instance_id": instance.id,
                "rotated": bool(current_tokens),
                "jti_sha256": hashlib.sha256(issued.jti.encode("utf-8")).hexdigest(),
                "expires_at": issued.expires_at.isoformat(),
            },
            commit=False,
        )
        db.commit()
    except HTTPException:
        raise
    except Exception as exc:
        db.rollback()
        if secret is not None:
            try:
                delete_secret_reference(secret.ciphertext)
            except Exception:
                log.error("Failed to clean up an uncommitted service-token secret")
        log.error("Service-token issuance failed: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Service token could not be issued") from exc
    return ServiceTokenIssueResponse(
        instance_id=instance.id,
        tenant_id=tenant.id,
        token=issued.token,
        expires_at=issued.expires_at,
        rotated=bool(current_tokens),
    )


@router.post("/instances/{instance_id}/service-token", response_model=ServiceTokenIssueResponse, status_code=201, tags=["platform-admin"])
def issue_instance_service_token(
    instance_id: int,
    db: Session = Depends(get_db),
    actor: Actor = Depends(get_current_actor),
):
    return _issue_instance_service_token(instance_id, rotate=False, db=db, actor=actor)


@router.post("/instances/{instance_id}/service-token/rotate", response_model=ServiceTokenIssueResponse, tags=["platform-admin"])
def rotate_instance_service_token(
    instance_id: int,
    db: Session = Depends(get_db),
    actor: Actor = Depends(get_current_actor),
):
    return _issue_instance_service_token(instance_id, rotate=True, db=db, actor=actor)


@router.get("/instances/{instance_id}/health", tags=["tenant-admin"])
def instance_health(instance_id: int, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    instance = db.get(SupersetInstance, instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    _require_instance_visible(db, actor, instance, "view")
    client = SupersetClient(instance.url)
    try:
        return {"instance_id": instance.id, "base_url": instance.url, "health": client.health()}
    except SupersetClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/instances/{instance_id}/provisioning-job", tags=["tenant-admin"])
def provisioning_job_status(instance_id: int, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    instance = db.get(SupersetInstance, instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    _require_instance_visible(db, actor, instance, "view")
    job = db.query(ProvisioningJob).filter(ProvisioningJob.instance_id == instance.id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Provisioning job not found")
    return {
        "id": job.id,
        "instance_id": job.instance_id,
        "tenant_id": job.tenant_id,
        "status": job.status,
        "current_step": job.current_step,
        "attempt_count": job.attempt_count,
        "last_error": job.last_error,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "completed_at": job.completed_at,
        "lease_expires_at": job.lease_expires_at,
    }


@router.post("/instances/{instance_id}/activate-if-healthy", response_model=InstanceRead, tags=["tenant-admin"])
def activate_instance_if_healthy(instance_id: int, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    instance = db.get(SupersetInstance, instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    _require_instance_visible(db, actor, instance, "manage")
    if not can_manage_tenant(db, actor.user_id, instance.tenant_id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot activate this instance")
    client = SupersetClient(instance.url)
    try:
        client.health()
    except SupersetClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    instance.status = Status.active
    db.flush()
    db.refresh(instance)
    record_audit_event(
        db,
        action="instance.activated",
        target_type="superset_instance",
        target_id=instance.id,
        actor_user_id=actor.user_id,
        tenant_id=instance.tenant_id,
        payload={"url": instance.url},
        commit=False,
    )
    db.commit()
    return instance


@router.post("/instances/{instance_id}/lifecycle", response_model=InstanceRead, tags=["tenant-admin"])
def update_instance_lifecycle(
    instance_id: int,
    payload: InstanceLifecycleUpdate,
    db: Session = Depends(get_db),
    actor: Actor = Depends(get_current_actor),
):
    instance = db.get(SupersetInstance, instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    _require_instance_visible(db, actor, instance, "manage")
    if not can_manage_tenant(db, actor.user_id, instance.tenant_id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot update this instance")
    try:
        next_status = Status(payload.status)
    except ValueError as exc:
        allowed = [status.value for status in Status]
        raise HTTPException(status_code=422, detail={"message": "Invalid lifecycle status", "allowed": allowed}) from exc
    current_status = instance.status if isinstance(instance.status, Status) else Status(instance.status)
    if next_status == current_status:
        return instance
    allowed_transitions = allowed_instance_transitions(current_status)
    if next_status not in allowed_transitions:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Invalid instance lifecycle transition",
                "current_status": current_status.value,
                "requested_status": next_status.value,
                "allowed": sorted(status.value for status in allowed_transitions),
            },
        )
    previous_status = current_status.value
    docker_action = None
    resource_slug = None
    removed_secrets = 0
    revoked_service_tokens = 0
    if instance.deployment_type == "docker" and next_status in {Status.active, Status.suspended, Status.disabled, Status.deleted}:
        tenant = db.get(Tenant, instance.tenant_id)
        if not tenant:
            raise HTTPException(status_code=404, detail="Tenant not found")
        resource_slug = _resource_slug_from_metadata_ref(instance, tenant)
        provisioner = DockerProvisioner()
        try:
            if next_status == Status.active:
                provisioner.start(resource_slug)
                docker_action = "started"
            elif next_status == Status.deleted:
                provisioner.deprovision(resource_slug)
                docker_action = "deprovisioned"
            else:
                provisioner.stop(resource_slug)
                docker_action = "stopped"
        except Exception as exc:
            if next_status == Status.active:
                verb = "start"
            elif next_status == Status.deleted:
                verb = "deprovision"
            else:
                verb = "stop"
            raise HTTPException(status_code=500, detail=f"Failed to {verb} Docker stack: {exc}") from exc

    instance.status = next_status
    if next_status in {Status.suspended, Status.disabled, Status.deleted}:
        revoked_service_tokens = _revoke_instance_service_tokens(db, instance.id)
    if next_status == Status.deleted:
        instance.allocated_port = None
        instance.allocated_redis_db = None
        removed_secrets = _delete_instance_secrets(db, instance)
    db.commit()
    db.refresh(instance)
    audit_payload = {"previous_status": previous_status, "next_status": next_status.value}
    if docker_action:
        audit_payload.update({"docker_action": docker_action, "instance_slug": resource_slug})
    if removed_secrets:
        audit_payload["removed_secrets"] = removed_secrets
    if revoked_service_tokens:
        audit_payload["revoked_service_tokens"] = revoked_service_tokens
    record_audit_event(
        db,
        action="instance.lifecycle_updated",
        target_type="superset_instance",
        target_id=instance.id,
        actor_user_id=actor.user_id,
        tenant_id=instance.tenant_id,
        payload=audit_payload,
    )
    return instance


@router.post("/instances/{instance_id}/health-checks", response_model=InstanceHealthCheckRead, status_code=201, tags=["tenant-admin"])
def record_instance_health_check(instance_id: int, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    instance = db.get(SupersetInstance, instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    _require_instance_visible(db, actor, instance, "manage")
    if not can_manage_tenant(db, actor.user_id, instance.tenant_id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot check this instance")
    client = SupersetClient(instance.url)
    started = time.monotonic()
    try:
        detail = client.health()
        status = "ok"
    except SupersetClientError as exc:
        detail = {"error": str(exc)}
        status = "error"
    latency_ms = int((time.monotonic() - started) * 1000)
    check = InstanceHealthCheck(
        instance_id=instance.id,
        tenant_id=instance.tenant_id,
        status=status,
        latency_ms=latency_ms,
        detail_json=json.dumps(detail, sort_keys=True),
    )
    db.add(check)
    db.commit()
    db.refresh(check)
    return check


@router.get("/instances/{instance_id}/health-checks", response_model=list[InstanceHealthCheckRead], tags=["tenant-admin"])
def list_instance_health_checks(instance_id: int, limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0), db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    instance = db.get(SupersetInstance, instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    _require_instance_visible(db, actor, instance, "view")
    query = (
        db.query(InstanceHealthCheck)
        .filter(InstanceHealthCheck.instance_id == instance.id)
        .order_by(InstanceHealthCheck.checked_at.desc())
    )
    return _apply_pagination(query, limit, offset).all()


@router.get("/roles", tags=["tenant-admin"])
def list_roles(db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    return db.query(PlatformRole).order_by(PlatformRole.level_rank).all()


@router.post("/role-assignments", response_model=RoleAssignmentRead, status_code=201, tags=["tenant-admin"])
def assign_role(payload: RoleAssignmentCreate, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    user = db.get(User, payload.user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    _require_user_visible_for_binding(db, actor, user, "assign roles to")
    tenant = db.get(Tenant, payload.tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    _require_tenant_visible(db, actor, tenant)
    role = db.get(PlatformRole, payload.role_id)
    if not role:
        raise HTTPException(status_code=404, detail="Role not found")
    if not can_assign_role(db, actor.user_id, payload.tenant_id, role):
        raise HTTPException(status_code=403, detail="Actor cannot assign equal or higher roles in this tenant scope")

    existing = (
        db.query(UserTenantRole)
        .filter(
            UserTenantRole.user_id == payload.user_id,
            UserTenantRole.tenant_id == payload.tenant_id,
            UserTenantRole.role_id == payload.role_id,
        )
        .first()
    )
    if existing:
        raise HTTPException(status_code=409, detail="Role assignment already exists")

    assignment = UserTenantRole(**payload.model_dump(exclude={"assigned_by"}), assigned_by=actor.user_id)
    db.add(assignment)
    db.flush()
    db.refresh(assignment)
    record_audit_event(
        db,
        action="role.assigned",
        target_type="user_tenant_role",
        target_id=assignment.id,
        actor_user_id=actor.user_id,
        tenant_id=payload.tenant_id,
        payload={"user_id": payload.user_id, "role_id": payload.role_id},
        commit=False,
    )
    db.commit()
    return assignment


@router.get("/role-assignments", response_model=list[RoleAssignmentRead], tags=["tenant-admin"])
def list_role_assignments(q: str | None = Query(None, min_length=1, max_length=120), limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0), db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    query = db.query(UserTenantRole)
    visible_tenant_ids = _visible_tenant_ids(db, actor)
    if visible_tenant_ids is not None:
        if not visible_tenant_ids:
            return []
        query = query.filter(UserTenantRole.tenant_id.in_(visible_tenant_ids))
    if q and q.isdigit():
        value = int(q)
        query = query.filter(
            or_(
                UserTenantRole.user_id == value,
                UserTenantRole.tenant_id == value,
                UserTenantRole.role_id == value,
            )
        )
    return _apply_pagination(query.order_by(UserTenantRole.id), limit, offset).all()


@router.delete("/role-assignments/{assignment_id}", tags=["tenant-admin"])
def delete_role_assignment(assignment_id: int, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    assignment = db.get(UserTenantRole, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="Role assignment not found")
    tenant = db.get(Tenant, assignment.tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    _require_tenant_visible(db, actor, tenant)
    role = db.get(PlatformRole, assignment.role_id)
    if not role:
        raise HTTPException(status_code=404, detail="Role not found")
    if not can_assign_role(db, actor.user_id, assignment.tenant_id, role):
        raise HTTPException(status_code=403, detail="Actor cannot delete equal or higher roles in this tenant scope")

    remaining_assignments = (
        db.query(UserTenantRole)
        .filter(
            UserTenantRole.user_id == assignment.user_id,
            UserTenantRole.tenant_id == assignment.tenant_id,
            UserTenantRole.id != assignment.id,
        )
        .count()
    )
    removed_user_secrets = 0
    revocation_event_ids: list[int] = []
    if remaining_assignments == 0:
        revocation_event_ids = _queue_superset_access_revocations(
            db,
            tenant_id=assignment.tenant_id,
            user_id=assignment.user_id,
            actor_user_id=actor.user_id,
            revocation_key=str(assignment.id),
        )
        removed_user_secrets = _delete_user_instance_secrets(
            db, tenant_id=assignment.tenant_id, user_id=assignment.user_id
        )
    payload = {
        "user_id": assignment.user_id,
        "tenant_id": assignment.tenant_id,
        "role_id": assignment.role_id,
        "removed_superset_credentials": removed_user_secrets,
        "superset_revocation_event_ids": revocation_event_ids,
    }
    db.delete(assignment)
    db.flush()
    record_audit_event(
        db,
        action="role.deleted",
        target_type="user_tenant_role",
        target_id=assignment_id,
        actor_user_id=actor.user_id,
        tenant_id=payload["tenant_id"],
        payload=payload,
        commit=False,
    )
    db.commit()
    return {"id": assignment_id, "deleted": True}


@router.post(
    "/provisioning/dry-run",
    tags=["tenant-admin"],
    dependencies=[Depends(require_non_production_route)],
    include_in_schema=False,
)
def provisioning_dry_run(payload: ProvisioningDryRunRequest, actor: Actor = Depends(get_current_actor)):
    provisioner = SupersetProvisioner()
    plan = provisioner.build_plan(tenant_slug=payload.tenant_slug, deployment_type=payload.deployment_type)
    return provisioner.dry_run(plan)


@router.get("/superset/security-context/{tenant_slug}", tags=["service-only"])
def superset_security_context(tenant_slug: str, db: Session = Depends(get_db), service_identity: bool | ServiceIdentity = Depends(require_service_api_key)):
    bound_instance: SupersetInstance | None = None
    if isinstance(service_identity, ServiceIdentity) and service_identity.tenant_slug != tenant_slug:
        raise HTTPException(status_code=404, detail="Tenant not found")
    tenant = db.query(Tenant).filter(Tenant.slug == tenant_slug, Tenant.status == Status.active).first()
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    if isinstance(service_identity, ServiceIdentity):
        bound_instance = (
            db.query(SupersetInstance)
            .filter(
                SupersetInstance.id == service_identity.instance_id,
                SupersetInstance.tenant_id == tenant.id,
                SupersetInstance.status.in_((Status.provisioning, Status.active)),
            )
            .first()
        )
        if not bound_instance:
            raise HTTPException(status_code=404, detail="Tenant not found")
    roles = db.query(PlatformRole).order_by(PlatformRole.level_rank.desc()).all()
    role_mappings = {
        role.name: {
            "platform_role_id": role.id,
            "platform_role_rank": role.level_rank,
            "tenant_role_name": tenant_role_name(tenant_slug=tenant.slug, platform_role_name=role.name),
            "base_superset_role": BASE_ROLE_BY_PLATFORM_ROLE.get(role.name, "Gamma"),
        }
        for role in roles
    }
    return {
        "tenant": {
            "id": tenant.id,
            "slug": tenant.slug,
            "name": tenant.name,
            "status": tenant.status.value if isinstance(tenant.status, Status) else str(tenant.status),
        },
        "instance": (
            {
                "id": bound_instance.id,
                "status": bound_instance.status.value if isinstance(bound_instance.status, Status) else str(bound_instance.status),
            }
            if bound_instance is not None
            else None
        ),
        "role_mappings": role_mappings,
        "auth": {
            "role_claim_keys": ["superset_roles", "roles", "groups"],
            "tenant_claim_keys": ["tenant", "tenant_slug", "organization"],
        },
        "feature_flags": {
            "DASHBOARD_RBAC": True,
            "EMBEDDED_SUPERSET": True,
        },
    }


@router.post(
    "/superset/health",
    tags=["platform-admin"],
    dependencies=[Depends(require_non_production_route)],
    include_in_schema=False,
)
def superset_health(payload: SupersetHealthRequest, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    _require_global_super_admin(db, actor)
    client = SupersetClient(payload.base_url)
    try:
        return {"base_url": payload.base_url, "health": client.health()}
    except SupersetClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post(
    "/superset/login-probe",
    tags=["platform-admin"],
    dependencies=[Depends(require_non_production_route)],
    include_in_schema=False,
)
def superset_login_probe(payload: SupersetLoginProbeRequest, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    _require_global_super_admin(db, actor)
    client = SupersetClient(payload.base_url)
    credentials = SupersetCredentials(
        base_url=payload.base_url,
        username=payload.username,
        password=payload.password,
        provider=payload.provider,
    )
    try:
        access_token = client.login(credentials)
        csrf_token = client.csrf_token(access_token)
        me = client.get_current_user(access_token)
        return {"base_url": payload.base_url, "access_token_ok": True, "csrf_token_ok": bool(csrf_token), "me": me}
    except SupersetClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post(
    "/superset/admin-probe",
    tags=["platform-admin"],
    dependencies=[Depends(require_non_production_route)],
    include_in_schema=False,
)
def superset_admin_probe(payload: SupersetAdminProbeRequest, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    _require_global_super_admin(db, actor)
    client = SupersetClient(payload.base_url)
    credentials = SupersetCredentials(
        base_url=payload.base_url,
        username=payload.username,
        password=payload.password,
        provider=payload.provider,
    )
    try:
        access_token = client.login(credentials)
        result = {
            "base_url": payload.base_url,
            "access_token_ok": True,
            "csrf_token_ok": bool(client.csrf_token(access_token)),
            "me": client.get_current_user(access_token),
        }
        if payload.include_roles:
            result["roles"] = client.list_roles(access_token)
        if payload.include_users:
            result["users"] = client.list_users(access_token)
        return result
    except SupersetClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/secrets", response_model=list[SecretRead], tags=["tenant-admin"])
def list_secrets(q: str | None = Query(None, min_length=1, max_length=120), limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0), db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    query = db.query(Secret)
    visible_tenant_ids = _visible_tenant_ids(db, actor)
    if visible_tenant_ids is not None:
        if not visible_tenant_ids:
            return []
        query = query.filter(
            Secret.tenant_id.in_(visible_tenant_ids),
            Secret.name != "control_plane_service_token",
        )
    if q:
        pattern = f"%{q}%"
        query = query.filter(or_(Secret.name.ilike(pattern), Secret.target_type.ilike(pattern), Secret.target_id.ilike(pattern)))
    return _apply_pagination(query.order_by(Secret.id.desc()), limit, offset).all()


@router.post(
    "/secrets/re-encrypt-local",
    tags=["platform-admin"],
    dependencies=[Depends(require_non_production_route)],
    include_in_schema=False,
)
def reencrypt_local_secret_values(
    db: Session = Depends(get_db),
    actor: Actor = Depends(get_current_actor),
):
    _require_global_super_admin(db, actor)
    try:
        rotated = bulk_reencrypt_local_secrets(db, commit=False)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        record_audit_event(
            db,
            action="secret.bulk_reencrypted",
            target_type="secret_store",
            target_id="local",
            actor_user_id=actor.user_id,
            payload={"rotated_count": rotated},
            commit=False,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"rotated": rotated}


@router.post("/secrets/superset-admin", response_model=SecretRead, status_code=201, tags=["tenant-admin"])
def create_superset_admin_secret(
    payload: SupersetAdminSecretCreate,
    db: Session = Depends(get_db),
    actor: Actor = Depends(get_current_actor),
):
    instance = db.get(SupersetInstance, payload.instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    _require_instance_visible(db, actor, instance, "manage")
    if not can_manage_tenant(db, actor.user_id, instance.tenant_id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot store secrets for this instance")

    _require_secret_bootstrap_context(db, instance)
    client = SupersetClient(instance.url)
    credentials = SupersetCredentials(
        base_url=instance.url,
        username=payload.username,
        password=payload.password,
        provider=payload.provider,
    )
    try:
        client.login(credentials)
    except SupersetClientError as exc:
        raise HTTPException(status_code=400, detail=f"Superset credential validation failed: {exc}") from exc

    secret = store_superset_admin_secret(
        db,
        instance=instance,
        username=payload.username,
        password=payload.password,
        provider=payload.provider,
        actor_user_id=actor.user_id,
        commit=False,
    )
    secret_reference = secret.ciphertext
    secret_id = secret.id
    try:
        record_audit_event(
            db,
            action="secret.created",
            target_type="secret",
            target_id=secret.id,
            actor_user_id=actor.user_id,
            tenant_id=instance.tenant_id,
            payload={"name": secret.name, "target_type": secret.target_type, "target_id": secret.target_id},
            commit=False,
        )
        db.commit()
    except Exception:
        db.rollback()
        try:
            delete_secret_reference(secret_reference)
        except Exception:
            log.exception("secret_reference_cleanup_failed", extra={"secret_id": secret_id})
        raise
    return secret


def resolve_superset_admin_auth(
    db: Session,
    instance: SupersetInstance,
    payload: SupersetAdminAuthRequest,
    *,
    actor_user_id: int | None = None,
    purpose: str = "superset_admin_auth",
) -> SupersetCredentials:
    admin_username = payload.superset_admin_username
    admin_password = payload.superset_admin_password
    admin_provider = payload.superset_admin_provider
    if payload.superset_admin_secret_id is not None:
        try:
            secret = load_superset_admin_secret(
                db,
                secret_id=payload.superset_admin_secret_id,
                instance=instance,
                actor_user_id=actor_user_id,
                purpose=purpose,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        admin_username = secret.username
        admin_password = secret.password
        admin_provider = secret.provider
    if not admin_password:
        raise HTTPException(status_code=422, detail="superset_admin_password or superset_admin_secret_id is required")
    return SupersetCredentials(base_url=instance.url, username=admin_username, password=admin_password, provider=admin_provider)




def resolve_default_superset_admin_auth(
    db: Session,
    instance: SupersetInstance,
    payload: SupersetAdminAuthRequest,
    *,
    actor_user_id: int | None = None,
    purpose: str = "superset_admin_auth",
) -> SupersetCredentials:
    if payload.superset_admin_secret_id is not None or payload.superset_admin_password:
        return resolve_superset_admin_auth(
            db,
            instance,
            payload,
            actor_user_id=actor_user_id,
            purpose=purpose,
        )

    secret = (
        db.query(Secret)
        .filter(
            Secret.target_type == "superset_instance",
            Secret.target_id == str(instance.id),
            Secret.name == "superset_admin_credentials",
        )
        .order_by(Secret.rotated_at.desc().nullslast(), Secret.created_at.desc())
        .first()
    )
    if not secret:
        raise HTTPException(
            status_code=422,
            detail="No admin credential was provided and no saved admin credential exists for this instance",
        )
    try:
        loaded = load_superset_admin_secret(
            db,
            secret_id=secret.id,
            instance=instance,
            actor_user_id=actor_user_id,
            purpose=purpose,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return SupersetCredentials(base_url=instance.url, username=loaded.username, password=loaded.password, provider=loaded.provider)


def generate_superset_password(length: int) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#$%"
    return "".join(secret_gen.choice(alphabet) for _ in range(length))


def wait_for_superset_admin_login(
    *,
    instance: SupersetInstance,
    username: str,
    password: str,
    provider: str = "db",
    attempts: int = 24,
    delay_seconds: float = 5.0,
) -> None:
    credentials = SupersetCredentials(
        base_url=instance.url,
        username=username,
        password=password,
        provider=provider,
    )
    last_error: SupersetClientError | None = None
    for attempt in range(attempts):
        try:
            SupersetClient(instance.url, timeout=10.0).login(credentials)
            return
        except SupersetClientError as exc:
            last_error = exc
            if attempt < attempts - 1 and delay_seconds:
                time.sleep(delay_seconds)
    detail = f": {last_error}" if last_error else ""
    raise RuntimeError(f"Provisioned Superset did not accept generated admin credentials{detail}")


def ensure_saved_docker_admin_secret(db: Session, instance: SupersetInstance, actor_user_id: int) -> None:
    if get_settings().app_env.lower() in {"prod", "production"}:
        return
    existing = (
        db.query(Secret)
        .filter(
            Secret.target_type == "superset_instance",
            Secret.target_id == str(instance.id),
            Secret.name == "superset_admin_credentials",
        )
        .first()
    )
    if existing or instance.deployment_type != "docker":
        return

    tenant = db.get(Tenant, instance.tenant_id)
    if not tenant:
        return
    resource_slug = _resource_slug_from_metadata_ref(instance, tenant)
    compose_path = DockerProvisioner().template_dir / "tenants" / resource_slug / "docker-compose.yml"
    if not compose_path.exists():
        return
    match = re.search(r"--password ([^ )]+)", compose_path.read_text())
    if not match:
        return
    store_superset_admin_secret(
        db=db,
        instance=instance,
        username="admin",
        password=match.group(1),
        provider="db",
        actor_user_id=actor_user_id,
    )


def login_to_superset_admin(
    db: Session,
    instance: SupersetInstance,
    payload: SupersetAdminAuthRequest,
    *,
    actor_user_id: int | None = None,
    purpose: str = "superset_admin_auth",
) -> tuple[SupersetClient, str, str]:
    client = SupersetClient(instance.url)
    credentials = resolve_superset_admin_auth(
        db,
        instance,
        payload,
        actor_user_id=actor_user_id,
        purpose=purpose,
    )
    access_token = client.login(credentials)
    csrf_token = client.csrf_token(access_token)
    return client, access_token, csrf_token


@router.post("/superset/sync-user", response_model=SupersetUserSyncResponse, tags=["tenant-admin"])
def sync_user_to_superset(payload: SupersetUserSyncRequest, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    instance = db.get(SupersetInstance, payload.instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    _require_instance_visible(db, actor, instance, "manage")
    if not can_manage_tenant(db, actor.user_id, instance.tenant_id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot sync users for this instance")
    _require_active_instance_context(db, instance)
    user = db.get(User, payload.user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    _require_user_visible_for_binding(db, actor, user, "sync")
    _require_active_user(user)
    platform_role = db.get(PlatformRole, payload.platform_role_id)
    if not platform_role:
        raise HTTPException(status_code=404, detail="Platform role not found")

    assignment = (
        db.query(UserTenantRole)
        .filter(
            UserTenantRole.user_id == user.id,
            UserTenantRole.tenant_id == instance.tenant_id,
            UserTenantRole.role_id == platform_role.id,
        )
        .first()
    )
    if not assignment:
        raise HTTPException(status_code=403, detail="User does not have the requested role assignment in this tenant")

    credentials = resolve_superset_admin_auth(
        db,
        instance,
        payload,
        actor_user_id=actor.user_id,
        purpose="sync_user",
    )

    try:
        sync_result = sync_control_plane_user_to_superset(
            db,
            instance=instance,
            user=user,
            platform_role=platform_role,
            admin_username=credentials.username,
            admin_password=credentials.password,
            admin_provider=credentials.provider,
            superset_password=payload.superset_password,
            create_tenant_role=payload.create_tenant_role,
        )
    except (SupersetClientError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    record_audit_event(
        db,
        action="superset.user_synced",
        target_type="superset_user",
        target_id=sync_result["superset_user_id"],
        actor_user_id=actor.user_id,
        tenant_id=instance.tenant_id,
        payload={
            "control_plane_user_id": user.id,
            "instance_id": instance.id,
            "superset_role_id": sync_result["superset_role_id"],
            "superset_role_name": sync_result["superset_role_name"],
            "created_user": sync_result["created_user"],
            "created_role": sync_result["created_role"],
            "revoked_role_ids": sync_result.get("revoked_role_ids", []),
        },
    )
    return {
        "instance_id": instance.id,
        "user_id": user.id,
        **sync_result,
    }




@router.post("/superset/revoke-user", response_model=SupersetUserRevokeResponse, tags=["tenant-admin"])
def revoke_user_from_superset(
    payload: SupersetUserRevokeRequest,
    db: Session = Depends(get_db),
    actor: Actor = Depends(get_current_actor),
):
    instance = db.get(SupersetInstance, payload.instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    _require_instance_visible(db, actor, instance, "manage")
    if not can_manage_tenant(db, actor.user_id, instance.tenant_id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot revoke users for this instance")
    if instance.status == Status.deleted:
        raise HTTPException(status_code=409, detail="Instance is deleted")

    user = db.get(User, payload.user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    _require_user_visible_for_binding(db, actor, user, "revoke Superset access for")

    credentials = resolve_superset_admin_auth(
        db,
        instance,
        SupersetAdminAuthRequest(
            instance_id=payload.instance_id,
            superset_admin_secret_id=payload.superset_admin_secret_id,
            superset_admin_username=payload.superset_admin_username,
            superset_admin_password=payload.superset_admin_password,
            superset_admin_provider=payload.superset_admin_provider,
        ),
        actor_user_id=actor.user_id,
        purpose="revoke_superset_user",
    )
    try:
        revoke_result = revoke_superset_user_access(
            instance=instance,
            user_email=user.email,
            user_username=payload.superset_username,
            admin_username=credentials.username,
            admin_password=credentials.password,
            admin_provider=credentials.provider,
        )
    except (SupersetClientError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    record_audit_event(
        db,
        action="superset.user_revoked",
        target_type="superset_user",
        target_id=revoke_result["superset_user_id"] or str(user.id),
        actor_user_id=actor.user_id,
        tenant_id=instance.tenant_id,
        payload={
            "control_plane_user_id": user.id,
            "instance_id": instance.id,
            "disabled": revoke_result["disabled"],
            "revoked_role_ids": revoke_result["revoked_role_ids"],
        },
    )
    return {"instance_id": instance.id, "user_id": user.id, **revoke_result}



@router.post("/superset/issue-credentials", response_model=SupersetCredentialIssueResponse, status_code=201, tags=["tenant-admin"])
def issue_superset_credentials(
    payload: SupersetCredentialIssueRequest,
    db: Session = Depends(get_db),
    actor: Actor = Depends(get_current_actor),
):
    instance = db.get(SupersetInstance, payload.instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    _require_instance_visible(db, actor, instance, "manage")
    if not can_manage_tenant(db, actor.user_id, instance.tenant_id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot issue credentials for this instance")
    _require_active_instance_context(db, instance)

    user = db.get(User, payload.user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    _require_user_visible_for_binding(db, actor, user, "issue credentials for")
    _require_active_user(user)
    platform_role = db.get(PlatformRole, payload.platform_role_id)
    if not platform_role:
        raise HTTPException(status_code=404, detail="Platform role not found")
    if not can_assign_role(db, actor.user_id, instance.tenant_id, platform_role):
        raise HTTPException(status_code=403, detail="Actor cannot issue equal or higher role credentials")

    existing_assignment = (
        db.query(UserTenantRole)
        .filter(
            UserTenantRole.user_id == user.id,
            UserTenantRole.tenant_id == instance.tenant_id,
            UserTenantRole.role_id == platform_role.id,
        )
        .first()
    )
    if not existing_assignment:
        db.add(UserTenantRole(user_id=user.id, tenant_id=instance.tenant_id, role_id=platform_role.id, assigned_by=actor.user_id))
        db.commit()

    admin_auth_payload = SupersetAdminAuthRequest(
        instance_id=payload.instance_id,
        superset_admin_secret_id=payload.superset_admin_secret_id,
        superset_admin_username=payload.superset_admin_username,
        superset_admin_password=payload.superset_admin_password,
        superset_admin_provider=payload.superset_admin_provider,
    )
    credentials = resolve_default_superset_admin_auth(
        db,
        instance,
        admin_auth_payload,
        actor_user_id=actor.user_id,
        purpose="issue_credentials",
    )

    username = payload.superset_username or username_from_email(user.email)
    password = payload.superset_password or generate_superset_password(payload.password_length)

    try:
        sync_result = sync_control_plane_user_to_superset(
            db,
            instance=instance,
            user=user,
            platform_role=platform_role,
            admin_username=credentials.username,
            admin_password=credentials.password,
            admin_provider=credentials.provider,
            superset_password=password,
            create_tenant_role=payload.create_tenant_role,
            superset_username=username,
            fail_if_user_exists=False,
        )
    except (SupersetClientError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    secret = store_superset_user_secret(
        db,
        instance=instance,
        user_id=user.id,
        username=username,
        password=password,
        provider="db",
        actor_user_id=actor.user_id,
    )

    login_url = f"{instance.url.rstrip('/')}/login/"
    record_audit_event(
        db,
        action="superset.credentials_issued",
        target_type="superset_user",
        target_id=str(sync_result["superset_user_id"]),
        actor_user_id=actor.user_id,
        tenant_id=instance.tenant_id,
        payload={
            "control_plane_user_id": user.id,
            "instance_id": instance.id,
            "credential_secret_id": secret.id,
            "superset_username": username,
            "superset_role_id": sync_result["superset_role_id"],
            "superset_role_name": sync_result["superset_role_name"],
            "created_user": sync_result["created_user"],
            "created_role": sync_result["created_role"],
            "revoked_role_ids": sync_result.get("revoked_role_ids", []),
            "login_url": login_url,
        },
    )
    return {
        "instance_id": instance.id,
        "tenant_id": instance.tenant_id,
        "user_id": user.id,
        "platform_role_id": platform_role.id,
        "superset_user_id": sync_result["superset_user_id"],
        "superset_username": username,
        "superset_password": password,
        "superset_role_id": sync_result["superset_role_id"],
        "superset_role_name": sync_result["superset_role_name"],
        "created_user": sync_result["created_user"],
        "created_role": sync_result["created_role"],
        "revoked_role_ids": sync_result.get("revoked_role_ids", []),
        "credential_secret_id": secret.id,
        "login_url": login_url,
    }


@router.post("/superset/launch-access", response_model=SupersetCredentialIssueResponse, status_code=201, tags=["tenant-admin"])
def launch_superset_access(
    payload: SupersetLaunchAccessRequest,
    db: Session = Depends(get_db),
    actor: Actor = Depends(get_current_actor),
):
    tenant = db.get(Tenant, payload.tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    _require_tenant_visible(db, actor, tenant)
    if not can_manage_tenant(db, actor.user_id, tenant.id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot launch access for this tenant")
    if tenant.status != Status.active:
        raise HTTPException(status_code=409, detail="Tenant is not active")
    user = db.get(User, payload.user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    _require_user_visible_for_binding(db, actor, user, "launch access for")
    _require_active_user(user)
    settings = get_settings()

    instance = None
    if not payload.force_new_instance:
        instance = (
            db.query(SupersetInstance)
            .filter(SupersetInstance.tenant_id == tenant.id, SupersetInstance.status == Status.active)
            .order_by(SupersetInstance.id.desc())
            .first()
        )
    created_admin_secret_id: int | None = None
    if not instance:
        existing = (
            db.query(SupersetInstance)
            .filter(SupersetInstance.tenant_id == tenant.id, SupersetInstance.status != Status.deleted)
            .order_by(SupersetInstance.id.desc())
            .first()
        )
        if existing and existing.status in {Status.provisioning, Status.requested}:
            raise HTTPException(
                status_code=409,
                detail="This organization's Superset instance is still provisioning. Check the dashboard before issuing credentials.",
            )
        if existing and not payload.force_new_instance:
            raise HTTPException(
                status_code=409,
                detail="This organization does not have an active Superset instance. Reactivate it before launching access.",
            )
        had_existing = existing is not None
        if payload.deployment_type != "docker":
            raise HTTPException(status_code=422, detail="Launch Access auto-provisioning creates Docker-backed instances. Register non-Docker instances separately.")
        if payload.superset_admin_username != "admin" or payload.superset_admin_provider != "db":
            raise HTTPException(status_code=422, detail="Docker provisioning currently supports the db admin user named admin")
        if not payload.provision_if_missing:
            raise HTTPException(
                status_code=409,
                detail="This organization does not have an active Superset instance yet.",
            )

        _lock_provisioning_allocator(db)
        _ensure_tenant_capacity(db, settings)
        port = payload.port
        if port is None:
            existing_instances = db.query(SupersetInstance).filter(SupersetInstance.status != Status.deleted).all()
            used_ports = set()
            for row in existing_instances:
                if row.allocated_port is not None:
                    used_ports.add(row.allocated_port)
                if row.url:
                    try:
                        used_ports.add(int(row.url.rsplit(":", 1)[-1].split("/", 1)[0]))
                    except ValueError:
                        pass
            port = 8089
            while port in used_ports:
                port += 1

        redis_db = payload.redis_db
        if redis_db is None:
            redis_db = _allocate_redis_db(db)

        instance = SupersetInstance(
            tenant_id=tenant.id,
            owner_user_id=_resolve_instance_owner(db, actor, tenant, tenant.owner_user_id),
            deployment_type="docker",
            url=build_tenant_url(
            instance_slug=tenant.slug,
            port=port,
            app_env=settings.app_env,
            base_domain=getattr(settings, "tenant_base_domain", ""),
        ),
            metadata_db_ref=None,
            allocated_port=port,
            allocated_redis_db=redis_db,
            status=Status.provisioning,
            version=get_settings().tenant_superset_version or None,
        )
        db.add(instance)
        db.commit()
        db.refresh(instance)
        resource_slug = _new_instance_resource_slug(db, tenant, instance.id, had_existing)
        instance.url = build_tenant_url(
            instance_slug=resource_slug,
            port=port,
            app_env=settings.app_env,
            base_domain=getattr(settings, "tenant_base_domain", ""),
        )
        instance.metadata_db_ref = _metadata_db_ref_for_slug(resource_slug)
        db.commit()
        db.refresh(instance)

        try:
            provision_kwargs = {"tenant_slug": tenant.slug, "port": port, "redis_db": redis_db, "instance_id": instance.id}
            if resource_slug != tenant.slug:
                provision_kwargs["instance_slug"] = resource_slug
            if payload.superset_admin_password:
                provision_kwargs["admin_password"] = payload.superset_admin_password
            provision_result = DockerProvisioner().provision(**provision_kwargs)
            instance.url = provision_result.get("url") or instance.url
            wait_for_superset_admin_login(
                instance=instance,
                username=payload.superset_admin_username,
                password=provision_result["admin_password"],
                provider=payload.superset_admin_provider,
            )
            admin_secret = store_superset_admin_secret(
                db=db,
                instance=instance,
                username=payload.superset_admin_username,
                password=provision_result["admin_password"],
                provider=payload.superset_admin_provider,
                actor_user_id=actor.user_id,
            )
            created_admin_secret_id = admin_secret.id
            instance.status = Status.active
            db.commit()
            db.refresh(instance)
        except Exception as exc:
            instance.status = Status.suspended
            db.commit()
            raise HTTPException(status_code=500, detail=f"Failed to provision Superset instance: {exc}") from exc
    elif instance.deployment_type == "docker":
        resource_slug = _resource_slug_from_metadata_ref(instance, tenant)
        try:
            DockerProvisioner().start(resource_slug)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Failed to start Superset instance: {exc}") from exc

    _require_active_instance_context(db, instance)
    ensure_saved_docker_admin_secret(db, instance, actor.user_id)

    issue_payload = SupersetCredentialIssueRequest(
        instance_id=instance.id,
        user_id=payload.user_id,
        platform_role_id=payload.platform_role_id,
        superset_username=payload.superset_username,
        superset_password=payload.superset_password,
        password_length=payload.password_length,
        superset_admin_secret_id=created_admin_secret_id if created_admin_secret_id is not None else payload.superset_admin_secret_id,
        superset_admin_username=payload.superset_admin_username,
        superset_admin_password=None if created_admin_secret_id is not None else payload.superset_admin_password,
        superset_admin_provider=payload.superset_admin_provider,
        create_tenant_role=payload.create_tenant_role,
    )
    return issue_superset_credentials(issue_payload, db=db, actor=actor)


@router.post("/superset/assets", response_model=SupersetAssetResponse, tags=["tenant-admin"])
def list_superset_assets(payload: SupersetAdminAuthRequest, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    instance = db.get(SupersetInstance, payload.instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    _require_instance_visible(db, actor, instance, "manage")
    if not can_manage_tenant(db, actor.user_id, instance.tenant_id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot list assets for this instance")
    _require_active_instance_context(db, instance)
    try:
        client, access_token, _ = login_to_superset_admin(
            db,
            instance,
            payload,
            actor_user_id=actor.user_id,
            purpose="list_assets",
        )
        return {
            "instance_id": instance.id,
            "result": {
                "databases": client.list_databases(access_token),
                "datasets": client.list_datasets(access_token),
                "charts": client.list_charts(access_token),
            },
        }
    except SupersetClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/superset/databases", response_model=SupersetAssetResponse, status_code=201, tags=["tenant-admin"])
def create_superset_database(payload: SupersetDatabaseCreate, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    instance = db.get(SupersetInstance, payload.instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    _require_instance_visible(db, actor, instance, "manage")
    if not can_manage_tenant(db, actor.user_id, instance.tenant_id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot create databases for this instance")
    _require_active_instance_context(db, instance)
    _validate_data_source_uri(payload.sqlalchemy_uri)
    try:
        client, access_token, csrf_token = login_to_superset_admin(
            db,
            instance,
            payload,
            actor_user_id=actor.user_id,
            purpose="create_database",
        )
        result = client.create_database(
            access_token,
            csrf_token,
            database_name=payload.database_name,
            sqlalchemy_uri=payload.sqlalchemy_uri,
            expose_in_sqllab=payload.expose_in_sqllab,
        )
    except SupersetClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    record_audit_event(
        db,
        action="superset.database_created",
        target_type="superset_database",
        target_id=result.get("id"),
        actor_user_id=actor.user_id,
        tenant_id=instance.tenant_id,
        payload={
            "instance_id": instance.id,
            "superset_database_id": result.get("id"),
            "database_name": payload.database_name,
            "redacted_sqlalchemy_uri": _redact_data_source_uri(payload.sqlalchemy_uri),
            "expose_in_sqllab": payload.expose_in_sqllab,
            "credential_storage": "superset_encrypted_metadata",
            "result": result,
        },
    )
    return {"instance_id": instance.id, "result": result}


@router.post("/superset/datasets", response_model=SupersetAssetResponse, status_code=201, tags=["tenant-admin"])
def create_superset_dataset(payload: SupersetDatasetCreate, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    instance = db.get(SupersetInstance, payload.instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    _require_instance_visible(db, actor, instance, "manage")
    if not can_manage_tenant(db, actor.user_id, instance.tenant_id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot create datasets for this instance")
    _require_active_instance_context(db, instance)
    try:
        client, access_token, csrf_token = login_to_superset_admin(
            db,
            instance,
            payload,
            actor_user_id=actor.user_id,
            purpose="create_dataset",
        )
        result = client.create_dataset(
            access_token,
            csrf_token,
            database_id=payload.database_id,
            table_name=payload.table_name,
            schema=payload.schema_name,
            sql=payload.sql,
        )
    except SupersetClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    record_audit_event(
        db,
        action="superset.dataset_created",
        target_type="superset_dataset",
        target_id=result.get("id"),
        actor_user_id=actor.user_id,
        tenant_id=instance.tenant_id,
        payload={
            "instance_id": instance.id,
            "superset_dataset_id": result.get("id"),
            "database_id": payload.database_id,
            "table_name": payload.table_name,
            "schema_name": payload.schema_name,
            "uses_virtual_sql": bool(payload.sql),
            "result": result,
        },
    )
    return {"instance_id": instance.id, "result": result}


@router.post("/superset/charts", response_model=SupersetAssetResponse, status_code=201, tags=["tenant-admin"])
def create_superset_chart(payload: SupersetChartCreate, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    instance = db.get(SupersetInstance, payload.instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    _require_instance_visible(db, actor, instance, "manage")
    if not can_manage_tenant(db, actor.user_id, instance.tenant_id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot create charts for this instance")
    _require_active_instance_context(db, instance)
    try:
        client, access_token, csrf_token = login_to_superset_admin(
            db,
            instance,
            payload,
            actor_user_id=actor.user_id,
            purpose="create_chart",
        )
        result = client.create_chart(
            access_token,
            csrf_token,
            slice_name=payload.slice_name,
            datasource_id=payload.datasource_id,
            datasource_type=payload.datasource_type,
            viz_type=payload.viz_type,
            params=payload.params,
            dashboards=payload.dashboards,
        )
    except SupersetClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    record_audit_event(
        db,
        action="superset.chart_created",
        target_type="superset_chart",
        target_id=result.get("id"),
        actor_user_id=actor.user_id,
        tenant_id=instance.tenant_id,
        payload={
            "instance_id": instance.id,
            "superset_chart_id": result.get("id"),
            "slice_name": payload.slice_name,
            "datasource_id": payload.datasource_id,
            "datasource_type": payload.datasource_type,
            "viz_type": payload.viz_type,
            "dashboard_ids": payload.dashboards or [],
            "result": result,
        },
    )
    return {"instance_id": instance.id, "result": result}


@router.post(
    "/superset/sync-role-permissions-local",
    response_model=SupersetRolePermissionSyncResponse,
    tags=["tenant-admin"],
    dependencies=[Depends(require_non_production_route)],
    include_in_schema=False,
)
def sync_superset_role_permissions_local(payload: SupersetRolePermissionSyncRequest, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    instance = db.get(SupersetInstance, payload.instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    _require_instance_visible(db, actor, instance, "manage")
    if not can_manage_tenant(db, actor.user_id, instance.tenant_id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot sync role permissions for this instance")
    _require_active_instance_context(db, instance)
    try:
        sync_result = copy_superset_role_permissions_local(
            instance,
            source_role_name=payload.source_role_name,
            target_role_name=payload.target_role_name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=502, detail=f"Superset metadata database error: {exc}") from exc
    record_audit_event(
        db,
        action="superset.role_permissions_synced",
        target_type="superset_role",
        target_id=payload.target_role_name,
        actor_user_id=actor.user_id,
        tenant_id=instance.tenant_id,
        payload=sync_result,
    )
    return {"instance_id": instance.id, **sync_result}


@router.post(
    "/provisioning/prepare-local",
    response_model=InstanceRead,
    status_code=201,
    tags=["tenant-admin"],
    dependencies=[Depends(require_non_production_route)],
    include_in_schema=False,
)
def prepare_local_superset_instance(payload: LocalProvisionPrepareRequest, db: Session = Depends(get_db), actor: Actor = Depends(get_current_actor)):
    tenant = db.get(Tenant, payload.tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    _require_tenant_visible(db, actor, tenant)
    if not can_manage_tenant(db, actor.user_id, tenant.id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot prepare instances for this tenant")

    config_path = write_tenant_superset_config(tenant_slug=tenant.slug, port=payload.port)
    metadata_db_ref = f"superset_{tenant.slug.replace('-', '_')}"
    instance = SupersetInstance(
        tenant_id=tenant.id,
        owner_user_id=_resolve_instance_owner(db, actor, tenant, tenant.owner_user_id),
        deployment_type=payload.deployment_type,
        url=f"http://localhost:{payload.port}",
        metadata_db_ref=metadata_db_ref,
        allocated_port=payload.port,
        version=None,
    )
    db.add(instance)
    db.commit()
    db.refresh(instance)
    record_audit_event(
        db,
        action="instance.local_prepared",
        target_type="superset_instance",
        target_id=instance.id,
        actor_user_id=actor.user_id,
        tenant_id=tenant.id,
        payload={"config_path": str(config_path), "metadata_db_ref": metadata_db_ref, "port": payload.port},
    )
    return instance


def _ensure_tenant_capacity(db: Session, settings) -> None:
    max_instances = getattr(settings, "max_tenant_instances", 10)
    if isinstance(max_instances, bool) or not isinstance(max_instances, int) or max_instances < 1:
        raise HTTPException(status_code=503, detail="Tenant capacity configuration is invalid")
    allocated_instances = db.query(SupersetInstance).filter(SupersetInstance.status != Status.deleted).count()
    if allocated_instances >= max_instances:
        raise HTTPException(status_code=503, detail="Tenant capacity is exhausted")


def _allocate_redis_db(db: Session) -> int:
    used_dbs = _get_used_redis_dbs(db)
    for redis_db in range(TENANT_REDIS_DB_MIN, TENANT_REDIS_DB_MAX + 1):
        if redis_db not in used_dbs:
            return redis_db
    raise HTTPException(status_code=503, detail="Redis namespace capacity is exhausted")


def _get_used_redis_dbs(db: Session) -> set[int]:
    from src.control_plane.app.provisioning.docker_provisioner import DEFAULT_TEMPLATE_DIR
    used_dbs = set()
    try:
        # 1. Scan DB active/provisioning/suspended/etc instances to get their slugs
        instances = db.query(SupersetInstance).filter(SupersetInstance.status != Status.deleted).all()
        for inst in instances:
            if inst.allocated_redis_db is not None:
                used_dbs.add(inst.allocated_redis_db)
            tenant = db.query(Tenant).filter(Tenant.id == inst.tenant_id).first()
            if tenant:
                config_file = DEFAULT_TEMPLATE_DIR / "tenants" / tenant.slug / "superset_config.py"
                if config_file.exists():
                    try:
                        content = config_file.read_text()
                        for line in content.splitlines():
                            if "REDIS_DB" in line and "=" in line:
                                val = line.split("=")[-1].strip()
                                val = val.split("#")[0].strip()
                                used_dbs.add(int(val))
                                break
                    except Exception:
                        pass
    except Exception:
        pass

    # 2. Also scan tenants directory
    try:
        tenants_dir = DEFAULT_TEMPLATE_DIR / "tenants"
        if tenants_dir.exists():
            for tenant_dir in tenants_dir.iterdir():
                if tenant_dir.is_dir():
                    config_file = tenant_dir / "superset_config.py"
                    if config_file.exists():
                        try:
                            content = config_file.read_text()
                            for line in content.splitlines():
                                if "REDIS_DB" in line and "=" in line:
                                    val = line.split("=")[-1].strip()
                                    val = val.split("#")[0].strip()
                                    used_dbs.add(int(val))
                                    break
                        except Exception:
                            pass
    except Exception:
        pass
    return used_dbs


PROVISIONING_MAX_ATTEMPTS = 3
PROVISIONING_RETRY_BACKOFF_SECONDS = (5, 15)

def _provision_with_retries(
    *,
    db: Session,
    job_id: int | None,
    provisioner: DockerProvisioner,
    provision_kwargs: dict,
    instance_slug: str,
) -> dict | None:
    for attempt_index in range(PROVISIONING_MAX_ATTEMPTS):
        if attempt_index:
            if _job_cancel_requested(db, job_id):
                try:
                    provisioner.deprovision(instance_slug)
                except Exception:
                    log.warning("provisioning_cleanup_after_cancel_failed", extra={"instance_slug": instance_slug})
                return None
            _set_provisioning_job_state(
                db,
                job_id,
                status="running",
                current_step=f"docker_retry_{attempt_index + 1}",
                increment_attempt=True,
            )
        try:
            return provisioner.provision(**provision_kwargs)
        except Exception as exc:
            if attempt_index == PROVISIONING_MAX_ATTEMPTS - 1:
                raise
            _set_provisioning_job_state(
                db,
                job_id,
                status="running",
                current_step="docker_retry_wait",
                last_error=redact_sensitive_text(str(exc)),
            )
            if _job_cancel_requested(db, job_id):
                try:
                    provisioner.deprovision(instance_slug)
                except Exception:
                    log.warning("provisioning_cleanup_after_cancel_failed", extra={"instance_slug": instance_slug})
                return None
            time.sleep(PROVISIONING_RETRY_BACKOFF_SECONDS[attempt_index])
    raise RuntimeError("Provisioning retry policy exhausted")



def _best_effort_provisioning_cleanup(provisioner: DockerProvisioner, instance_slug: str) -> None:
    try:
        provisioner.deprovision(instance_slug)
    except Exception as exc:
        log.warning(
            "provisioning_compensating_cleanup_failed",
            extra={"instance_slug": instance_slug, "error": redact_sensitive_text(str(exc))},
        )



def _mark_provisioning_outbox_event(
    event_id: int,
    *,
    status: str,
    last_error: str | None = None,
    processed: bool = False,
) -> None:
    db = SessionLocal()
    try:
        event = db.get(OutboxEvent, event_id)
        if not event:
            return
        event.status = status
        event.last_error = redact_sensitive_text(last_error) if last_error else None
        if processed:
            event.processed_at = utc_now()
        db.commit()
    except Exception:
        db.rollback()
        log.warning("provisioning_outbox_state_update_failed", extra={"event_id": event_id})
    finally:
        db.close()


def _dispatch_provisioning_outbox_event(event_id: int, task_kwargs: dict) -> None:
    db = SessionLocal()
    try:
        claimed = (
            db.query(OutboxEvent)
            .filter(OutboxEvent.id == event_id, OutboxEvent.status == "pending")
            .update(
                {
                    OutboxEvent.status: "processing",
                    OutboxEvent.attempt_count: OutboxEvent.attempt_count + 1,
                    OutboxEvent.available_at: utc_now(),
                    OutboxEvent.last_error: None,
                },
                synchronize_session=False,
            )
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    if not claimed:
        return
    try:
        _async_provision_task(**task_kwargs)
    except Exception as exc:
        _mark_provisioning_outbox_event(event_id, status="pending", last_error=str(exc))
        raise
    _mark_provisioning_outbox_event(event_id, status="processed", processed=True)


class _ManualOutboxRetryRequired(Exception):
    """An outbox event needs operator input before it can be replayed."""


def _superset_access_revocation_task_kwargs(payload: dict) -> dict:
    required = ("instance_id", "tenant_id", "user_id", "user_email")
    if any(key not in payload for key in required):
        raise ValueError("Superset access revocation payload is incomplete")
    return {
        "instance_id": int(payload["instance_id"]),
        "tenant_id": int(payload["tenant_id"]),
        "user_id": int(payload["user_id"]),
        "user_email": str(payload["user_email"]),
        "admin_secret_id": int(payload["admin_secret_id"]) if payload.get("admin_secret_id") else None,
    }


def _execute_superset_access_revocation(event_id: int, task_kwargs: dict) -> None:
    db = SessionLocal()
    try:
        instance = db.get(SupersetInstance, task_kwargs["instance_id"])
        user = db.get(User, task_kwargs["user_id"])
        tenant = db.get(Tenant, task_kwargs["tenant_id"])
        if not instance or not user or not tenant or instance.status == Status.deleted:
            return
        if instance.tenant_id != task_kwargs["tenant_id"] or tenant.id != instance.tenant_id:
            raise _ManualOutboxRetryRequired(
                "Superset access revocation event is outside the instance tenant scope"
            )

        # A revoke event may be delivered after an operator restores access.
        # Reconcile desired control-plane state before making the destructive
        # external call.  Inactive users or tenants must still be revoked even
        # when their role assignment remains in the control plane.
        has_role_assignment = (
            db.query(UserTenantRole)
            .filter(
                UserTenantRole.user_id == user.id,
                UserTenantRole.tenant_id == instance.tenant_id,
            )
            .first()
            is not None
        )
        if user.status == Status.active and tenant.status == Status.active and has_role_assignment:
            return

        admin_secret = (
            db.query(Secret)
            .filter(
                Secret.target_type == "superset_instance",
                Secret.target_id == str(instance.id),
                Secret.name == "superset_admin_credentials",
            )
            .order_by(Secret.rotated_at.desc().nullslast(), Secret.created_at.desc())
            .first()
        )
        if admin_secret is None:
            raise _ManualOutboxRetryRequired(
                "Superset access revocation has no saved instance-admin credential"
            )
        credentials = load_superset_admin_secret(
            db,
            secret_id=admin_secret.id,
            instance=instance,
        )
        revoke_result = revoke_superset_user_access(
            instance=instance,
            user_email=user.email,
            user_username=None,
            admin_username=credentials.username,
            admin_password=credentials.password,
            admin_provider=credentials.provider,
        )
        record_audit_event(
            db,
            action="superset.user_revoked_automatically",
            target_type="superset_user",
            target_id=revoke_result["superset_user_id"] or str(user.id),
            actor_user_id=None,
            tenant_id=instance.tenant_id,
            payload={
                "control_plane_user_id": user.id,
                "instance_id": instance.id,
                "outbox_event_id": event_id,
                "disabled": revoke_result["disabled"],
                "revoked_role_ids": revoke_result["revoked_role_ids"],
            },
            commit=False,
        )
        db.commit()
    finally:
        db.close()


def _dispatch_superset_access_revocation_outbox_event(event_id: int, task_kwargs: dict) -> None:
    db = SessionLocal()
    try:
        claimed = (
            db.query(OutboxEvent)
            .filter(OutboxEvent.id == event_id, OutboxEvent.status == "pending")
            .update(
                {
                    OutboxEvent.status: "processing",
                    OutboxEvent.attempt_count: OutboxEvent.attempt_count + 1,
                    OutboxEvent.available_at: utc_now(),
                    OutboxEvent.last_error: None,
                },
                synchronize_session=False,
            )
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    if not claimed:
        return
    try:
        _execute_superset_access_revocation(event_id, task_kwargs)
    except _ManualOutboxRetryRequired as exc:
        _mark_provisioning_outbox_event(
            event_id,
            status="manual_retry_required",
            last_error=str(exc),
        )
        return
    except Exception as exc:
        _mark_provisioning_outbox_event(event_id, status="pending", last_error=str(exc))
        raise
    _mark_provisioning_outbox_event(event_id, status="processed", processed=True)


PROVISIONING_OUTBOX_LEASE_SECONDS = 900
PROVISIONING_OUTBOX_BATCH_SIZE = 10


def _provisioning_outbox_task_kwargs(payload: dict) -> dict:
    if payload.get("admin_password_supplied") and not payload.get("admin_secret_id"):
        raise ValueError("Provisioning outbox payload has no encrypted admin secret reference")
    required = ("instance_id", "job_id", "tenant_slug", "instance_slug", "port", "redis_db", "tenant_id", "actor_user_id")
    if any(key not in payload for key in required):
        raise ValueError("Provisioning outbox payload is incomplete")
    return {
        "instance_id": int(payload["instance_id"]),
        "tenant_slug": str(payload["tenant_slug"]),
        "instance_slug": str(payload["instance_slug"]),
        "port": int(payload["port"]),
        "redis_db": int(payload["redis_db"]),
        "actor_user_id": int(payload["actor_user_id"]),
        "job_id": int(payload["job_id"]),
        "admin_secret_id": int(payload["admin_secret_id"]) if payload.get("admin_secret_id") else None,
        "admin_username": str(payload.get("admin_username") or "admin"),
        "admin_password": None,
        "admin_provider": str(payload.get("admin_provider") or "db"),
        "request_id": payload.get("request_id"),
    }


def dispatch_pending_provisioning_outbox_events(db: Session, *, now=None, limit: int = PROVISIONING_OUTBOX_BATCH_SIZE) -> int:
    """Replay durable control-plane events without plaintext credentials in the outbox."""
    now = now or utc_now()
    limit = max(1, min(limit, 100))
    stale_before = now - timedelta(seconds=PROVISIONING_OUTBOX_LEASE_SECONDS)
    stale_events = (
        db.query(OutboxEvent)
        .filter(OutboxEvent.status == "processing", OutboxEvent.available_at <= stale_before)
        .order_by(OutboxEvent.id)
        .limit(limit)
        .all()
    )
    for event in stale_events:
        event.status = "pending"
        event.available_at = now
        event.last_error = "Provisioning outbox worker lease expired; event requeued"
    db.commit()

    events = (
        db.query(OutboxEvent)
        .filter(OutboxEvent.status == "pending", OutboxEvent.available_at <= now)
        .order_by(OutboxEvent.id)
        .limit(limit)
        .all()
    )
    dispatched = 0
    for event in events:
        try:
            payload = json.loads(event.payload_json)
            if event.event_type == "instance.provision_requested":
                task_kwargs = _provisioning_outbox_task_kwargs(payload)
                dispatcher = _dispatch_provisioning_outbox_event
            elif event.event_type == SUPERSET_ACCESS_REVOCATION_EVENT_TYPE:
                task_kwargs = _superset_access_revocation_task_kwargs(payload)
                dispatcher = _dispatch_superset_access_revocation_outbox_event
            else:
                raise ValueError(f"Unsupported outbox event type: {event.event_type}")
        except (TypeError, ValueError, json.JSONDecodeError):
            event.status = "manual_retry_required"
            event.last_error = "Outbox event cannot be replayed without operator input"
            db.commit()
            continue
        db.commit()
        try:
            dispatcher(event.id, task_kwargs)
        except Exception:
            log.warning("control_plane_outbox_replay_failed", extra={"event_id": event.id})
        else:
            dispatched += 1
    return dispatched


def _async_provision_task(
    instance_id: int,
    tenant_slug: str,
    instance_slug: str,
    port: int,
    redis_db: int,
    actor_user_id: int,
    job_id: int | None = None,
    admin_secret_id: int | None = None,
    admin_username: str = "admin",
    admin_password: str | None = None,
    admin_provider: str = "db",
    request_id: str | None = None,
):
    """Background task to run DockerProvisioner and update SupersetInstance status."""
    request_id_token = set_request_id(request_id) if request_id else None
    started_at = time.monotonic()
    provisioning_status = "error"
    provisioner: DockerProvisioner | None = None
    db = SessionLocal()
    try:
        if admin_secret_id is not None:
            pending_admin_secret = load_provisioning_admin_secret(
                db,
                secret_id=admin_secret_id,
                job_id=job_id,
            )
            admin_username = pending_admin_secret.username
            admin_password = pending_admin_secret.password
            admin_provider = pending_admin_secret.provider
        if _job_cancel_requested(db, job_id):
            provisioning_status = "cancelled"
            _mark_provisioning_cancelled(db, instance_id, job_id)
            return
        _set_provisioning_job_state(
            db,
            job_id,
            status="running",
            current_step="docker_provision",
            started=True,
            increment_attempt=True,
        )
        provisioner = DockerProvisioner()
        # 1. Run provisioner
        provision_kwargs = {"tenant_slug": tenant_slug, "port": port, "redis_db": redis_db, "instance_id": instance_id}
        if instance_slug != tenant_slug:
            provision_kwargs["instance_slug"] = instance_slug
        if admin_password:
            provision_kwargs["admin_password"] = admin_password
        res = _provision_with_retries(db=db, job_id=job_id, provisioner=provisioner, provision_kwargs=provision_kwargs, instance_slug=instance_slug)
        if res is None:
            provisioning_status = "cancelled"
            _mark_provisioning_cancelled(db, instance_id, job_id)
            return
        if _job_cancel_requested(db, job_id):
            provisioner.deprovision(instance_slug)
            provisioning_status = "cancelled"
            _mark_provisioning_cancelled(db, instance_id, job_id)
            return
        
        instance = db.query(SupersetInstance).filter(SupersetInstance.id == instance_id).first()
        if not instance:
            log.error(f"SupersetInstance with id {instance_id} not found in background task.")
            _set_provisioning_job_state(
                db,
                job_id,
                status="failed",
                current_step="instance_missing",
                last_error="Superset instance was not found",
                completed=True,
            )
            return

        # 2. Periodically check health check for up to 2 minutes
        _set_provisioning_job_state(db, job_id, current_step="health_check", clear_error=True)
        is_healthy = False
        for _ in range(24):
            time.sleep(5)
            if _job_cancel_requested(db, job_id):
                provisioner.deprovision(instance_slug)
                provisioning_status = "cancelled"
                _mark_provisioning_cancelled(db, instance_id, job_id)
                return
            status_info = provisioner.get_containers_status(instance_slug)
            if status_info.get("status") == "active":
                is_healthy = True
                break
            elif status_info.get("status") == "error":
                break

        # Refresh database session state
        instance = db.query(SupersetInstance).filter(SupersetInstance.id == instance_id).first()
        if instance:
            if is_healthy:
                _set_provisioning_job_state(db, job_id, current_step="admin_login")
                wait_for_superset_admin_login(
                    instance=instance,
                    username=admin_username,
                    password=res["admin_password"],
                    provider=admin_provider,
                )
                _set_provisioning_job_state(db, job_id, current_step="secret_storage")
                store_superset_admin_secret(
                    db=db,
                    instance=instance,
                    username=admin_username,
                    password=res["admin_password"],
                    provider=admin_provider,
                    actor_user_id=actor_user_id
                )
                instance.status = Status.active
                provisioning_status = "active"
                job_status = "succeeded"
                job_step = "complete"
            else:
                _best_effort_provisioning_cleanup(provisioner, instance_slug)
                instance.status = Status.suspended
                provisioning_status = "suspended"
                job_status = "suspended"
                job_step = "health_check_failed"
            db.commit()
            _set_provisioning_job_state(
                db,
                job_id,
                status=job_status,
                current_step=job_step,
                last_error=None if is_healthy else "Superset containers did not become healthy before timeout",
                completed=True,
            )
    except Exception as exc:
        log.exception(f"Exception raised during provisioning of tenant: {tenant_slug}")
        if provisioner is not None:
            _best_effort_provisioning_cleanup(provisioner, instance_slug)
        try:
            db.rollback()
            instance = db.query(SupersetInstance).filter(SupersetInstance.id == instance_id).first()
            if instance:
                instance.status = Status.suspended
                db.commit()
            _set_provisioning_job_state(
                db,
                job_id,
                status="failed",
                current_step="error",
                last_error=redact_sensitive_text(str(exc)),
                completed=True,
            )
        except Exception:
            pass
    finally:
        if admin_secret_id is not None and job_id is not None:
            try:
                delete_provisioning_admin_secret(db, secret_id=admin_secret_id, job_id=job_id)
            except Exception:
                log.exception("provisioning_pending_secret_cleanup_failed", extra={"job_id": job_id})
        duration_seconds = time.monotonic() - started_at
        metrics_registry.observe_provisioning_duration(
            status=provisioning_status,
            duration_seconds=duration_seconds,
        )
        if provisioning_status not in {"active", "cancelled"}:
            emit_alert(
                "failed_provisioning",
                severity="critical",
                summary="Superset instance provisioning did not complete successfully.",
                instance_id=instance_id,
                tenant_slug=tenant_slug,
                instance_slug=instance_slug,
                provisioning_status=provisioning_status,
                duration_seconds=round(duration_seconds, 6),
            )
        if request_id_token is not None:
            reset_request_id(request_id_token)
        db.close()


@router.post("/instances/provision", response_model=InstanceRead, status_code=201, tags=["tenant-admin"])
def provision_instance(
    payload: InstanceProvisionRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    actor: Actor = Depends(get_current_actor),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    tenant = db.query(Tenant).filter(Tenant.id == payload.tenant_id).first()
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    _require_tenant_visible(db, actor, tenant)

    if not can_manage_tenant(db, actor.user_id, tenant.id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot provision instances for this tenant")
    if payload.deployment_type != "docker":
        raise HTTPException(status_code=422, detail="/instances/provision creates Docker-backed instances. Register non-Docker instances instead.")
    if payload.superset_admin_username != "admin" or payload.superset_admin_provider != "db":
        raise HTTPException(status_code=422, detail="Docker provisioning currently supports the db admin user named admin")
    settings = get_settings()

    idempotency_key = _validate_idempotency_key(idempotency_key)
    request_hash = _provisioning_request_hash(payload) if idempotency_key else None
    if idempotency_key:
        prior_request = db.query(ProvisioningIdempotencyKey).filter(
            ProvisioningIdempotencyKey.actor_user_id == actor.user_id,
            ProvisioningIdempotencyKey.idempotency_key == idempotency_key,
        ).first()
        if prior_request:
            if prior_request.request_hash != request_hash:
                raise HTTPException(status_code=409, detail="Idempotency-Key was already used with a different request")
            prior_instance = db.get(SupersetInstance, prior_request.instance_id)
            if not prior_instance:
                raise HTTPException(status_code=409, detail="Idempotency-Key refers to an unavailable provisioning request")
            return prior_instance

    existing_for_tenant = db.query(SupersetInstance).filter(
        SupersetInstance.tenant_id == tenant.id,
        SupersetInstance.status != Status.deleted
    ).first()
    had_existing = existing_for_tenant is not None

    _lock_provisioning_allocator(db)
    _ensure_tenant_capacity(db, settings)
    # Port auto-allocation: if port is not provided, query existing active/provisioning/etc instances to find the next unused port starting from 8089.
    port = payload.port
    if port is None:
        existing_instances = db.query(SupersetInstance).filter(SupersetInstance.status != Status.deleted).all()
        used_ports = set()
        for inst in existing_instances:
            if inst.allocated_port is not None:
                used_ports.add(inst.allocated_port)
            if inst.url:
                try:
                    parts = inst.url.split(":")
                    if len(parts) >= 3:
                        used_ports.add(int(parts[-1].split("/")[0]))
                except ValueError:
                    pass
        port = 8089
        while port in used_ports:
            port += 1

    # Redis namespace auto-allocation fails closed when all configured namespaces are occupied.
    redis_db = payload.redis_db
    if redis_db is None:
        redis_db = _allocate_redis_db(db)

    # Save a new SupersetInstance record with status Status.provisioning.
    instance = SupersetInstance(
        tenant_id=tenant.id,
        owner_user_id=_resolve_instance_owner(db, actor, tenant, tenant.owner_user_id),
        deployment_type="docker",
        url=build_tenant_url(
            instance_slug=tenant.slug,
            port=port,
            app_env=settings.app_env,
            base_domain=getattr(settings, "tenant_base_domain", ""),
        ),
        metadata_db_ref=None,
        allocated_port=port,
        allocated_redis_db=redis_db,
        status=Status.provisioning,
        version=get_settings().tenant_superset_version or None,
    )
    db.add(instance)
    db.flush()
    resource_slug = _new_instance_resource_slug(db, tenant, instance.id, had_existing)
    instance.url = build_tenant_url(
        instance_slug=resource_slug,
        port=port,
        app_env=settings.app_env,
        base_domain=getattr(settings, "tenant_base_domain", ""),
    )
    instance.metadata_db_ref = _metadata_db_ref_for_slug(resource_slug)
    if idempotency_key:
        db.add(
            ProvisioningIdempotencyKey(
                actor_user_id=actor.user_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                instance_id=instance.id,
            )
        )
    job = ProvisioningJob(
        instance_id=instance.id,
        tenant_id=tenant.id,
        actor_user_id=actor.user_id,
    )
    db.add(job)
    db.flush()
    pending_admin_secret = None
    pending_admin_secret_reference = None
    if payload.superset_admin_password:
        pending_admin_secret = store_provisioning_admin_secret(
            db,
            job_id=job.id,
            tenant_id=tenant.id,
            username=payload.superset_admin_username,
            password=payload.superset_admin_password,
            provider=payload.superset_admin_provider,
            actor_user_id=actor.user_id,
            commit=False,
        )
        pending_admin_secret_reference = pending_admin_secret.ciphertext
    request_id = get_request_id()
    outbox_event = OutboxEvent(
        event_type="instance.provision_requested",
        aggregate_type="provisioning_job",
        aggregate_id=str(job.id),
        tenant_id=tenant.id,
        actor_user_id=actor.user_id,
        payload_json=json.dumps(
            {
                "instance_id": instance.id,
                "job_id": job.id,
                "tenant_id": tenant.id,
                "actor_user_id": actor.user_id,
                "tenant_slug": tenant.slug,
                "instance_slug": resource_slug,
                "port": port,
                "redis_db": redis_db,
                "admin_username": payload.superset_admin_username,
                "admin_provider": payload.superset_admin_provider,
                "admin_secret_id": pending_admin_secret.id if pending_admin_secret else None,
                "admin_password_supplied": bool(payload.superset_admin_password),
                "request_id": request_id,
            },
            sort_keys=True,
        ),
    )
    db.add(outbox_event)
    db.flush()

    record_audit_event(
        db,
        action="instance.provisioning_started",
        target_type="superset_instance",
        target_id=instance.id,
        actor_user_id=actor.user_id,
        tenant_id=tenant.id,
        payload={
            "url": instance.url,
            "port": port,
            "redis_db": redis_db,
            "instance_slug": resource_slug,
            "admin_username": payload.superset_admin_username,
            "job_id": job.id,
            "correlation_id": request_id,
        },
        commit=False,
    )

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if pending_admin_secret_reference:
            try:
                delete_secret_reference(pending_admin_secret_reference)
            except Exception:
                log.exception("provisioning_pending_secret_cleanup_failed")
        if idempotency_key:
            prior_request = db.query(ProvisioningIdempotencyKey).filter(
                ProvisioningIdempotencyKey.actor_user_id == actor.user_id,
                ProvisioningIdempotencyKey.idempotency_key == idempotency_key,
            ).first()
            if prior_request and prior_request.request_hash == request_hash:
                prior_instance = db.get(SupersetInstance, prior_request.instance_id)
                if prior_instance:
                    return prior_instance
        raise HTTPException(status_code=409, detail="Provisioning request conflicts with an existing allocation") from exc
    db.refresh(instance)

    # Local development may execute the event in FastAPI background tasks; production is enqueue-only.
    task_kwargs = {
        "instance_id": instance.id,
        "tenant_slug": tenant.slug,
        "instance_slug": resource_slug,
        "port": port,
        "redis_db": redis_db,
        "actor_user_id": actor.user_id,
        "job_id": job.id,
        "admin_username": payload.superset_admin_username,
        "admin_secret_id": pending_admin_secret.id if pending_admin_secret else None,
        "admin_provider": payload.superset_admin_provider,
        "request_id": request_id,
    }
    if get_settings().app_env.lower() in {"prod", "production"}:
        log.info("provisioning_queued_for_durable_worker", extra={"event_id": outbox_event.id, "job_id": job.id})
    else:
        background_tasks.add_task(
            _dispatch_provisioning_outbox_event,
            event_id=outbox_event.id,
            task_kwargs=task_kwargs,
        )

    return instance


@router.post("/instances/{instance_id}/deprovision", response_model=InstanceRead, tags=["tenant-admin"])
def deprovision_instance(
    instance_id: int,
    db: Session = Depends(get_db),
    actor: Actor = Depends(get_current_actor)
):
    instance = db.query(SupersetInstance).filter(SupersetInstance.id == instance_id).first()
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")

    _require_instance_visible(db, actor, instance, "manage")
    if not can_manage_tenant(db, actor.user_id, instance.tenant_id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot deprovision instances for this tenant")

    tenant = db.query(Tenant).filter(Tenant.id == instance.tenant_id).first()
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")

    if instance.status == Status.deleted:
        raise HTTPException(status_code=400, detail="Instance is already deprovisioned")

    # Stop this instance's container stack using the resource slug stored in metadata_db_ref.
    provisioner = DockerProvisioner()
    resource_slug = _resource_slug_from_metadata_ref(instance, tenant)
    try:
        provisioner.deprovision(resource_slug)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to deprovision containers: {exc}")

    # Update the instance status to Status.deleted (representing deleted).
    removed_secrets = _delete_instance_secrets(db, instance)
    instance.status = Status.deleted
    instance.allocated_port = None
    instance.allocated_redis_db = None
    db.commit()
    db.refresh(instance)

    record_audit_event(
        db,
        action="instance.deprovisioned",
        target_type="superset_instance",
        target_id=instance.id,
        actor_user_id=actor.user_id,
        tenant_id=tenant.id,
        payload={"url": instance.url, "instance_slug": resource_slug, "removed_secrets": removed_secrets}
    )

    return instance


@router.get(
    "/instances/{instance_id}/containers",
    tags=["tenant-admin"],
    dependencies=[Depends(require_non_production_route)],
    include_in_schema=False,
)
def get_instance_containers(
    instance_id: int,
    db: Session = Depends(get_db),
    actor: Actor = Depends(get_current_actor)
):
    instance = db.query(SupersetInstance).filter(SupersetInstance.id == instance_id).first()
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")

    _require_instance_visible(db, actor, instance, "manage")
    if not can_manage_tenant(db, actor.user_id, instance.tenant_id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot view container status for this tenant")

    tenant = db.query(Tenant).filter(Tenant.id == instance.tenant_id).first()
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")

    # Query this instance's container status using the resource slug stored in metadata_db_ref.
    provisioner = DockerProvisioner()
    resource_slug = _resource_slug_from_metadata_ref(instance, tenant)
    status_info = provisioner.get_containers_status(resource_slug)

    if status_info.get("status") == "error":
        emit_alert(
            "unhealthy_superset_instance",
            severity="critical",
            summary="Superset instance container status is unhealthy.",
            instance_id=instance.id,
            tenant_id=tenant.id,
            instance_slug=resource_slug,
            status=status_info.get("status"),
            detail=status_info.get("error"),
        )
        raise HTTPException(status_code=500, detail=status_info.get("error"))

    return status_info


PROVISIONING_TERMINAL_STATUSES = {"succeeded", "failed", "suspended", "cancelled"}


def _provisioning_job_payload(job: ProvisioningJob) -> dict:
    return {
        "id": job.id,
        "instance_id": job.instance_id,
        "tenant_id": job.tenant_id,
        "status": job.status,
        "current_step": job.current_step,
        "attempt_count": job.attempt_count,
        "last_error": job.last_error,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "completed_at": job.completed_at,
        "lease_expires_at": job.lease_expires_at,
    }


def _job_cancel_requested(db: Session, job_id: int | None) -> bool:
    if job_id is None:
        return False
    job = (
        db.query(ProvisioningJob)
        .execution_options(populate_existing=True)
        .filter(ProvisioningJob.id == job_id)
        .first()
    )
    return bool(job and job.status == "cancel_requested")


def _mark_provisioning_cancelled(db: Session, instance_id: int, job_id: int | None) -> None:
    instance = db.get(SupersetInstance, instance_id)
    if instance and instance.status == Status.provisioning:
        instance.status = Status.suspended
    _set_provisioning_job_state(
        db,
        job_id,
        status="cancelled",
        current_step="cancelled",
        last_error="Provisioning cancelled by operator",
        completed=True,
    )


def reconcile_provisioning_jobs(db: Session, now=None, *, commit: bool = True) -> int:
    now = now or utc_now()
    jobs = (
        db.query(ProvisioningJob)
        .filter(
            ProvisioningJob.status.in_(["running", "cancel_requested"]),
            ProvisioningJob.lease_expires_at.is_not(None),
            ProvisioningJob.lease_expires_at <= now,
        )
        .all()
    )
    for job in jobs:
        if job.status == "cancel_requested":
            job.status = "cancelled"
            job.current_step = "cancelled"
            job.last_error = job.last_error or "Provisioning cancelled after worker lease expiry"
        else:
            job.status = "failed"
            job.current_step = "lease_expired"
            job.last_error = "Provisioning worker lease expired"
        job.completed_at = now
        job.lease_expires_at = None
        instance = db.get(SupersetInstance, job.instance_id)
        if instance and instance.status == Status.provisioning:
            instance.status = Status.suspended
    if commit:
        db.commit()
    else:
        db.flush()
    return len(jobs)


@router.post("/instances/{instance_id}/provisioning-job/cancel", tags=["tenant-admin"])
def cancel_provisioning_job(
    instance_id: int,
    db: Session = Depends(get_db),
    actor: Actor = Depends(get_current_actor),
):
    instance = db.get(SupersetInstance, instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    _require_instance_visible(db, actor, instance, "manage")
    if not can_manage_tenant(db, actor.user_id, instance.tenant_id, minimum_rank=ADMIN_RANK):
        raise HTTPException(status_code=403, detail="Actor cannot cancel provisioning for this tenant")
    job = db.query(ProvisioningJob).filter(ProvisioningJob.instance_id == instance.id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Provisioning job not found")
    if job.status in PROVISIONING_TERMINAL_STATUSES:
        raise HTTPException(status_code=409, detail=f"Provisioning job is already {job.status}")
    if job.status == "cancel_requested":
        return _provisioning_job_payload(job)

    now = utc_now()
    if job.status == "queued":
        instance.status = Status.suspended
        job.status = "cancelled"
        job.current_step = "cancelled"
        job.last_error = "Provisioning cancelled before worker start"
        job.completed_at = now
        job.lease_expires_at = None
    else:
        job.status = "cancel_requested"
        job.current_step = "cancellation_requested"
        job.last_error = "Cancellation requested by operator"
    db.flush()
    record_audit_event(
        db,
        action="instance.provisioning_cancel_requested",
        target_type="superset_instance",
        target_id=instance.id,
        actor_user_id=actor.user_id,
        tenant_id=instance.tenant_id,
        payload={"job_id": job.id, "status": job.status},
        commit=False,
    )
    db.commit()
    db.refresh(job)
    return _provisioning_job_payload(job)


@router.post("/provisioning/jobs/reconcile", tags=["platform-admin"])
def reconcile_provisioning_jobs_endpoint(
    db: Session = Depends(get_db),
    actor: Actor = Depends(get_current_actor),
):
    _require_global_super_admin(db, actor)
    reconciled = reconcile_provisioning_jobs(db, commit=False)
    record_audit_event(
        db,
        action="provisioning_jobs.reconciled",
        target_type="provisioning_jobs",
        target_id="expired-leases",
        actor_user_id=actor.user_id,
        payload={"reconciled": reconciled},
        commit=False,
    )
    db.commit()
    return {"reconciled": reconciled}
