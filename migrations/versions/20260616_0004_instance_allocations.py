"""persist provisioning resource allocations

Revision ID: 20260616_0004
Revises: 20260616_0003
Create Date: 2026-07-14
"""
from alembic import op
import sqlalchemy as sa


revision = "20260616_0004"
down_revision = "20260616_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("superset_instances") as batch_op:
        batch_op.add_column(sa.Column("allocated_port", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("allocated_redis_db", sa.Integer(), nullable=True))
        batch_op.create_unique_constraint(
            "uq_superset_instances_allocated_port",
            ["allocated_port"],
        )
        batch_op.create_unique_constraint(
            "uq_superset_instances_allocated_redis_db",
            ["allocated_redis_db"],
        )

def downgrade() -> None:
    with op.batch_alter_table("superset_instances") as batch_op:
        batch_op.drop_constraint("uq_superset_instances_allocated_redis_db", type_="unique")
        batch_op.drop_constraint("uq_superset_instances_allocated_port", type_="unique")
        batch_op.drop_column("allocated_redis_db")
        batch_op.drop_column("allocated_port")
