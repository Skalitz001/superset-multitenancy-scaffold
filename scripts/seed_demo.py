from src.control_plane.app.db.session import Base, SessionLocal, engine
from src.control_plane.app.models.entities import PlatformRole, SupersetInstance, Tenant, User, UserTenantRole
from src.control_plane.app.provisioning.local_files import write_tenant_superset_config
from src.control_plane.app.services.audit import record_audit_event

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


def main():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        for name, description, rank in DEFAULT_ROLES:
            get_or_create(db, PlatformRole, name=name, defaults={"description": description, "level_rank": rank})

        super_admin, _ = get_or_create(
            db,
            User,
            email="superadmin@example.local",
            defaults={"display_name": "Demo Super Admin"},
        )
        tenant, tenant_created = get_or_create(
            db,
            Tenant,
            slug="tenant-a",
            defaults={"name": "Tenant A", "owner_user_id": super_admin.id},
        )
        admin_role = db.query(PlatformRole).filter_by(name="Admin").one()
        manager_role = db.query(PlatformRole).filter_by(name="Manager").one()
        assignment, _ = get_or_create(
            db,
            UserTenantRole,
            user_id=super_admin.id,
            tenant_id=tenant.id,
            role_id=admin_role.id,
            defaults={"assigned_by": super_admin.id},
        )
        manager, _ = get_or_create(
            db,
            User,
            email="manager.tenant.a@example.local",
            defaults={"display_name": "Tenant A Manager", "created_by": super_admin.id},
        )
        manager_assignment, _ = get_or_create(
            db,
            UserTenantRole,
            user_id=manager.id,
            tenant_id=tenant.id,
            role_id=manager_role.id,
            defaults={"assigned_by": super_admin.id},
        )

        config_path = write_tenant_superset_config(tenant_slug=tenant.slug, port=8088)
        instance, instance_created = get_or_create(
            db,
            SupersetInstance,
            tenant_id=tenant.id,
            url="http://localhost:8088",
            defaults={
                "owner_user_id": super_admin.id,
                "deployment_type": "dedicated",
                "metadata_db_ref": "postgresql+psycopg://superset:superset@localhost:15432/superset",
            },
        )
        instance.metadata_db_ref = "postgresql+psycopg://superset:superset@localhost:15432/superset"
        db.commit()

        if tenant_created:
            record_audit_event(db, action="demo.tenant_created", target_type="tenant", target_id=tenant.id, tenant_id=tenant.id)
        if instance_created:
            record_audit_event(db, action="demo.instance_registered", target_type="superset_instance", target_id=instance.id, tenant_id=tenant.id)

        print("Demo seed complete")
        print(f"user_id={super_admin.id} email={super_admin.email}")
        print(f"tenant_id={tenant.id} slug={tenant.slug}")
        print(f"role_assignment_id={assignment.id}")
        print(f"manager_user_id={manager.id} email={manager.email}")
        print(f"manager_role_id={manager_role.id} role_assignment_id={manager_assignment.id}")
        print(f"instance_id={instance.id} url={instance.url}")
        print(f"tenant_config={config_path}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
