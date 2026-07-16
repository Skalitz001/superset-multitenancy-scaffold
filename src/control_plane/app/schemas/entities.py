from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


PositiveId = Field(gt=0)
OptionalPositiveId = Field(default=None, gt=0)
HttpUrlField = Field(min_length=8, max_length=500, pattern=r"^https?://[^\s]+$")
Provider = Literal["db", "ldap", "oauth", "remote_user"]
DeploymentType = Literal["dedicated", "docker"]


class UserCreate(BaseModel):
    email: str = Field(min_length=3, max_length=255, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    display_name: str = Field(min_length=1, max_length=255)
    external_identity_id: str | None = Field(default=None, min_length=1, max_length=255)


class UserStatusUpdate(BaseModel):
    status: Literal["active", "suspended", "disabled"]


class UserRead(UserCreate):
    model_config = ConfigDict(from_attributes=True)
    id: int
    status: str
    created_at: datetime


class TenantCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    slug: str = Field(min_length=1, max_length=120, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    parent_tenant_id: int | None = OptionalPositiveId
    owner_user_id: int | None = OptionalPositiveId


class TenantStatusUpdate(BaseModel):
    status: Literal["active", "suspended", "disabled"]


class TenantRead(TenantCreate):
    model_config = ConfigDict(from_attributes=True)
    id: int
    status: str
    created_at: datetime


class InstanceCreate(BaseModel):
    tenant_id: int = PositiveId
    owner_user_id: int | None = OptionalPositiveId
    deployment_type: DeploymentType = "dedicated"
    url: str = HttpUrlField
    metadata_db_ref: str | None = Field(default=None, min_length=1, max_length=500)
    version: str | None = Field(default=None, min_length=1, max_length=50)


class InstanceRead(InstanceCreate):
    allocated_port: int | None = None
    allocated_redis_db: int | None = None
    model_config = ConfigDict(from_attributes=True)
    id: int
    status: str
    row_version: int
    created_at: datetime


class RoleAssignmentCreate(BaseModel):
    user_id: int = PositiveId
    tenant_id: int = PositiveId
    role_id: int = PositiveId
    assigned_by: int | None = OptionalPositiveId


class RoleAssignmentRead(RoleAssignmentCreate):
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_at: datetime


class ProvisioningDryRunRequest(BaseModel):
    tenant_slug: str = Field(min_length=1, max_length=120, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    deployment_type: DeploymentType = "dedicated"


class InstanceProvisionRequest(BaseModel):
    tenant_id: int = PositiveId
    deployment_type: DeploymentType = "docker"
    port: int | None = Field(default=None, ge=1, le=65535)
    redis_db: int | None = Field(default=None, ge=0, le=15)
    superset_admin_username: str = Field(default="admin", min_length=1, max_length=80)
    superset_admin_password: str | None = Field(default=None, min_length=10, max_length=1024)
    superset_admin_provider: Provider = "db"



class SupersetHealthRequest(BaseModel):
    base_url: str = HttpUrlField


class SupersetLoginProbeRequest(BaseModel):
    base_url: str = HttpUrlField
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=1024)
    provider: Provider = "db"


class SupersetAdminProbeRequest(SupersetLoginProbeRequest):
    include_users: bool = True
    include_roles: bool = True


class LocalProvisionPrepareRequest(BaseModel):
    tenant_id: int = PositiveId
    port: int = Field(default=8088, ge=1, le=65535)
    deployment_type: DeploymentType = "dedicated"


class SupersetUserSyncRequest(BaseModel):
    instance_id: int = PositiveId
    user_id: int = PositiveId
    platform_role_id: int = PositiveId
    superset_admin_secret_id: int | None = OptionalPositiveId
    superset_admin_username: str = Field(default="admin", min_length=1, max_length=80)
    superset_admin_password: str | None = Field(default=None, min_length=1, max_length=1024)
    superset_admin_provider: Provider = "db"
    superset_password: str = Field(min_length=10, max_length=1024)
    create_tenant_role: bool = True


class SupersetUserSyncResponse(BaseModel):
    instance_id: int
    user_id: int
    superset_user_id: int | None
    superset_role_id: int
    superset_role_name: str
    created_user: bool
    created_role: bool
    revoked_role_ids: list[int] = Field(default_factory=list)


class SupersetUserRevokeRequest(BaseModel):
    instance_id: int = PositiveId
    user_id: int = PositiveId
    superset_username: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.@-]{3,80}$")
    superset_admin_secret_id: int | None = OptionalPositiveId
    superset_admin_username: str = Field(default="admin", min_length=1, max_length=80)
    superset_admin_password: str | None = Field(default=None, min_length=1, max_length=1024)
    superset_admin_provider: Provider = "db"


class SupersetUserRevokeResponse(BaseModel):
    instance_id: int
    user_id: int
    superset_user_id: int | None
    disabled: bool
    revoked_role_ids: list[int] = Field(default_factory=list)


class SupersetCredentialIssueRequest(BaseModel):
    instance_id: int = PositiveId
    user_id: int = PositiveId
    platform_role_id: int = PositiveId
    superset_username: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.@-]{3,80}$")
    superset_password: str | None = Field(default=None, min_length=10, max_length=1024)
    password_length: int = Field(default=14, ge=10, le=64)
    superset_admin_secret_id: int | None = OptionalPositiveId
    superset_admin_username: str = Field(default="admin", min_length=1, max_length=80)
    superset_admin_password: str | None = Field(default=None, min_length=1, max_length=1024)
    superset_admin_provider: Provider = "db"
    create_tenant_role: bool = True


