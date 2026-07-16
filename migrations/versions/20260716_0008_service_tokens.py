from alembic import op
import sqlalchemy as sa


revision = "20260716_0008"
down_revision = "20260714_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "service_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("instance_id", sa.Integer(), sa.ForeignKey("superset_instances.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("tenant_id", sa.Integer(), sa.ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("jti", sa.String(length=255), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.UniqueConstraint("jti", name="uq_service_tokens_jti"),
    )
    op.create_index("ix_service_tokens_instance_id", "service_tokens", ["instance_id"])
    op.create_index("ix_service_tokens_tenant_id", "service_tokens", ["tenant_id"])
    op.create_index("ix_service_tokens_expires_at", "service_tokens", ["expires_at"])
    op.create_index("ix_service_tokens_instance_active", "service_tokens", ["instance_id", "revoked_at", "expires_at"])


def downgrade() -> None:
    op.drop_index("ix_service_tokens_instance_active", table_name="service_tokens")
    op.drop_index("ix_service_tokens_expires_at", table_name="service_tokens")
    op.drop_index("ix_service_tokens_tenant_id", table_name="service_tokens")
    op.drop_index("ix_service_tokens_instance_id", table_name="service_tokens")
    op.drop_table("service_tokens")
