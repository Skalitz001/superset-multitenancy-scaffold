from sqlalchemy import inspect

from src.control_plane.app.core.config import get_settings
from src.control_plane.app.db.session import Base, SessionLocal, engine
from src.control_plane.app.models.entities import PlatformRole

DEFAULT_ROLES = [
    ("Super Admin", "Full platform access", 100),
    ("Admin", "Organization administrator", 80),
    ("Manager", "Team or department manager", 50),
    ("User", "Superset workspace user", 10),
]

REQUIRED_TABLES = {
    "users",
    "tenants",
    "platform_roles",
    "user_tenant_roles",
    "superset_instances",
    "provisioning_idempotency_keys",
    "provisioning_jobs",
    "provisioning_outbox_events",
    "revoked_sessions",
    "secrets",
    "service_tokens",
    "instance_health_checks",
    "audit_events",
}


def ensure_schema_ready_for_seed() -> None:
    settings = get_settings()
    if settings.app_env.lower() not in {"prod", "production"}:
        Base.metadata.create_all(bind=engine)
        return

    existing_tables = set(inspect(engine).get_table_names())
    missing = sorted(REQUIRED_TABLES - existing_tables)
    if missing:
        raise RuntimeError(
            "Production database schema is incomplete; run python scripts/migrate_db.py before seeding. "
            + "Missing tables: "
            + ", ".join(missing)
        )


def main():
    ensure_schema_ready_for_seed()
    db = SessionLocal()
    try:
        for name, description, rank in DEFAULT_ROLES:
            if not db.query(PlatformRole).filter_by(name=name).first():
                db.add(PlatformRole(name=name, description=description, level_rank=rank))
        db.commit()
        print("Database initialized with default platform roles.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
