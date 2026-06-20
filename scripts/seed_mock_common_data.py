from datetime import date

from sqlalchemy import text

from src.control_plane.app.core.config import get_settings
from src.control_plane.app.db.session import Base, SessionLocal, engine
from src.control_plane.app.models.entities import (
    InstanceHealthCheck,
    PlatformRole,
    Status,
    SupersetInstance,
    Tenant,
    User,
    UserTenantRole,
)


DEFAULT_ROLES = [
    ("Super Admin", "Full platform access", 100),
    ("Admin", "Organization administrator", 80),
    ("Manager", "Team or department manager", 50),
    ("User", "Superset workspace user", 10),
]


def get_or_create(db, model, defaults=None, **lookup):
    existing = db.query(model).filter_by(**lookup).first()
    if existing:
        return existing, False
    obj = model(**lookup, **(defaults or {}))
    db.add(obj)
    db.commit()
    db.refresh(obj)
    return obj, True


def ensure_role_assignments(db, tenant: Tenant, assignments: list[tuple[User, str]], assigned_by: int | None) -> None:
    roles = {role.name: role for role in db.query(PlatformRole).all()}
    for user, role_name in assignments:
        role = roles[role_name]
        get_or_create(
            db,
            UserTenantRole,
            user_id=user.id,
            tenant_id=tenant.id,
            role_id=role.id,
            defaults={"assigned_by": assigned_by},
        )


def ensure_instance(db, tenant: Tenant, owner_user_id: int, port: int, status: Status = Status.active) -> SupersetInstance:
    metadata_db_ref = f"superset_{tenant.slug.replace('-', '_')}"
    existing = (
        db.query(SupersetInstance)
        .filter(
            SupersetInstance.tenant_id == tenant.id,
            SupersetInstance.status != Status.deleted,
        )
        .order_by(SupersetInstance.id.desc())
        .first()
    )
    if existing:
        return existing
    instance = SupersetInstance(
        tenant_id=tenant.id,
        owner_user_id=owner_user_id,
        deployment_type="docker",
        url=f"http://localhost:{port}",
        metadata_db_ref=metadata_db_ref,
        status=status,
        version="3.1.0",
    )
    db.add(instance)
    db.commit()
    db.refresh(instance)
    return instance


def seed_control_plane() -> dict:
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        for name, description, rank in DEFAULT_ROLES:
            get_or_create(db, PlatformRole, name=name, defaults={"description": description, "level_rank": rank})

        super_admin, _ = get_or_create(
            db,
            User,
            email="mock.superadmin@example.local",
            defaults={"display_name": "Mock Super Admin"},
        )
        admin, _ = get_or_create(
            db,
            User,
            email="mock.admin@example.local",
            defaults={"display_name": "Mock Org Admin", "created_by": super_admin.id},
        )
        finance_manager, _ = get_or_create(
            db,
            User,
            email="mock.finance.manager@example.local",
            defaults={"display_name": "Mock Finance Manager", "created_by": admin.id},
        )
        ops_manager, _ = get_or_create(
            db,
            User,
            email="mock.ops.manager@example.local",
            defaults={"display_name": "Mock Ops Manager", "created_by": admin.id},
        )
        analyst, _ = get_or_create(
            db,
            User,
            email="mock.analyst@example.local",
            defaults={"display_name": "Mock Analyst", "created_by": finance_manager.id},
        )

        root, _ = get_or_create(
            db,
            Tenant,
            slug="mock-global",
            defaults={"name": "Mock Global Holdings", "owner_user_id": super_admin.id, "created_by": super_admin.id},
        )
        finance, _ = get_or_create(
            db,
            Tenant,
            slug="mock-finance",
            defaults={
                "name": "Mock Finance Division",
                "parent_tenant_id": root.id,
                "owner_user_id": admin.id,
                "created_by": super_admin.id,
            },
        )
        operations, _ = get_or_create(
            db,
            Tenant,
            slug="mock-operations",
            defaults={
                "name": "Mock Operations Division",
                "parent_tenant_id": root.id,
                "owner_user_id": ops_manager.id,
                "created_by": super_admin.id,
            },
        )

        ensure_role_assignments(
            db,
            root,
            [
                (super_admin, "Super Admin"),
                (admin, "Admin"),
                (finance_manager, "Manager"),
                (analyst, "User"),
            ],
            assigned_by=super_admin.id,
        )
        ensure_role_assignments(
            db,
            finance,
            [
                (admin, "Admin"),
                (finance_manager, "Manager"),
                (finance_manager, "User"),
                (analyst, "User"),
            ],
            assigned_by=admin.id,
        )
        ensure_role_assignments(
            db,
            operations,
            [
                (admin, "Admin"),
                (ops_manager, "Manager"),
                (analyst, "User"),
            ],
            assigned_by=admin.id,
        )

        root_instance = ensure_instance(db, root, super_admin.id, 8093)
        finance_instance = ensure_instance(db, finance, admin.id, 8094)
        operations_instance = ensure_instance(db, operations, ops_manager.id, 8095)

        for instance in [root_instance, finance_instance, operations_instance]:
            if not db.query(InstanceHealthCheck).filter_by(instance_id=instance.id, status="mock-ok").first():
                db.add(
                    InstanceHealthCheck(
                        instance_id=instance.id,
                        tenant_id=instance.tenant_id,
                        status="mock-ok",
                        latency_ms=24,
                        detail_json='{"seeded": true, "health": "mock"}',
                    )
                )
        db.commit()

        return {
            "tenants": [root.slug, finance.slug, operations.slug],
            "users": [super_admin.email, admin.email, finance_manager.email, ops_manager.email, analyst.email],
            "instances": [root_instance.id, finance_instance.id, operations_instance.id],
        }
    finally:
        db.close()


