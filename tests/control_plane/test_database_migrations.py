import os
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from scripts import init_db
from src.control_plane.app.core.config import get_settings
from src.control_plane.app.db.readiness import database_schema_revision_state
from src.control_plane.app.db.session import Base
from src.control_plane.app.models import entities  # noqa: F401

TIMESTAMP_COLUMNS = {
    "users": ("created_at",),
    "tenants": ("created_at", "updated_at"),
    "user_tenant_roles": ("created_at",),
    "superset_instances": ("created_at", "updated_at"),
    "provisioning_idempotency_keys": ("created_at",),
    "provisioning_jobs": ("created_at",),
    "provisioning_outbox_events": ("available_at", "created_at"),
    "revoked_sessions": ("revoked_at",),
    "secrets": ("created_at", "rotated_at"),
    "service_tokens": ("created_at",),
    "instance_health_checks": ("checked_at",),
    "audit_events": ("created_at",),
}


def test_control_plane_model_foreign_keys_are_restrictive():
    foreign_keys = [
        (table.name, column.name, foreign_key.target_fullname, foreign_key.ondelete)
        for table in Base.metadata.tables.values()
        for column in table.columns
        for foreign_key in column.foreign_keys
    ]

    assert foreign_keys
    assert all(ondelete == "RESTRICT" for _, _, _, ondelete in foreign_keys)


def test_control_plane_model_timestamps_are_utc_and_database_defaulted():
    for table_name, column_names in TIMESTAMP_COLUMNS.items():
        table = Base.metadata.tables[table_name]
        for column_name in column_names:
            column = table.columns[column_name]
            assert column.type.timezone is True
            if column_name != "rotated_at":
                assert column.server_default is not None


def test_alembic_baseline_creates_complete_control_plane_schema(tmp_path, monkeypatch):
    db_path = tmp_path / "control_plane.sqlite"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    get_settings.cache_clear()
    try:
        command.upgrade(Config("alembic.ini"), "head")
    finally:
        get_settings.cache_clear()

    engine = create_engine(f"sqlite:///{db_path}")
    inspector = inspect(engine)

    assert set(inspector.get_table_names()) >= init_db.REQUIRED_TABLES | {"alembic_version"}
    assert {column["name"] for column in inspector.get_columns("superset_instances")} >= {
        "tenant_id",
        "status",
        "updated_at",
        "row_version",
        "allocated_port",
        "allocated_redis_db",
    }
    assert "key_version" in {column["name"] for column in inspector.get_columns("secrets")}
    assert {column["name"] for column in inspector.get_columns("provisioning_idempotency_keys")} >= {
        "actor_user_id",
        "idempotency_key",
        "request_hash",
        "instance_id",
    }
    assert {column["name"] for column in inspector.get_columns("provisioning_jobs")} >= {
        "instance_id",
        "tenant_id",
        "actor_user_id",
        "status",
        "current_step",
        "attempt_count",
        "last_error",
        "lease_expires_at",
    }

    assert {column["name"] for column in inspector.get_columns("provisioning_outbox_events")} >= {
        "event_type",
        "aggregate_type",
        "aggregate_id",
        "tenant_id",
        "actor_user_id",
        "payload_json",
        "status",
        "attempt_count",
        "available_at",
        "processed_at",
        "last_error",
    }

    outbox_indexes = {index["name"] for index in inspector.get_indexes("provisioning_outbox_events")}
    assert "ix_provisioning_outbox_status_available" in outbox_indexes
    assert "ix_provisioning_outbox_tenant_created" in outbox_indexes

    assert {column["name"] for column in inspector.get_columns("service_tokens")} >= {
        "instance_id",
        "tenant_id",
        "jti",
        "expires_at",
        "revoked_at",
        "created_by",
    }
    service_token_indexes = {index["name"] for index in inspector.get_indexes("service_tokens")}
    assert "ix_service_tokens_instance_active" in service_token_indexes
    service_token_unique_constraints = {
        constraint["name"] for constraint in inspector.get_unique_constraints("service_tokens")
    }
    assert "uq_service_tokens_jti" in service_token_unique_constraints

    assert {column["name"] for column in inspector.get_columns("revoked_sessions")} >= {
        "jti",
        "user_id",
        "expires_at",
        "revoked_at",
    }
    revoked_indexes = {index["name"] for index in inspector.get_indexes("revoked_sessions")}
    assert "ix_revoked_sessions_expires" in revoked_indexes
    indexes_by_table = {
        table: {index["name"] for index in inspector.get_indexes(table)}
        for table in ("users", "tenants", "superset_instances", "secrets", "audit_events")
    }
    assert "ix_tenants_parent_status" in indexes_by_table["tenants"]
    assert "uq_users_external_identity_id" in indexes_by_table["users"]
    assert "ix_superset_instances_tenant_status" in indexes_by_table["superset_instances"]
    assert "ix_secrets_tenant_target" in indexes_by_table["secrets"]
    assert "ix_audit_events_tenant_created" in indexes_by_table["audit_events"]

    foreign_keys = [
        foreign_key
        for table in init_db.REQUIRED_TABLES
        for foreign_key in inspector.get_foreign_keys(table)
    ]
    assert foreign_keys
    assert all(
        foreign_key.get("options", {}).get("ondelete") == "RESTRICT"
        for foreign_key in foreign_keys
    )

    for table_name, column_names in TIMESTAMP_COLUMNS.items():
        columns = {column["name"]: column for column in inspector.get_columns(table_name)}
        for column_name in column_names:
            assert columns[column_name]["type"] is not None
            if column_name != "rotated_at":
                assert columns[column_name]["default"] is not None

    unique_constraints = {
        constraint["name"]
        for constraint in inspector.get_unique_constraints("user_tenant_roles")
    }
    assert "uq_user_tenant_roles_user_tenant_role" in unique_constraints

    instance_unique_constraints = {
        constraint["name"]
        for constraint in inspector.get_unique_constraints("superset_instances")
    }
    assert "uq_superset_instances_allocated_port" in instance_unique_constraints
    assert "uq_superset_instances_allocated_redis_db" in instance_unique_constraints

    secret_unique_constraints = {
        constraint["name"]
        for constraint in inspector.get_unique_constraints("secrets")
    }
    assert "uq_secrets_target_name_version" in secret_unique_constraints

    outbox_unique_constraints = {
        constraint["name"]
        for constraint in inspector.get_unique_constraints("provisioning_outbox_events")
    }
    assert "uq_provisioning_outbox_event_aggregate" in outbox_unique_constraints

    with engine.connect() as connection:
        current_heads, expected_heads = database_schema_revision_state(connection)
    assert current_heads == expected_heads == ("20260716_0008",)


