from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from hub.config import Settings
from hub.observability import log_event
from hub.models import (
    LifecycleAudit,
    User,
    WorkspaceInstance,
    WorkspaceTicket,
    utcnow,
)
from hub.security import create_opaque_token, hash_token


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def record_workspace_audit(
    db: Session,
    action: str,
    *,
    actor_type: str = "system",
    actor_id: str | None = None,
    target_id: str | None = None,
    metadata: dict | None = None,
) -> None:
    """Queue a sanitized audit row. Callers must never pass tickets, tokens or cookies."""
    actor_digest = hash_token(actor_id) if actor_id else None
    target_digest = hash_token(target_id) if target_id else None
    db.add(
        LifecycleAudit(
            action=action,
            actor_type=actor_type,
            actor_hash=actor_digest,
            target_hash=target_digest,
            metadata_json=dict(metadata or {}),
        )
    )
    log_event(
        "audit",
        action=action,
        actor_type=actor_type,
        actor_hash=actor_digest[:12] if actor_digest else None,
        target_hash=target_digest[:12] if target_digest else None,
        metadata=dict(metadata or {}),
    )


def _ticket_ttl(settings: Settings) -> int:
    return max(30, min(60, int(settings.launch_ticket_seconds)))


def issue_ticket(
    settings: Settings, db: Session, user: User, instance: WorkspaceInstance
) -> tuple[str, datetime]:
    now = utcnow()
    expires_at = now + timedelta(seconds=_ticket_ttl(settings))
    db.execute(
        update(WorkspaceTicket)
        .where(
            WorkspaceTicket.user_id == user.id,
            WorkspaceTicket.consumed_at.is_(None),
            WorkspaceTicket.revoked_at.is_(None),
        )
        .values(revoked_at=now)
        .execution_options(synchronize_session=False)
    )
    ticket = create_opaque_token("dsh_launch")
    host = (instance.host or "").strip().lower()
    db.add(
        WorkspaceTicket(
            user_id=user.id,
            workspace_id=instance.id,
            ticket_hash=hash_token(ticket),
            host=host,
            expires_at=expires_at,
        )
    )
    record_workspace_audit(
        db,
        "workspace.ticket.issued",
        actor_type="user",
        actor_id=user.id,
        target_id=instance.id,
        metadata={"host": host},
    )
    db.commit()
    return ticket, expires_at


def revoke_tickets(db: Session, workspace_id: str, now: datetime | None = None) -> int:
    current = now or utcnow()
    result = db.execute(
        update(WorkspaceTicket)
        .where(
            WorkspaceTicket.workspace_id == workspace_id,
            WorkspaceTicket.consumed_at.is_(None),
            WorkspaceTicket.revoked_at.is_(None),
        )
        .values(revoked_at=current)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount or 0


def purge_old_tickets(db: Session, before: datetime) -> int:
    from sqlalchemy import delete

    result = db.execute(
        delete(WorkspaceTicket).where(WorkspaceTicket.created_at < before)
    )
    return result.rowcount or 0


@dataclass
class TicketConsumption:
    ok: bool
    reason: str | None = None
    user_id: str | None = None
    workspace_id: str | None = None
    instance: WorkspaceInstance | None = None
    user: User | None = None


def _reject(db: Session, reason: str, host: str) -> TicketConsumption:
    db.rollback()
    record_workspace_audit(
        db,
        "workspace.launch.rejected",
        actor_type="gateway",
        metadata={"reason": reason, "host": (host or "")[:255]},
    )
    db.commit()
    return TicketConsumption(ok=False, reason=reason)


def consume_ticket(
    settings: Settings, db: Session, ticket: str, host: str
) -> TicketConsumption:
    """Validate and atomically consume a one-time workspace launch ticket."""
    request_host = (host or "").strip().lower()
    if not ticket or len(ticket) > 512:
        return _reject(db, "invalid", request_host)
    row = db.scalar(
        select(WorkspaceTicket).where(WorkspaceTicket.ticket_hash == hash_token(ticket))
    )
    if row is None:
        return _reject(db, "invalid", request_host)
    now = utcnow()
    if row.consumed_at is not None:
        return _reject(db, "consumed", request_host)
    if row.revoked_at is not None:
        return _reject(db, "revoked", request_host)
    if _as_utc(row.expires_at) <= now:
        return _reject(db, "expired", request_host)

    instance = db.get(WorkspaceInstance, row.workspace_id)
    user = db.get(User, row.user_id)
    if instance is None or user is None:
        return _reject(db, "workspace_missing", request_host)
    if instance.user_id != row.user_id:
        return _reject(db, "workspace_mismatch", request_host)
    if row.host.lower() != request_host or (instance.host or "").lower() != request_host:
        return _reject(db, "host_mismatch", request_host)

    # Conditional UPDATE: under concurrency only one caller can flip consumed_at.
    result = db.execute(
        update(WorkspaceTicket)
        .where(
            WorkspaceTicket.id == row.id,
            WorkspaceTicket.consumed_at.is_(None),
            WorkspaceTicket.revoked_at.is_(None),
            WorkspaceTicket.expires_at > now,
        )
        .values(consumed_at=now)
        .execution_options(synchronize_session=False)
    )
    if (result.rowcount or 0) != 1:
        db.rollback()
        return _reject(db, "replayed", request_host)

    record_workspace_audit(
        db,
        "workspace.launch.consumed",
        actor_type="user",
        actor_id=user.id,
        target_id=instance.id,
        metadata={"host": request_host},
    )
    db.commit()
    return TicketConsumption(
        ok=True,
        user_id=user.id,
        workspace_id=instance.id,
        instance=instance,
        user=user,
    )
