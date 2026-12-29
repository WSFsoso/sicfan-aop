"""workspace gateway port for port-direct workspaces

Revision ID: e2f3a4b5c6d7
Revises: d1e2f3a4b5c6
Create Date: 2026-12-27 13:30:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e2f3a4b5c6d7"
down_revision: Union[str, None] = "d1e2f3a4b5c6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("workspace_instances") as batch_op:
        batch_op.add_column(sa.Column("gateway_port", sa.Integer(), nullable=True))
        batch_op.create_unique_constraint(
            "uq_workspace_instances_gateway_port", ["gateway_port"]
        )


def downgrade() -> None:
    with op.batch_alter_table("workspace_instances") as batch_op:
        batch_op.drop_constraint(
            "uq_workspace_instances_gateway_port", type_="unique"
        )
        batch_op.drop_column("gateway_port")
