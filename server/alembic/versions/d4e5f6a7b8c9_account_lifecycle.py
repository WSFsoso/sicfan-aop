"""add account lifecycle and data deletion state

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-11-27
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d4e5f6a7b8c9"
down_revision: Union[str, None] = "c3d4e5f6a7b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("account_state", sa.String(length=24), nullable=False, server_default="active"),
    )
    op.create_table(
        "system_lifecycle",
        sa.Column("id", sa.String(length=16), nullable=False),
        sa.Column("state", sa.String(length=24), nullable=False),
        sa.Column("retention_mode", sa.String(length=16), nullable=True),
        sa.Column("deletion_job_id", sa.String(length=36), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "admin_deletion_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("admin_username", sa.String(length=64), nullable=False),
        sa.Column("admin_display_name", sa.String(length=100), nullable=False),
        sa.Column("retention_mode", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "data_deletion_notices",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=True),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("purge_eligible_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["job_id"], ["admin_deletion_jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_data_deletion_notices_user_id", "data_deletion_notices", ["user_id"])
    op.create_index("ix_notice_user_status", "data_deletion_notices", ["user_id", "status"])
    op.create_table(
        "takeover_requests",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("admin_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["admin_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_takeover_requests_admin_id", "takeover_requests", ["admin_id"])
    op.create_index("ix_takeover_requests_user_id", "takeover_requests", ["user_id"])
    op.create_index("ix_takeover_user_status", "takeover_requests", ["user_id", "status"])
    op.create_index("ix_takeover_admin_status", "takeover_requests", ["admin_id", "status"])
    op.create_table(
        "lifecycle_audit",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("actor_type", sa.String(length=24), nullable=False),
        sa.Column("actor_hash", sa.String(length=64), nullable=True),
        sa.Column("target_hash", sa.String(length=64), nullable=True),
        sa.Column("metadata", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("lifecycle_audit")
    op.drop_index("ix_takeover_admin_status", table_name="takeover_requests")
    op.drop_index("ix_takeover_user_status", table_name="takeover_requests")
    op.drop_index("ix_takeover_requests_user_id", table_name="takeover_requests")
    op.drop_index("ix_takeover_requests_admin_id", table_name="takeover_requests")
    op.drop_table("takeover_requests")
    op.drop_index("ix_notice_user_status", table_name="data_deletion_notices")
    op.drop_index("ix_data_deletion_notices_user_id", table_name="data_deletion_notices")
    op.drop_table("data_deletion_notices")
    op.drop_table("admin_deletion_jobs")
    op.drop_table("system_lifecycle")
    op.drop_column("users", "account_state")
