"""add roles and role-scoped tasks

Revision ID: a7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-11-28
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a7b8c9d0e1f2"
down_revision: Union[str, None] = "f6a7b8c9d0e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "roles",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=False),
        sa.Column("card", sa.JSON(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("owner_id", "name", name="uq_role_owner_name"),
    )
    op.create_index("ix_roles_owner_id", "roles", ["owner_id"])
    op.create_index(
        "uq_role_one_active_per_owner",
        "roles",
        ["owner_id"],
        unique=True,
        sqlite_where=sa.text("active = 1"),
    )
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.add_column(sa.Column("role_id", sa.String(length=36), nullable=True))
        batch_op.create_foreign_key(
            "fk_tasks_role_id", "roles", ["role_id"], ["id"], ondelete="SET NULL"
        )
        batch_op.create_index("ix_tasks_role_id", ["role_id"])


def downgrade() -> None:
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.drop_index("ix_tasks_role_id")
        batch_op.drop_constraint("fk_tasks_role_id", type_="foreignkey")
        batch_op.drop_column("role_id")
    op.drop_index("uq_role_one_active_per_owner", table_name="roles")
    op.drop_index("ix_roles_owner_id", table_name="roles")
    op.drop_table("roles")
