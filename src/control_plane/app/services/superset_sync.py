from sqlalchemy.orm import Session

from src.control_plane.app.integrations.superset_client import SupersetClient, SupersetCredentials
from src.control_plane.app.models.entities import PlatformRole, SupersetInstance, Tenant, User

BASE_ROLE_BY_PLATFORM_ROLE = {
    "Super Admin": "Admin",
    "Admin": "Admin",
    "Manager": "Alpha",
    "User": "Gamma",
}


def tenant_role_name(*, tenant_slug: str, platform_role_name: str) -> str:
    normalized_role = platform_role_name.replace(" ", "")
    normalized_tenant = "".join(part.capitalize() for part in tenant_slug.split("-"))
    return f"{normalized_tenant}{normalized_role}"


def username_from_email(email: str) -> str:
    return email.split("@", 1)[0].replace(".", "_").replace("-", "_")


def split_display_name(display_name: str) -> tuple[str, str]:
    parts = display_name.strip().split(maxsplit=1)
    if not parts:
        return "User", ""
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], parts[1]


def resolve_superset_role(
    db: Session,
    *,
    client: SupersetClient,
    access_token: str,
    csrf_token: str,
    instance: SupersetInstance,
    platform_role: PlatformRole,
    create_tenant_role: bool,
) -> tuple[int, str, bool]:
    # MVP: sync to Superset's built-in base roles by default. If tenant-specific
    # roles are requested, create/find a named tenant role. Permission copying is
    # a later hardening step.
    base_role_name = BASE_ROLE_BY_PLATFORM_ROLE.get(platform_role.name, "Gamma")

    if not create_tenant_role:
        role_id = client.find_role_id_by_name(access_token, base_role_name)
        if role_id is None:
            raise ValueError(f"Superset base role not found: {base_role_name}")
        return role_id, base_role_name, False

    tenant = db.get(Tenant, instance.tenant_id)
    tenant_slug = tenant.slug if tenant else f"tenant-{instance.tenant_id}"
    role_name = tenant_role_name(tenant_slug=tenant_slug, platform_role_name=platform_role.name)
    existing_role_id = client.find_role_id_by_name(access_token, role_name)
    if existing_role_id:
        return existing_role_id, role_name, False
    created = client.create_role(access_token, csrf_token, role_name)
    return int(created.get("id")), role_name, True


def sync_control_plane_user_to_superset(
    db: Session,
    *,
    instance: SupersetInstance,
    user: User,
    platform_role: PlatformRole,
    admin_username: str,
    admin_password: str,
    admin_provider: str,
    superset_password: str,
    create_tenant_role: bool = True,
) -> dict:
    client = SupersetClient(instance.url)
    credentials = SupersetCredentials(
        base_url=instance.url,
        username=admin_username,
        password=admin_password,
        provider=admin_provider,
    )
    access_token = client.login(credentials)
    csrf_token = client.csrf_token(access_token)
    role_id, role_name, created_role = resolve_superset_role(
        db,
        client=client,
        access_token=access_token,
        csrf_token=csrf_token,
        instance=instance,
        platform_role=platform_role,
        create_tenant_role=create_tenant_role,
    )

    username = username_from_email(user.email)
    existing_user_id = client.find_user_id_by_username(access_token, username)
    if existing_user_id:
        return {
            "superset_user_id": existing_user_id,
            "superset_role_id": role_id,
            "superset_role_name": role_name,
            "created_user": False,
            "created_role": created_role,
        }

    first_name, last_name = split_display_name(user.display_name)
    created_user = client.create_user(
        access_token,
        csrf_token,
        username=username,
        first_name=first_name,
        last_name=last_name,
        email=user.email,
        password=superset_password,
        role_ids=[role_id],
    )
    return {
        "superset_user_id": int(created_user.get("id")),
        "superset_role_id": role_id,
        "superset_role_name": role_name,
        "created_user": True,
        "created_role": created_role,
    }
