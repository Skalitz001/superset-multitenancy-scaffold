"""add transactional provisioning outbox

Revision ID: 20260714_0005
Revises: 20260616_0004
Create Date: 2026-07-14
"""
from alembic import op
import sqlalchemy as sa


revision = "20260714_0005"
down_revision = "20260616_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "provisioning_outbox_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("event_type", sa.String(length=120), nullable=False),
        sa.Column("aggregate_type", sa.String(length=120), nullable=False),
        sa.Column("aggregate_id", sa.String(length=120), nullable=False),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("actor_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.UniqueConstraint("event_type", "aggregate_type", "aggregate_id", name="uq_provisioning_outbox_event_aggregate"),
    )
    op.create_index(
        "ix_provisioning_outbox_status_available",
        "provisioning_outbox_events",
        ["status", "available_at"],
    )
    op.create_index(
        "ix_provisioning_outbox_tenant_created",
        "provisioning_outbox_events",
        ["tenant_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_provisioning_outbox_tenant_created", table_name="provisioning_outbox_events")
    op.drop_index("ix_provisioning_outbox_status_available", table_name="provisioning_outbox_events")
    op.drop_table("provisioning_outbox_events")
