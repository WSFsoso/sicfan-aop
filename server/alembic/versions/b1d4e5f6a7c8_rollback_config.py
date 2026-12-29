"""store applied model config on workspace instances for rollout rollback

Revision ID: b1d4e5f6a7c8
Revises: f8b1c2d3e4a5
Create Date: 2026-12-21
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b1d4e5f6a7c8"
down_revision: Union[str, None] = "f8b1c2d3e4a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "workspace_instances",
        sa.Column("applied_api_key_encrypted", sa.Text(), nullable=True),
    )
    op.add_column(
        "workspace_instances",
        sa.Column("applied_base_url", sa.String(length=500), nullable=True),
    )


def downgrade() -> None:
    with op.batch_alter_table("workspace_instances") as batch_op:
        batch_op.drop_column("applied_base_url")
        batch_op.drop_column("applied_api_key_encrypted")
