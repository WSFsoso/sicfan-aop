"""plugin installation source url and auto-update state

Revision ID: f4b5c6d7e8f9
Revises: e2f3a4b5c6d7
Create Date: 2026-12-29 15:45:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f4b5c6d7e8f9"
down_revision: Union[str, None] = "e2f3a4b5c6d7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("plugin_installations") as batch_op:
        batch_op.add_column(
            sa.Column("source_url", sa.String(length=2048), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column("auto_update", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch_op.add_column(
            sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch_op.add_column(
            sa.Column("last_check_status", sa.String(length=24), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column("last_check_error", sa.String(length=240), nullable=False, server_default="")
        )
        batch_op.add_column(sa.Column("available_version", sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column("available_tree_sha256", sa.String(length=64), nullable=True)
        )
        batch_op.add_column(
            sa.Column("available_permissions", sa.JSON(), nullable=False, server_default="[]")
        )


def downgrade() -> None:
    with op.batch_alter_table("plugin_installations") as batch_op:
        batch_op.drop_column("available_permissions")
        batch_op.drop_column("available_tree_sha256")
        batch_op.drop_column("available_version")
        batch_op.drop_column("last_check_error")
        batch_op.drop_column("last_check_status")
        batch_op.drop_column("last_checked_at")
        batch_op.drop_column("auto_update")
        batch_op.drop_column("source_url")
