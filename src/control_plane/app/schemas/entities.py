from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field


class UserCreate(BaseModel):
    email: str
    display_name: str
    external_identity_id: str | None = None


class UserRead(UserCreate):
    model_config = ConfigDict(from_attributes=True)
    id: int
    status: str
    created_at: datetime


class TenantCreate(BaseModel):
    name: str
    slug: str = Field(pattern=r"^[a-z0-9-]+$")
    parent_tenant_id: int | None = None
    owner_user_id: int | None = None


class TenantRead(TenantCreate):
    model_config = ConfigDict(from_attributes=True)
    id: int
    status: str
    created_at: datetime


class InstanceCreate(BaseModel):
    tenant_id: int
    owner_user_id: int | None = None
    deployment_type: str = "dedicated"
    url: str
    metadata_db_ref: str | None = None
    version: str | None = None


class InstanceRead(InstanceCreate):
    model_config = ConfigDict(from_attributes=True)
    id: int
    status: str
    row_version: int
    created_at: datetime


class RoleAssignmentCreate(BaseModel):
    user_id: int
    tenant_id: int
    role_id: int
    assigned_by: int | None = None


class RoleAssignmentRead(RoleAssignmentCreate):
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_at: datetime


class ProvisioningDryRunRequest(BaseModel):
    tenant_slug: str
    deployment_type: str = "dedicated"


class InstanceProvisionRequest(BaseModel):
    tenant_id: int
    deployment_type: str = "docker"
    port: int | None = None
    redis_db: int | None = None
    superset_admin_username: str = "admin"
    superset_admin_password: str | None = None
    superset_admin_provider: str = "db"



class SupersetHealthRequest(BaseModel):
    base_url: str


class SupersetLoginProbeRequest(BaseModel):
    base_url: str
    username: str
    password: str
    provider: str = "db"


class SupersetAdminProbeRequest(SupersetLoginProbeRequest):
    include_users: bool = True
    include_roles: bool = True


class LocalProvisionPrepareRequest(BaseModel):
    tenant_id: int
    port: int = 8088
    deployment_type: str = "dedicated"


class SupersetUserSyncRequest(BaseModel):
    instance_id: int
    user_id: int
    platform_role_id: int
    superset_admin_secret_id: int | None = None
    superset_admin_username: str = "admin"
    superset_admin_password: str | None = None
    superset_admin_provider: str = "db"
    superset_password: str
    create_tenant_role: bool = True


class SupersetUserSyncResponse(BaseModel):
    instance_id: int
    user_id: int
    superset_user_id: int | None
    superset_role_id: int
    superset_role_name: str
    created_user: bool
    created_role: bool


class SupersetCredentialIssueRequest(BaseModel):
    instance_id: int
    user_id: int
    platform_role_id: int
    superset_username: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.@-]{3,80}$")
    superset_password: str | None = None
    password_length: int = Field(default=14, ge=10, le=64)
    superset_admin_secret_id: int | None = None
    superset_admin_username: str = "admin"
    superset_admin_password: str | None = None
    superset_admin_provider: str = "db"
    create_tenant_role: bool = True


class SupersetLaunchAccessRequest(BaseModel):
    tenant_id: int
    user_id: int
    platform_role_id: int
    superset_username: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.@-]{3,80}$")
    superset_password: str | None = None
    password_length: int = Field(default=14, ge=10, le=64)
    superset_admin_secret_id: int | None = None
    superset_admin_username: str = "admin"
    superset_admin_password: str | None = None
    superset_admin_provider: str = "db"
    create_tenant_role: bool = True
    provision_if_missing: bool = True
    deployment_type: str = "docker"
    port: int | None = None
    redis_db: int | None = None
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
    credential_secret_id: int
    login_url: str


class SupersetRolePermissionSyncRequest(BaseModel):
    instance_id: int
    source_role_name: str
    target_role_name: str


class SupersetRolePermissionSyncResponse(BaseModel):
    instance_id: int
    source_role_name: str
    target_role_name: str
    source_permission_count: int
    target_permission_count_before: int
    target_permission_count_after: int
    inserted_permission_count: int


class SupersetAdminAuthRequest(BaseModel):
    instance_id: int
    superset_admin_secret_id: int | None = None
    superset_admin_username: str = "admin"
    superset_admin_password: str | None = None
    superset_admin_provider: str = "db"


class SupersetDatabaseCreate(SupersetAdminAuthRequest):
    database_name: str
    sqlalchemy_uri: str
    expose_in_sqllab: bool = True


class SupersetDatasetCreate(SupersetAdminAuthRequest):
    database_id: int
    table_name: str
    schema_name: str | None = None
    sql: str | None = None


class SupersetChartCreate(SupersetAdminAuthRequest):
    slice_name: str
    datasource_id: int
    datasource_type: str = "table"
    viz_type: str = "table"
    params: dict | None = None
    dashboards: list[int] | None = None


class SupersetAssetResponse(BaseModel):
    instance_id: int
    result: dict


class SupersetAdminSecretCreate(BaseModel):
    instance_id: int
    username: str = "admin"
    password: str
    provider: str = "db"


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


class InstanceLifecycleUpdate(BaseModel):
    status: str


class InstanceHealthCheckRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    instance_id: int
    tenant_id: int | None
    status: str
    latency_ms: int | None
    detail_json: str
    checked_at: datetime
