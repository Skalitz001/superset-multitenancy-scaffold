import logging
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from src.control_plane.app.db.session import get_db
from src.control_plane.app.integrations.superset_client import SupersetClient, SupersetClientError, SupersetCredentials
from src.control_plane.app.models.entities import PlatformRole, Status, SupersetInstance, Tenant, User, UserTenantRole
from src.control_plane.app.provisioning.local_files import write_tenant_superset_config
from src.control_plane.app.provisioning.superset import SupersetProvisioner
from src.control_plane.app.schemas.entities import (
    InstanceCreate,
    InstanceRead,
    LocalProvisionPrepareRequest,
    ProvisioningDryRunRequest,
    RoleAssignmentCreate,
    RoleAssignmentRead,
    SupersetAdminProbeRequest,
    SupersetHealthRequest,
    SupersetLoginProbeRequest,
    SupersetRolePermissionSyncRequest,
    SupersetRolePermissionSyncResponse,
    SupersetUserSyncRequest,
    SupersetUserSyncResponse,
    TenantCreate,
    TenantRead,
    UserCreate,
    UserRead,
)
from src.control_plane.app.services.audit import record_audit_event
from src.control_plane.app.services.superset_permission_sync import copy_superset_role_permissions_local
from src.control_plane.app.services.superset_sync import sync_control_plane_user_to_superset

router = APIRouter()
log = logging.getLogger("control_plane.api")


@router.get("/health")
def health():
    return {"status": "ok"}


@router.post("/users", response_model=UserRead, status_code=201)
def create_user(payload: UserCreate, db: Session = Depends(get_db)):
    if db.query(User).filter(User.email == payload.email).first():
        raise HTTPException(status_code=409, detail="User email already exists")
    user = User(**payload.model_dump())
    db.add(user)
    db.commit()
    db.refresh(user)
    record_audit_event(db, action="user.created", target_type="user", target_id=user.id, payload={"email": user.email})
    return user


@router.get("/users", response_model=list[UserRead])
def list_users(db: Session = Depends(get_db)):
    return db.query(User).order_by(User.id).all()


@router.post("/tenants", response_model=TenantRead, status_code=201)
def create_tenant(payload: TenantCreate, db: Session = Depends(get_db)):
    if db.query(Tenant).filter(Tenant.slug == payload.slug).first():
        raise HTTPException(status_code=409, detail="Tenant slug already exists")
    tenant = Tenant(**payload.model_dump())
    db.add(tenant)
    db.commit()
    db.refresh(tenant)
    record_audit_event(db, action="tenant.created", target_type="tenant", target_id=tenant.id, tenant_id=tenant.id, payload={"slug": tenant.slug})
    return tenant


@router.get("/tenants", response_model=list[TenantRead])
def list_tenants(db: Session = Depends(get_db)):
    return db.query(Tenant).order_by(Tenant.id).all()


