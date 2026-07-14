"""persist provisioning job state

Revision ID: 20260616_0003
Revises: 20260616_0002
Create Date: 2026-07-13
"""
from alembic import op
import sqlalchemy as sa


revision = "20260616_0003"
down_revision = "20260616_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "provisioning_jobs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("instance_id", sa.Integer(), sa.ForeignKey("superset_instances.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("actor_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("current_step", sa.String(length=64), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("instance_id", name="uq_provisioning_jobs_instance"),
    )
    op.create_index("ix_provisioning_jobs_status_lease", "provisioning_jobs", ["status", "lease_expires_at"])


def downgrade() -> None:
    op.drop_index("ix_provisioning_jobs_status_lease", table_name="provisioning_jobs")
    op.drop_table("provisioning_jobs")
