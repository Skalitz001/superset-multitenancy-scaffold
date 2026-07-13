"""add provisioning idempotency records

Revision ID: 20260616_0002
Revises: 20260616_0001
Create Date: 2026-07-13
"""
from alembic import op
import sqlalchemy as sa


revision = "20260616_0002"
down_revision = "20260616_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "provisioning_idempotency_keys",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("actor_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("instance_id", sa.Integer(), sa.ForeignKey("superset_instances.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.UniqueConstraint("actor_user_id", "idempotency_key", name="uq_provisioning_idempotency_actor_key"),
    )
    op.create_index("ix_provisioning_idempotency_instance", "provisioning_idempotency_keys", ["instance_id"])


def downgrade() -> None:
    op.drop_index("ix_provisioning_idempotency_instance", table_name="provisioning_idempotency_keys")
    op.drop_table("provisioning_idempotency_keys")
