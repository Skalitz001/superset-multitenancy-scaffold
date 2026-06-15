from sqlalchemy.orm import Session

from src.control_plane.app.models.entities import PlatformRole, Tenant, UserTenantRole


def get_descendant_tenant_ids(db: Session, tenant_id: int) -> set[int]:
    """Return tenant_id plus all descendants using an adjacency-list traversal."""
    descendants: set[int] = {tenant_id}
    frontier = [tenant_id]
    while frontier:
        children = db.query(Tenant.id).filter(Tenant.parent_tenant_id.in_(frontier)).all()
        frontier = [row[0] for row in children if row[0] not in descendants]
        descendants.update(frontier)
    return descendants


def is_descendant_or_self(db: Session, ancestor_tenant_id: int, candidate_tenant_id: int) -> bool:
    return candidate_tenant_id in get_descendant_tenant_ids(db, ancestor_tenant_id)


def get_highest_role_rank(db: Session, user_id: int, tenant_id: int) -> int | None:
    result = (
        db.query(PlatformRole.level_rank)
        .join(UserTenantRole, UserTenantRole.role_id == PlatformRole.id)
        .filter(UserTenantRole.user_id == user_id, UserTenantRole.tenant_id == tenant_id)
        .order_by(PlatformRole.level_rank.desc())
        .first()
    )
    return result[0] if result else None
