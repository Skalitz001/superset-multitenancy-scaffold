import pytest
from pydantic import ValidationError

from src.control_plane.app.schemas.entities import (
    InstanceCreate,
    InstanceLifecycleUpdate,
    InstanceProvisionRequest,
    SupersetDatabaseCreate,
    SupersetLaunchAccessRequest,
    TenantCreate,
    UserCreate,
)


@pytest.mark.parametrize(
    ("model", "payload"),
    [
        (UserCreate, {"email": "not-an-email", "display_name": "User"}),
        (UserCreate, {"email": "user@example.com", "display_name": "x" * 256}),
        (TenantCreate, {"name": "Tenant", "slug": "../tenant"}),
        (TenantCreate, {"name": "Tenant", "slug": "tenant", "owner_user_id": 0}),
        (InstanceCreate, {"tenant_id": 1, "deployment_type": "kubernetes", "url": "https://tenant.example.com"}),
        (InstanceCreate, {"tenant_id": 1, "url": "file:///etc/passwd"}),
        (InstanceProvisionRequest, {"tenant_id": 1, "port": 65536}),
        (InstanceProvisionRequest, {"tenant_id": 1, "redis_db": 16}),
        (SupersetLaunchAccessRequest, {"tenant_id": -1, "user_id": 1, "platform_role_id": 1}),
        (InstanceLifecycleUpdate, {"status": "unknown"}),
        (
            SupersetDatabaseCreate,
            {
                "instance_id": 1,
                "database_name": "reporting",
                "sqlalchemy_uri": "x" * 4097,
            },
        ),
    ],
)
def test_request_models_reject_invalid_boundary_values(model, payload):
    with pytest.raises(ValidationError):
        model.model_validate(payload)


def test_instance_provision_accepts_boundary_port_and_redis_values():
    payload = InstanceProvisionRequest(tenant_id=1, port=65535, redis_db=15)

    assert payload.port == 65535
    assert payload.redis_db == 15
