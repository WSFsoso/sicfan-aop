"""workspace instances, launch tickets, config version and role session restore marker

Revision ID: f8b1c2d3e4a5
Revises: e1f2a3b4c5d6
Create Date: 2026-12-21
"""

from __future__ import annotations

import base64
import uuid
from datetime import datetime, timezone
from typing import Sequence, Union
from urllib.parse import parse_qs, urlsplit

import sqlalchemy as sa
from alembic import op
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from hub.config import get_settings

revision: str = "f8b1c2d3e4a5"
down_revision: Union[str, None] = "e1f2a3b4c5d6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _encrypt_workspace_secret(value: str) -> str:
    settings = get_settings()
    configured = settings.credential_encryption_key
    secret = (
        configured.get_secret_value()
        if configured is not None
        else settings.jwt_secret.get_secret_value()
    )
    derived = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"assistant-orchestration-plane/workspace-secret/v1",
        info=b"fernet",
    ).derive(secret.encode("utf-8"))
    return Fernet(base64.urlsafe_b64encode(derived)).encrypt(value.encode("utf-8")).decode("ascii")


def _split_legacy_url(url: str) -> tuple[str, str | None] | None:
    try:
        parsed = urlsplit(url.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return None
        port = parsed.port
    except ValueError:
        return None
    tokens = parse_qs(parsed.query, keep_blank_values=True).get("token", [])
    token = tokens[0].strip() if len(tokens) == 1 and tokens[0].strip() else None
    host = parsed.hostname.lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    default_port = (parsed.scheme == "http" and port == 80) or (
        parsed.scheme == "https" and port == 443
    )
    netloc = host if port is None or default_port else f"{host}:{port}"
    return f"{parsed.scheme}://{netloc}/", token


def upgrade() -> None:
    with op.batch_alter_table("model_defaults") as batch_op:
        batch_op.add_column(
            sa.Column("version", sa.Integer(), nullable=False, server_default="0")
        )
    with op.batch_alter_table("role_sessions") as batch_op:
        batch_op.add_column(
            sa.Column("restored_at", sa.DateTime(timezone=True), nullable=True)
        )

    op.create_table(
        "workspace_instances",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("public_url", sa.String(length=2048), nullable=True),
        sa.Column("host", sa.String(length=255), nullable=True),
        sa.Column("token_encrypted", sa.Text(), nullable=True),
        sa.Column("token_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("internal_port", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="stopped"),
        sa.Column("desired_state", sa.String(length=24), nullable=False, server_default="stopped"),
        sa.Column("pid", sa.Integer(), nullable=True),
        sa.Column("config_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("running_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("restart_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "role_sessions_restored", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("last_health_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_workspace_instances_user_id", "workspace_instances", ["user_id"], unique=True
    )
    op.create_index("ix_workspace_instances_slug", "workspace_instances", ["slug"], unique=True)
    op.create_index("ix_workspace_instances_host", "workspace_instances", ["host"])

    op.create_table(
        "workspace_tickets",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("workspace_id", sa.String(length=36), nullable=False),
        sa.Column("ticket_hash", sa.String(length=64), nullable=False),
        sa.Column("host", sa.String(length=255), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["workspace_instances.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_workspace_tickets_user_id", "workspace_tickets", ["user_id"])
    op.create_index(
        "ix_workspace_tickets_workspace_id", "workspace_tickets", ["workspace_id"]
    )
    op.create_index(
        "ix_workspace_tickets_ticket_hash", "workspace_tickets", ["ticket_hash"], unique=True
    )
    op.create_index(
        "ix_workspace_tickets_user_expires", "workspace_tickets", ["user_id", "expires_at"]
    )

    # Move any legacy users.dsh_web_url startup tokens into the encrypted secret store.
    bind = op.get_bind()
    rows = bind.execute(
        sa.text("SELECT id, username, dsh_web_url FROM users WHERE dsh_web_url IS NOT NULL")
    ).fetchall()
    now = datetime.now(timezone.utc)
    for user_id, username, url in rows:
        split = _split_legacy_url(url or "")
        if split is None:
            continue
        public_url, token = split
        token_encrypted = _encrypt_workspace_secret(token) if token else None
        bind.execute(
            sa.text(
                "INSERT INTO workspace_instances "
                "(id, user_id, slug, public_url, host, token_encrypted, token_version, "
                " status, desired_state, config_version, running_version, restart_count, "
                " role_sessions_restored, created_at, updated_at) "
                "VALUES (:id, :user_id, :slug, :public_url, :host, :token_encrypted, :token_version, "
                " 'stopped', 'stopped', 0, 0, 0, 0, :now, :now)"
            ),
            {
                "id": str(uuid.uuid4()),
                "user_id": user_id,
                "slug": username,
                "public_url": public_url,
                "host": urlsplit(public_url).netloc.lower(),
                "token_encrypted": token_encrypted,
                "token_version": 1 if token else 0,
                "now": now,
            },
        )
        bind.execute(
            sa.text("UPDATE users SET dsh_web_url = :public_url WHERE id = :id"),
            {"public_url": public_url, "id": user_id},
        )


def downgrade() -> None:
    op.drop_index("ix_workspace_tickets_user_expires", table_name="workspace_tickets")
    op.drop_index("ix_workspace_tickets_ticket_hash", table_name="workspace_tickets")
    op.drop_index("ix_workspace_tickets_workspace_id", table_name="workspace_tickets")
    op.drop_index("ix_workspace_tickets_user_id", table_name="workspace_tickets")
    op.drop_table("workspace_tickets")
    op.drop_index("ix_workspace_instances_host", table_name="workspace_instances")
    op.drop_index("ix_workspace_instances_slug", table_name="workspace_instances")
    op.drop_index("ix_workspace_instances_user_id", table_name="workspace_instances")
    op.drop_table("workspace_instances")
    with op.batch_alter_table("role_sessions") as batch_op:
        batch_op.drop_column("restored_at")
    with op.batch_alter_table("model_defaults") as batch_op:
        batch_op.drop_column("version")
