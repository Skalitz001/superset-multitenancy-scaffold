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
    superset_admin_username: str = "admin"
    superset_admin_password: str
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