def test_alembic_upgrade_and_downgrade_against_postgresql(monkeypatch):
    database_url = os.getenv("CONTROL_PLANE_POSTGRES_URL")
    if not database_url:
        pytest.skip("CONTROL_PLANE_POSTGRES_URL is not configured")

    monkeypatch.setenv("DATABASE_URL", database_url)
    get_settings.cache_clear()
    try:
        alembic_config = Config("alembic.ini")
        command.upgrade(alembic_config, "head")
        engine = create_engine(database_url)
        inspector = inspect(engine)

        assert set(inspector.get_table_names()) >= init_db.REQUIRED_TABLES | {"alembic_version"}
        foreign_keys = [
            foreign_key
            for table in init_db.REQUIRED_TABLES
            for foreign_key in inspector.get_foreign_keys(table)
        ]
        assert foreign_keys
        assert all(
            foreign_key.get("options", {}).get("ondelete") == "RESTRICT"
            for foreign_key in foreign_keys
        )
        timestamp = {
            column["name"]: column
            for column in inspector.get_columns("audit_events")
        }["created_at"]
        assert timestamp["type"].timezone is True
        assert timestamp["default"] is not None

        command.downgrade(alembic_config, "base")
        assert not init_db.REQUIRED_TABLES.intersection(inspect(engine).get_table_names())
    finally:
        get_settings.cache_clear()


def test_unmigrated_database_is_not_at_alembic_head(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'unmigrated.sqlite'}")
    monkeypatch.chdir(tmp_path)

    with engine.connect() as connection:
        current_heads, expected_heads = database_schema_revision_state(connection)

    assert current_heads == ()
    assert expected_heads == ("20260716_0008",)


def test_production_init_refuses_to_create_missing_schema(monkeypatch):
    engine = create_engine("sqlite://")
    monkeypatch.setattr(init_db, "engine", engine)
    monkeypatch.setattr(init_db, "get_settings", lambda: SimpleNamespace(app_env="production"))

    with pytest.raises(RuntimeError, match="schema is incomplete"):
        init_db.ensure_schema_ready_for_seed()

    assert inspect(engine).get_table_names() == []