class SupersetLaunchAccessRequest(BaseModel):
    tenant_id: int = PositiveId
    user_id: int = PositiveId
    platform_role_id: int = PositiveId
    superset_username: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.@-]{3,80}$")
    superset_password: str | None = Field(default=None, min_length=10, max_length=1024)
    password_length: int = Field(default=14, ge=10, le=64)
    superset_admin_secret_id: int | None = OptionalPositiveId
    superset_admin_username: str = Field(default="admin", min_length=1, max_length=80)
    superset_admin_password: str | None = Field(default=None, min_length=1, max_length=1024)
    superset_admin_provider: Provider = "db"
    create_tenant_role: bool = True
    provision_if_missing: bool = True
    deployment_type: DeploymentType = "docker"
    port: int | None = Field(default=None, ge=1, le=65535)
    redis_db: int | None = Field(default=None, ge=0, le=15)
    force_new_instance: bool = False


class SupersetCredentialIssueResponse(BaseModel):
    instance_id: int
    tenant_id: int
    user_id: int
    platform_role_id: int
    superset_user_id: int | None
    superset_username: str
    superset_password: str
    superset_role_id: int
    superset_role_name: str
    created_user: bool
    created_role: bool
    revoked_role_ids: list[int] = Field(default_factory=list)
    credential_secret_id: int
    login_url: str


class SupersetRolePermissionSyncRequest(BaseModel):
    instance_id: int = PositiveId
    source_role_name: str = Field(min_length=1, max_length=100)
    target_role_name: str = Field(min_length=1, max_length=100)


class SupersetRolePermissionSyncResponse(BaseModel):
    instance_id: int
    source_role_name: str
    target_role_name: str
    source_permission_count: int
    target_permission_count_before: int
    target_permission_count_after: int
    inserted_permission_count: int


class SupersetAdminAuthRequest(BaseModel):
    instance_id: int = PositiveId
    superset_admin_secret_id: int | None = OptionalPositiveId
    superset_admin_username: str = Field(default="admin", min_length=1, max_length=80)
    superset_admin_password: str | None = Field(default=None, min_length=1, max_length=1024)
    superset_admin_provider: Provider = "db"


class SupersetDatabaseCreate(SupersetAdminAuthRequest):
    database_name: str = Field(min_length=1, max_length=250)
    sqlalchemy_uri: str = Field(min_length=1, max_length=4096)
    expose_in_sqllab: bool = True


class SupersetDatasetCreate(SupersetAdminAuthRequest):
    database_id: int = PositiveId
    table_name: str = Field(min_length=1, max_length=250)
    schema_name: str | None = Field(default=None, min_length=1, max_length=250)
    sql: str | None = Field(default=None, min_length=1, max_length=1000000)


class SupersetChartCreate(SupersetAdminAuthRequest):
    slice_name: str = Field(min_length=1, max_length=250)
    datasource_id: int = PositiveId
    datasource_type: Literal["table", "query"] = "table"
    viz_type: str = Field(default="table", min_length=1, max_length=100)
    params: dict | None = Field(default=None, max_length=200)
    dashboards: list[int] | None = Field(default=None, max_length=100)


class SupersetAssetResponse(BaseModel):
    instance_id: int
    result: dict


class SupersetAdminSecretCreate(BaseModel):
    instance_id: int = PositiveId
    username: str = Field(default="admin", min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=1024)
    provider: Provider = "db"


class SecretRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    tenant_id: int | None
    target_type: str
    target_id: str
    name: str
    created_by: int | None
    created_at: datetime
    rotated_at: datetime | None


class ServiceTokenIssueResponse(BaseModel):
    instance_id: int
    tenant_id: int
    token_type: Literal["Bearer"] = "Bearer"
    token: str
    expires_at: datetime
    rotated: bool
    delivery_note: str = "Deliver this token through the managed tenant secret path; it is returned only once."


class InstanceLifecycleUpdate(BaseModel):
    status: Literal["requested", "provisioning", "active", "suspended", "disabled", "deleted"]


class InstanceHealthCheckRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    instance_id: int
    tenant_id: int | None
    status: str
    latency_ms: int | None
    detail_json: str
    checked_at: datetime
