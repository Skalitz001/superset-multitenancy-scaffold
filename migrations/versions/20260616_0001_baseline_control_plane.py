"""baseline control plane schema

Revision ID: 20260616_0001
Revises:
Create Date: 2026-06-16
"""
from alembic import op
import sqlalchemy as sa

revision = "20260616_0001"
down_revision = None
branch_labels = None
depends_on = None

status_enum = sa.Enum("requested", "provisioning", "active", "suspended", "disabled", "deleted", name="status")


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("alter type status add value if not exists 'requested'")

    op.create_table(
        "secrets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id"), nullable=True),
        sa.Column("target_type", sa.String(length=120), nullable=False),
        sa.Column("target_id", sa.String(length=120), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("ciphertext", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("rotated_at", sa.DateTime(), nullable=True),
        if_not_exists=True,
    )
    op.create_index("ix_secrets_target_type", "secrets", ["target_type"], if_not_exists=True)
    op.create_index("ix_secrets_target_id", "secrets", ["target_id"], if_not_exists=True)
    op.create_index("ix_secrets_name", "secrets", ["name"], if_not_exists=True)

    op.create_table(
        "instance_health_checks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("instance_id", sa.Integer(), sa.ForeignKey("superset_instances.id"), nullable=False),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id"), nullable=True),
        sa.Column("status", sa.String(length=50), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("detail_json", sa.Text(), nullable=False),
        sa.Column("checked_at", sa.DateTime(), nullable=False),
        if_not_exists=True,
    )
    op.create_index("ix_instance_health_checks_instance_id", "instance_health_checks", ["instance_id"], if_not_exists=True)
    op.create_index("ix_instance_health_checks_status", "instance_health_checks", ["status"], if_not_exists=True)


def downgrade() -> None:
    op.drop_index("ix_instance_health_checks_status", table_name="instance_health_checks", if_exists=True)
    op.drop_index("ix_instance_health_checks_instance_id", table_name="instance_health_checks", if_exists=True)
    op.drop_table("instance_health_checks", if_exists=True)
    op.drop_index("ix_secrets_name", table_name="secrets", if_exists=True)
    op.drop_index("ix_secrets_target_id", table_name="secrets", if_exists=True)
    op.drop_index("ix_secrets_target_type", table_name="secrets", if_exists=True)
    op.drop_table("secrets", if_exists=True)
