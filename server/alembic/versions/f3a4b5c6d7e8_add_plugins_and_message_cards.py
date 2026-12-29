"""add third-party plugin governance and cross-end message cards

Revision ID: f3a4b5c6d7e8
Revises: e4f5a6b7c8d9
Create Date: 2026-12-24 12:30:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f3a4b5c6d7e8"
down_revision: Union[str, None] = "e4f5a6b7c8d9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "plugin_trust_keys",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("key_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("public_key", sa.String(length=128), nullable=False),
        sa.Column("revoked", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_by", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_plugin_trust_keys_key_id", "plugin_trust_keys", ["key_id"], unique=True)

    op.create_table(
        "plugin_allowlist",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False),
        sa.Column("tree_sha256", sa.String(length=64), nullable=False),
        sa.Column("allowed_permissions", sa.JSON(), nullable=False),
        sa.Column("note", sa.String(length=500), server_default="", nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_by", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", "version", "tree_sha256", name="uq_plugin_allowlist_entry"),
    )
    op.create_index("ix_plugin_allowlist_name", "plugin_allowlist", ["name"])

    op.create_table(
        "plugin_installations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False),
        sa.Column("previous_version", sa.String(length=64), nullable=True),
        sa.Column("tree_sha256", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), server_default="installed", nullable=False),
        sa.Column("permissions", sa.JSON(), nullable=False),
        sa.Column("files_manifest", sa.JSON(), nullable=False),
        sa.Column("key_id", sa.String(length=64), nullable=False),
        sa.Column("store_path", sa.String(length=1024), nullable=False),
        sa.Column("installed_by", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_plugin_installations_name", "plugin_installations", ["name"], unique=True)

    op.create_table(
        "message_cards",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_id", sa.String(length=36), nullable=False),
        sa.Column("source_key", sa.String(length=200), nullable=False),
        sa.Column("kind", sa.String(length=32), server_default="notice", nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("summary", sa.Text(), server_default="", nullable=False),
        sa.Column("severity", sa.String(length=16), server_default="info", nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="unread", nullable=False),
        sa.Column("acked_by_device_id", sa.String(length=36), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["acked_by_device_id"], ["devices.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("owner_id", "source_key", name="uq_message_cards_owner_source"),
    )
    op.create_index("ix_message_cards_owner_id", "message_cards", ["owner_id"])
    op.create_index(
        "ix_message_cards_owner_status", "message_cards", ["owner_id", "status"]
    )


def downgrade() -> None:
    op.drop_index("ix_message_cards_owner_status", table_name="message_cards")
    op.drop_index("ix_message_cards_owner_id", table_name="message_cards")
    op.drop_table("message_cards")
    op.drop_index("ix_plugin_installations_name", table_name="plugin_installations")
    op.drop_table("plugin_installations")
    op.drop_index("ix_plugin_allowlist_name", table_name="plugin_allowlist")
    op.drop_table("plugin_allowlist")
    op.drop_index("ix_plugin_trust_keys_key_id", table_name="plugin_trust_keys")
    op.drop_table("plugin_trust_keys")
