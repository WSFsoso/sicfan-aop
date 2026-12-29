"""DSH runtime versions on workspace instances

Revision ID: c1d2e3f4a5b6
Revises: b0c1d2e3f4a5
Create Date: 2026-12-27 12:40:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c1d2e3f4a5b6"
down_revision: Union[str, None] = "b0c1d2e3f4a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("workspace_instances") as batch_op:
        batch_op.add_column(sa.Column("dsh_version", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("node_version", sa.String(length=32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("workspace_instances") as batch_op:
        batch_op.drop_column("node_version")
        batch_op.drop_column("dsh_version")
