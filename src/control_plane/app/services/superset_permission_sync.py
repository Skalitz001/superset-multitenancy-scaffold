from sqlalchemy import create_engine, text

from src.control_plane.app.models.entities import SupersetInstance
from src.control_plane.app.services.superset_sync import BASE_ROLE_BY_PLATFORM_ROLE


def metadata_database_url(instance: SupersetInstance) -> str:
    if not instance.metadata_db_ref:
        raise ValueError("Instance metadata_db_ref is empty")
    if "://" in instance.metadata_db_ref:
        return instance.metadata_db_ref
    return f"postgresql+psycopg:///{instance.metadata_db_ref}"


def copy_superset_role_permissions_local(
    instance: SupersetInstance,
    *,
    source_role_name: str,
    target_role_name: str,
) -> dict:
    """Copy permissions between Superset roles by writing to metadata DB.

    This is intended for dedicated local Superset instances where the control
    plane can access the tenant metadata database. For production, prefer a
    dedicated Superset-side API/CLI command or a secured service account.
    """
    engine = create_engine(metadata_database_url(instance))
    with engine.begin() as conn:
        source_role_id = conn.execute(
            text("select id from ab_role where name = :name"), {"name": source_role_name}
        ).scalar_one_or_none()
        target_role_id = conn.execute(
            text("select id from ab_role where name = :name"), {"name": target_role_name}
        ).scalar_one_or_none()
        if source_role_id is None:
            raise ValueError(f"Source Superset role not found: {source_role_name}")
        if target_role_id is None:
            raise ValueError(f"Target Superset role not found: {target_role_name}")

        source_permission_ids = [
            row[0]
            for row in conn.execute(
                text(
                    """
                    select permission_view_id
                    from ab_permission_view_role
                    where role_id = :role_id
                    """
                ),
                {"role_id": source_role_id},
            ).all()
        ]
        before_count = conn.execute(
            text(
                """
                select count(*)
                from ab_permission_view_role
                where role_id = :role_id
                """
            ),
            {"role_id": target_role_id},
        ).scalar_one()

        inserted_result = conn.execute(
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
        inserted = inserted_result.rowcount or 0

        after_count = conn.execute(
            text(
                """
                select count(*)
                from ab_permission_view_role
                where role_id = :role_id
                """
            ),
            {"role_id": target_role_id},
        ).scalar_one()

    return {
        "metadata_database_url": metadata_database_url(instance),
        "source_role_name": source_role_name,
        "target_role_name": target_role_name,
        "source_permission_count": len(source_permission_ids),
        "target_permission_count_before": before_count,
        "target_permission_count_after": after_count,
        "inserted_permission_count": inserted,
    }


def base_role_for_platform_role(platform_role_name: str) -> str:
    return BASE_ROLE_BY_PLATFORM_ROLE.get(platform_role_name, "Gamma")