@router.post("/instances", response_model=InstanceRead, status_code=201)
def register_instance(payload: InstanceCreate, db: Session = Depends(get_db)):
    tenant = db.get(Tenant, payload.tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")
    instance = SupersetInstance(**payload.model_dump())
    db.add(instance)
    db.commit()
    db.refresh(instance)
    record_audit_event(db, action="instance.registered", target_type="superset_instance", target_id=instance.id, tenant_id=instance.tenant_id, payload={"url": instance.url})
    return instance


@router.get("/instances", response_model=list[InstanceRead])
def list_instances(db: Session = Depends(get_db)):
    return db.query(SupersetInstance).order_by(SupersetInstance.id).all()


@router.get("/instances/{instance_id}/health")
def instance_health(instance_id: int, db: Session = Depends(get_db)):
    instance = db.get(SupersetInstance, instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    client = SupersetClient(instance.url)
    try:
        return {"instance_id": instance.id, "base_url": instance.url, "health": client.health()}
    except SupersetClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/instances/{instance_id}/activate-if-healthy", response_model=InstanceRead)
def activate_instance_if_healthy(instance_id: int, db: Session = Depends(get_db)):
    instance = db.get(SupersetInstance, instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    client = SupersetClient(instance.url)
    try:
        client.health()
    except SupersetClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    instance.status = Status.active
    db.commit()
    db.refresh(instance)
    record_audit_event(
        db,
        action="instance.activated",
        target_type="superset_instance",
        target_id=instance.id,
        tenant_id=instance.tenant_id,
        payload={"url": instance.url},
    )
    return instance


@router.get("/roles")
def list_roles(db: Session = Depends(get_db)):
    return db.query(PlatformRole).order_by(PlatformRole.level_rank).all()


@router.post("/role-assignments", response_model=RoleAssignmentRead, status_code=201)
def assign_role(payload: RoleAssignmentCreate, db: Session = Depends(get_db)):
    if not db.get(User, payload.user_id):
        raise HTTPException(status_code=404, detail="User not found")
    if not db.get(Tenant, payload.tenant_id):
        raise HTTPException(status_code=404, detail="Tenant not found")
    if not db.get(PlatformRole, payload.role_id):
        raise HTTPException(status_code=404, detail="Role not found")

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

    assignment = UserTenantRole(**payload.model_dump())
    db.add(assignment)
    db.commit()
    db.refresh(assignment)
    record_audit_event(
        db,
        action="role.assigned",
        target_type="user_tenant_role",
        target_id=assignment.id,
        actor_user_id=payload.assigned_by,
        tenant_id=payload.tenant_id,
        payload={"user_id": payload.user_id, "role_id": payload.role_id},
    )
    return assignment


@router.get("/role-assignments", response_model=list[RoleAssignmentRead])
def list_role_assignments(db: Session = Depends(get_db)):
    return db.query(UserTenantRole).order_by(UserTenantRole.id).all()


@router.post("/provisioning/dry-run")
def provisioning_dry_run(payload: ProvisioningDryRunRequest):
    provisioner = SupersetProvisioner()
    plan = provisioner.build_plan(tenant_slug=payload.tenant_slug, deployment_type=payload.deployment_type)
    return provisioner.dry_run(plan)


@router.post("/superset/health")
def superset_health(payload: SupersetHealthRequest):
    client = SupersetClient(payload.base_url)
    try:
        return {"base_url": payload.base_url, "health": client.health()}
    except SupersetClientError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/superset/login-probe")
def superset_login_probe(payload: SupersetLoginProbeRequest):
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


@router.post("/superset/admin-probe")
def superset_admin_probe(payload: SupersetAdminProbeRequest):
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


@router.post("/superset/sync-user", response_model=SupersetUserSyncResponse)
def sync_user_to_superset(payload: SupersetUserSyncRequest, db: Session = Depends(get_db)):
    instance = db.get(SupersetInstance, payload.instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
    user = db.get(User, payload.user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    platform_role = db.get(PlatformRole, payload.platform_role_id)
    if not platform_role:
        raise HTTPException(status_code=404, detail="Platform role not found")

    try:
        sync_result = sync_control_plane_user_to_superset(
            db,
            instance=instance,
            user=user,
            platform_role=platform_role,
            admin_username=payload.superset_admin_username,
            admin_password=payload.superset_admin_password,
            admin_provider=payload.superset_admin_provider,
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
        actor_user_id=None,
        tenant_id=instance.tenant_id,
        payload={
            "control_plane_user_id": user.id,
            "instance_id": instance.id,
            "superset_role_id": sync_result["superset_role_id"],
            "superset_role_name": sync_result["superset_role_name"],
            "created_user": sync_result["created_user"],
            "created_role": sync_result["created_role"],
        },
    )
    return {
        "instance_id": instance.id,
        "user_id": user.id,
        **sync_result,
    }


@router.post("/superset/sync-role-permissions-local", response_model=SupersetRolePermissionSyncResponse)
def sync_superset_role_permissions_local(payload: SupersetRolePermissionSyncRequest, db: Session = Depends(get_db)):
    instance = db.get(SupersetInstance, payload.instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Instance not found")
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
        tenant_id=instance.tenant_id,
        payload=sync_result,
    )
    return {"instance_id": instance.id, **sync_result}


@router.post("/provisioning/prepare-local", response_model=InstanceRead, status_code=201)
def prepare_local_superset_instance(payload: LocalProvisionPrepareRequest, db: Session = Depends(get_db)):
    tenant = db.get(Tenant, payload.tenant_id)
    if not tenant:
        raise HTTPException(status_code=404, detail="Tenant not found")

    config_path = write_tenant_superset_config(tenant_slug=tenant.slug, port=payload.port)
    metadata_db_ref = f"superset_{tenant.slug.replace('-', '_')}"
    instance = SupersetInstance(
        tenant_id=tenant.id,
        owner_user_id=tenant.owner_user_id,
        deployment_type=payload.deployment_type,
        url=f"http://localhost:{payload.port}",
        metadata_db_ref=metadata_db_ref,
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
        tenant_id=tenant.id,
        payload={"config_path": str(config_path), "metadata_db_ref": metadata_db_ref, "port": payload.port},
    )
    return instance
