from sqlalchemy.orm import Session

from src.control_plane.app.models.entities import PlatformRole, Tenant, UserTenantRole

SUPER_ADMIN_RANK = 100
ADMIN_RANK = 80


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


def get_highest_scope_rank(db: Session, user_id: int, target_tenant_id: int) -> int | None:
    assignments = (
        db.query(UserTenantRole.tenant_id, PlatformRole.level_rank)
        .join(PlatformRole, UserTenantRole.role_id == PlatformRole.id)
        .filter(UserTenantRole.user_id == user_id)
        .all()
    )
    ranks = [rank for tenant_id, rank in assignments if is_descendant_or_self(db, tenant_id, target_tenant_id)]
    return max(ranks) if ranks else None


def has_global_super_admin(db: Session, user_id: int) -> bool:
    return (
        db.query(UserTenantRole.id)
        .join(PlatformRole, UserTenantRole.role_id == PlatformRole.id)
        .filter(UserTenantRole.user_id == user_id, PlatformRole.level_rank >= SUPER_ADMIN_RANK)
        .first()
        is not None
    )


def can_manage_tenant(db: Session, user_id: int, tenant_id: int, minimum_rank: int = ADMIN_RANK) -> bool:
    if has_global_super_admin(db, user_id):
        return True
    rank = get_highest_scope_rank(db, user_id, tenant_id)
    return rank is not None and rank >= minimum_rank


def can_assign_role(db: Session, actor_user_id: int, tenant_id: int, role: PlatformRole) -> bool:
    if has_global_super_admin(db, actor_user_id):
        return True
    actor_rank = get_highest_scope_rank(db, actor_user_id, tenant_id)
    return actor_rank is not None and actor_rank > role.level_rank
