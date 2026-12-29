"""project terminal command history

Revision ID: a9b8c7d6e5f4
Revises: f3a4b5c6d7e8
Create Date: 2026-12-25 11:20:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a9b8c7d6e5f4"
down_revision: Union[str, None] = "f3a4b5c6d7e8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "project_terminal_history",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("command", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_project_terminal_history_project_id",
        "project_terminal_history",
        ["project_id"],
    )
    op.create_index(
        "ix_project_terminal_history_user_id",
        "project_terminal_history",
        ["user_id"],
    )
    op.create_index(
        "ix_project_terminal_history_scope",
        "project_terminal_history",
        ["project_id", "user_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_project_terminal_history_scope", table_name="project_terminal_history")
    op.drop_index("ix_project_terminal_history_user_id", table_name="project_terminal_history")
    op.drop_index("ix_project_terminal_history_project_id", table_name="project_terminal_history")
    op.drop_table("project_terminal_history")
