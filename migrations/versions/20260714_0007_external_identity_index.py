"""enforce unique external identity mapping"""

from alembic import op


revision = "20260714_0007"
down_revision = "20260714_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("uq_users_external_identity_id", "users", ["external_identity_id"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_users_external_identity_id", table_name="users")
