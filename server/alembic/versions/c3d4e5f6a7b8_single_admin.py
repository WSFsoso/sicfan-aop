"""enforce a single administrator

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-11-27
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c3d4e5f6a7b8"
down_revision: Union[str, None] = "b2c3d4e5f6a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    count = bind.execute(sa.text("SELECT COUNT(*) FROM users WHERE role = 'admin'")).scalar_one()
    if count > 1:
        raise RuntimeError(
            "Multiple administrators exist. Resolve them manually before applying this migration; "
            "AOP permits exactly one administrator."
        )
    op.create_index(
        "uq_users_single_admin",
        "users",
        ["role"],
        unique=True,
        sqlite_where=sa.text("role = 'admin'"),
    )


def downgrade() -> None:
    op.drop_index("uq_users_single_admin", table_name="users")
