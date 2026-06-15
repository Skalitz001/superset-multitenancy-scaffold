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
