from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from src.control_plane.app.core.config import get_settings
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


def _coerce_role_id(role: Any) -> int | None:
    if isinstance(role, int):
        return role
    if isinstance(role, str):
        return int(role) if role.isdigit() else None
    if isinstance(role, dict):
        for key in ("id", "pk", "value"):
            value = role.get(key)
            if isinstance(value, int):
                return value
            if isinstance(value, str) and value.isdigit():
                return int(value)
    return None


def existing_superset_user_role_ids(client: SupersetClient, access_token: str, user_id: int) -> list[int]:
    users = client.list_users(access_token).get("result", [])
    for user in users:
        if str(user.get("id")) != str(user_id):
            continue
        role_ids: list[int] = []
        for role in user.get("roles") or user.get("role_ids") or []:
            role_id = _coerce_role_id(role)
            if role_id is None:
                role_name = role.get("name") if isinstance(role, dict) else role if isinstance(role, str) else None
                if role_name:
                    role_id = client.find_role_id_by_name(access_token, role_name)
            if role_id is not None:
                role_ids.append(role_id)
        return role_ids
    return []


def tenant_metadata_database_url(instance: SupersetInstance) -> str:
    if not instance.metadata_db_ref:
        raise ValueError("Instance metadata_db_ref is empty")
    if "://" in instance.metadata_db_ref:
        return instance.metadata_db_ref
    settings = get_settings()
    return (
        "postgresql+psycopg://"
        f"{settings.tenant_database_user}:{settings.tenant_database_password}"
        f"@localhost:15432/{instance.metadata_db_ref}"
    )


def copy_role_permissions(instance: SupersetInstance, *, source_role_name: str, target_role_name: str) -> int:
    engine = create_engine(tenant_metadata_database_url(instance))
    with engine.begin() as conn:
        source_role_id = conn.execute(text("select id from ab_role where name = :name"), {"name": source_role_name}).scalar_one_or_none()
        target_role_id = conn.execute(text("select id from ab_role where name = :name"), {"name": target_role_name}).scalar_one_or_none()
        if source_role_id is None:
            raise ValueError(f"Superset base role not found: {source_role_name}")
        if target_role_id is None:
            raise ValueError(f"Superset tenant role not found: {target_role_name}")
        result = conn.execute(
            text(
                """
                insert into ab_permission_view_role (id, permission_view_id, role_id)
                select
                    (select coalesce(max(id), 0) from ab_permission_view_role)
                    + row_number() over (order by source.permission_view_id),
                    source.permission_view_id,
                    :target_role_id
                from (
                    select permission_view_id
                    from ab_permission_view_role
                    where role_id = :source_role_id
                ) source
                where not exists (
                    select 1
                    from ab_permission_view_role existing
                    where existing.permission_view_id = source.permission_view_id
                      and existing.role_id = :target_role_id
                )
                """
            ),
            {"source_role_id": source_role_id, "target_role_id": target_role_id},
        )
        return result.rowcount or 0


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
        copy_role_permissions(instance, source_role_name=base_role_name, target_role_name=role_name)
        return existing_role_id, role_name, False
    created = client.create_role(access_token, csrf_token, role_name)
    role_id = int(created.get("id"))
    copy_role_permissions(instance, source_role_name=base_role_name, target_role_name=role_name)
    return role_id, role_name, True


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
    superset_username: str | None = None,
    fail_if_user_exists: bool = False,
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

    username = superset_username or username_from_email(user.email)
    first_name, last_name = split_display_name(user.display_name)
    existing_user_id = client.find_user_id_by_username(access_token, username)
    if existing_user_id is None:
        existing_user_id = client.find_user_id_by_email(access_token, user.email)
    if existing_user_id:
        if fail_if_user_exists:
            raise ValueError(f"Superset username already exists: {username}")
        existing_role_ids = existing_superset_user_role_ids(client, access_token, existing_user_id)
        revoked_role_ids = sorted(set(existing_role_ids) - {role_id})
        client.update_user(
            access_token,
            csrf_token,
            existing_user_id,
            username=username,
            first_name=first_name,
            last_name=last_name,
            email=user.email,
            password=superset_password,
            role_ids=[role_id],
        )
        return {
            "superset_user_id": existing_user_id,
            "superset_role_id": role_id,
            "superset_role_name": role_name,
            "created_user": False,
            "created_role": created_role,
            "revoked_role_ids": revoked_role_ids,
        }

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
        "revoked_role_ids": [],
    }


def revoke_superset_user_access(
    *,
    instance: SupersetInstance,
    user_email: str,
    user_username: str | None,
    admin_username: str,
    admin_password: str,
    admin_provider: str,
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
    users = client.list_users(access_token).get("result", [])
    target = next(
        (
            row
            for row in users
            if (user_username and row.get("username") == user_username)
            or row.get("email") == user_email
        ),
        None,
    )
    if target is None:
        return {"superset_user_id": None, "disabled": False, "revoked_role_ids": []}

    existing_role_ids = existing_superset_user_role_ids(client, access_token, int(target["id"]))
    username = target.get("username") or user_username or username_from_email(user_email)
    client.update_user(
        access_token,
        csrf_token,
        int(target["id"]),
        username=username,
        first_name=target.get("first_name") or "User",
        last_name=target.get("last_name") or "",
        email=target.get("email") or user_email,
        role_ids=[],
        password=None,
        active=False,
    )
    return {
        "superset_user_id": int(target["id"]),
        "disabled": True,
        "revoked_role_ids": sorted(set(existing_role_ids)),
    }