def seed_reporting_tables() -> None:
    sales_rows = [
        (1, "mock-global", date(2026, 1, 31), "North", "Analytics Platform", 125000, 42),
        (2, "mock-global", date(2026, 2, 28), "South", "Analytics Platform", 139500, 47),
        (3, "mock-finance", date(2026, 1, 31), "Treasury", "Executive Dashboards", 76000, 18),
        (4, "mock-finance", date(2026, 2, 28), "FP&A", "Executive Dashboards", 84500, 22),
        (5, "mock-operations", date(2026, 1, 31), "Logistics", "Operational Monitoring", 98000, 31),
        (6, "mock-operations", date(2026, 2, 28), "Support", "Operational Monitoring", 103250, 35),
    ]
    usage_rows = [
        (1, "mock-global", "Super Admin", 38, 11, 6),
        (2, "mock-global", "Admin", 64, 22, 8),
        (3, "mock-finance", "Manager", 51, 18, 5),
        (4, "mock-finance", "User", 96, 27, 3),
        (5, "mock-operations", "Manager", 45, 16, 4),
        (6, "mock-operations", "User", 88, 24, 2),
    ]

    with engine.begin() as conn:
        conn.execute(
            text(
                """
                create table if not exists mock_revenue_metrics (
                    id integer primary key,
                    tenant_slug varchar(120) not null,
                    metric_month date not null,
                    department varchar(120) not null,
                    product_line varchar(160) not null,
                    revenue numeric(12, 2) not null,
                    active_accounts integer not null
                )
                """
            )
        )
        conn.execute(
            text(
                """
                create table if not exists mock_superset_usage (
                    id integer primary key,
                    tenant_slug varchar(120) not null,
                    platform_role varchar(100) not null,
                    logins_30d integer not null,
                    charts_viewed_30d integer not null,
                    charts_created_30d integer not null
                )
                """
            )
        )
        conn.execute(
            text(
                """
                insert into mock_revenue_metrics
                    (id, tenant_slug, metric_month, department, product_line, revenue, active_accounts)
                values
                    (:id, :tenant_slug, :metric_month, :department, :product_line, :revenue, :active_accounts)
                on conflict (id) do update set
                    tenant_slug = excluded.tenant_slug,
                    metric_month = excluded.metric_month,
                    department = excluded.department,
                    product_line = excluded.product_line,
                    revenue = excluded.revenue,
                    active_accounts = excluded.active_accounts
                """
            ),
            [
                {
                    "id": row[0],
                    "tenant_slug": row[1],
                    "metric_month": row[2],
                    "department": row[3],
                    "product_line": row[4],
                    "revenue": row[5],
                    "active_accounts": row[6],
                }
                for row in sales_rows
            ],
        )
        conn.execute(
            text(
                """
                insert into mock_superset_usage
                    (id, tenant_slug, platform_role, logins_30d, charts_viewed_30d, charts_created_30d)
                values
                    (:id, :tenant_slug, :platform_role, :logins_30d, :charts_viewed_30d, :charts_created_30d)
                on conflict (id) do update set
                    tenant_slug = excluded.tenant_slug,
                    platform_role = excluded.platform_role,
                    logins_30d = excluded.logins_30d,
                    charts_viewed_30d = excluded.charts_viewed_30d,
                    charts_created_30d = excluded.charts_created_30d
                """
            ),
            [
                {
                    "id": row[0],
                    "tenant_slug": row[1],
                    "platform_role": row[2],
                    "logins_30d": row[3],
                    "charts_viewed_30d": row[4],
                    "charts_created_30d": row[5],
                }
                for row in usage_rows
            ],
        )


def main() -> None:
    settings = get_settings()
    summary = seed_control_plane()
    seed_reporting_tables()
    print("Mock common data seeded.")
    print(f"control_plane_sqlalchemy_uri={settings.database_url}")
    print("superset_local_sqlalchemy_uri=postgresql+psycopg:///<database_name>")
    print("mock_reporting_tables=mock_revenue_metrics,mock_superset_usage")
    print(f"mock_tenants={','.join(summary['tenants'])}")
    print(f"mock_users={','.join(summary['users'])}")
    print(f"mock_instance_ids={','.join(str(instance_id) for instance_id in summary['instances'])}")


if __name__ == "__main__":
    main()
