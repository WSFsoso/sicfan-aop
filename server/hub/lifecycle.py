from __future__ import annotations

import hashlib
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from hub.config import Settings
from hub.notifications import deliver_email
from hub.observability import log_event
from hub.models import (
    AdminDeletionJob,
    Conversation,
    DataDeletionNotice,
    Device,
    LifecycleAudit,
    ModelDefault,
    RefreshToken,
    RegistrationInvite,
    SystemLifecycle,
    TakeoverRequest,
    User,
)
from hub.security import verify_password

STATE_ACTIVE = "ACTIVE"
STATE_DORMANT = "DORMANT"
STATE_PURGE_GRACE = "PURGE_GRACE"
STATE_CLAIM_PENDING = "CLAIM_PENDING"
STATE_UNINITIALIZED = "UNINITIALIZED"

FROZEN_STATES = {"frozen", "frozen_rejected"}
GRACE_HOURS = 72


class LifecycleError(RuntimeError):
    pass


def actor_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _notify_email(
    db: Session,
    recipient: str | None,
    subject: str,
    body: str,
    *,
    user_id: str | None = None,
) -> str:
    """Best-effort lifecycle email + notification record; never raises."""
    return deliver_email(
        db,
        recipient=recipient or "",
        subject=subject,
        body=body,
        kind="lifecycle",
        user_id=user_id,
    )


def audit(
    db: Session,
    action: str,
    *,
    actor_type: str,
    actor: str | None = None,
    target: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    actor_digest = actor_hash(actor) if actor else None
    target_digest = actor_hash(target) if target else None
    db.add(
        LifecycleAudit(
            action=action,
            actor_type=actor_type,
            actor_hash=actor_digest,
            target_hash=target_digest,
            metadata_json=metadata or {},
        )
    )
    log_event(
        "audit",
        action=action,
        actor_type=actor_type,
        actor_hash=actor_digest[:12] if actor_digest else None,
        target_hash=target_digest[:12] if target_digest else None,
        metadata=metadata or {},
    )


def state_row(db: Session) -> SystemLifecycle | None:
    return db.get(SystemLifecycle, "default")


def current_state(db: Session) -> str:
    row = state_row(db)
    if row is not None:
        return row.state
    admin = db.scalar(select(User.id).where(User.role == "admin"))
    return STATE_ACTIVE if admin is not None else STATE_UNINITIALIZED


def set_state(
    db: Session,
    state: str,
    *,
    retention_mode: str | None = None,
    deletion_job_id: str | None = None,
) -> SystemLifecycle:
    row = state_row(db)
    if row is None:
        row = SystemLifecycle(id="default", state=state)
        db.add(row)
    row.state = state
    row.retention_mode = retention_mode
    row.deletion_job_id = deletion_job_id
    row.updated_at = datetime.now(timezone.utc)
    return row


def admin_summary(db: Session) -> dict[str, int]:
    members = db.scalar(select(func.count()).select_from(User).where(User.role == "member")) or 0
    frozen = (
        db.scalar(
            select(func.count())
            .select_from(User)
            .where(User.role == "member", User.account_state.in_(FROZEN_STATES))
        )
        or 0
    )
    return {"members": int(members), "frozen_members": int(frozen)}


def request_admin_deletion(
    db: Session,
    settings: Settings,
    admin: User,
    *,
    password: str,
    confirmation: str,
    retention_mode: str,
) -> dict[str, Any]:
    if admin.role != "admin":
        raise LifecycleError("Administrator role required")
    if retention_mode not in {"retain", "purge"}:
        raise LifecycleError("Invalid retention mode")
    if confirmation.strip() != "DELETE ADMIN":
        raise LifecycleError("Confirmation phrase does not match")
    if not verify_password(password, admin.password_hash):
        raise LifecycleError("Password is invalid")

    now = datetime.now(timezone.utc)
    job = AdminDeletionJob(
        admin_username=admin.username,
        admin_display_name=admin.display_name,
        retention_mode=retention_mode,
        status="completed",
        completed_at=now,
    )
    db.add(job)
    db.flush()

    members = list(db.scalars(select(User).where(User.role == "member")))
    notified = 0
    for member in members:
        member.account_state = "frozen"
        if retention_mode == "purge":
            db.add(
                DataDeletionNotice(
                    user_id=member.id,
                    job_id=job.id,
                    reason="管理员注销且选择不保留用户数据",
                    status="pending",
                )
            )
        if (
            _notify_email(
                db,
                member.email,
                "SicFAN 账号状态变更：管理员已注销",
                "SicFAN 管理员已注销，你的账号已冻结。请登录 SicFAN 查看通知并导出本人数据；"
                + (
                    "管理员未保留用户数据，查看通知 72 小时后将清理。"
                    if retention_mode == "purge"
                    else "新管理员接管申请将由你决定接受或拒绝。"
                ),
                user_id=member.id,
            )
            == "sent"
        ):
            notified += 1

    db.query(ModelDefault).delete()
    db.query(RegistrationInvite).filter(RegistrationInvite.created_by == admin.id).delete()
    db.query(Device).filter(Device.owner_id == admin.id).delete()
    _remove_user_root(settings.dsh_home_root, admin.username)
    _remove_user_root(settings.workspace_root, admin.username)
    db.delete(admin)
    db.flush()

    set_state(
        db,
        STATE_PURGE_GRACE if retention_mode == "purge" else STATE_DORMANT,
        retention_mode=retention_mode,
        deletion_job_id=job.id,
    )
    audit(
        db,
        "admin.deleted",
        actor_type="admin",
        actor=admin.id,
        target=admin.id,
        metadata={
            "retention_mode": retention_mode,
            "affected_members": len(members),
            "notified": notified,
            "job_id": job.id,
        },
    )
    db.commit()
    return {
        "job_id": job.id,
        "state": STATE_PURGE_GRACE if retention_mode == "purge" else STATE_DORMANT,
        "retention_mode": retention_mode,
        "affected_members": len(members),
    }


def latest_notice(db: Session, user_id: str) -> DataDeletionNotice | None:
    return db.scalar(
        select(DataDeletionNotice)
        .where(DataDeletionNotice.user_id == user_id)
        .order_by(DataDeletionNotice.created_at.desc())
    )


def deliver_pending_notice(db: Session, user: User) -> DataDeletionNotice | None:
    notices = list(
        db.scalars(
            select(DataDeletionNotice).where(
                DataDeletionNotice.user_id == user.id,
                DataDeletionNotice.status == "pending",
            )
        )
    )
    if not notices:
        return latest_notice(db, user.id)
    now = datetime.now(timezone.utc)
    for notice in notices:
        notice.status = "delivered"
        notice.delivered_at = now
        notice.purge_eligible_at = now + timedelta(hours=GRACE_HOURS)
        audit(
            db,
            "notice.delivered",
            actor_type="user",
            actor=user.id,
            target=notice.id,
            metadata={"purge_eligible_at": notice.purge_eligible_at.isoformat()},
        )
    db.commit()
    return notices[-1]


def acknowledge_notice(db: Session, user: User, notice_id: str) -> DataDeletionNotice:
    notice = db.get(DataDeletionNotice, notice_id)
    if notice is None or notice.user_id != user.id:
        raise LifecycleError("Notice not found")
    now = datetime.now(timezone.utc)
    if notice.delivered_at is None:
        notice.delivered_at = now
        notice.purge_eligible_at = now + timedelta(hours=GRACE_HOURS)
    notice.acknowledged_at = now
    audit(db, "notice.acknowledged", actor_type="user", actor=user.id, target=notice.id)
    db.commit()
    db.refresh(notice)
    return notice


def cancel_notices(db: Session, user_id: str, status_value: str = "cancelled") -> None:
    for notice in db.scalars(
        select(DataDeletionNotice).where(
            DataDeletionNotice.user_id == user_id,
            DataDeletionNotice.status.in_(["pending", "delivered", "acknowledged"]),
        )
    ):
        notice.status = status_value


def lifecycle_for_user(db: Session, user: User) -> dict[str, Any]:
    notice = latest_notice(db, user.id)
    pending_takeover = db.scalar(
        select(TakeoverRequest)
        .where(TakeoverRequest.user_id == user.id, TakeoverRequest.status == "pending")
        .order_by(TakeoverRequest.created_at.desc())
    )
    return {
        "state": current_state(db),
        "account_state": user.account_state,
        "notice": {
            "id": notice.id,
            "status": notice.status,
            "reason": notice.reason,
            "created_at": notice.created_at,
            "delivered_at": notice.delivered_at,
            "acknowledged_at": notice.acknowledged_at,
            "purge_eligible_at": notice.purge_eligible_at,
        }
        if notice
        else None,
        "takeover": {
            "id": pending_takeover.id,
            "status": pending_takeover.status,
            "created_at": pending_takeover.created_at,
        }
        if pending_takeover
        else None,
    }


def admin_frozen_users(db: Session) -> list[User]:
    return list(
        db.scalars(
            select(User)
            .where(User.role == "member", User.account_state == "frozen")
            .order_by(User.username)
        )
    )


def create_takeover_requests(db: Session, admin: User, user_ids: list[str]) -> list[str]:
    if admin.role != "admin":
        raise LifecycleError("Administrator role required")
    created: list[str] = []
    for user_id in dict.fromkeys(user_ids):
        user = db.get(User, user_id)
        if user is None or user.role != "member" or user.account_state != "frozen":
            continue
        existing = db.scalar(
            select(TakeoverRequest).where(
                TakeoverRequest.user_id == user.id,
                TakeoverRequest.status == "pending",
            )
        )
        if existing is not None:
            created.append(existing.id)
            continue
        request = TakeoverRequest(admin_id=admin.id, user_id=user.id)
        db.add(request)
        db.flush()
        audit(
            db,
            "takeover.requested",
            actor_type="admin",
            actor=admin.id,
            target=user.id,
            metadata={"request_id": request.id},
        )
        _notify_email(
            db,
            user.email,
            "SicFAN 新管理员接管申请",
            "新管理员申请接管你的冻结账号；请登录 SicFAN 选择接受或拒绝。",
            user_id=user.id,
        )
        created.append(request.id)
    db.commit()
    return created


def _respond_takeover(
    db: Session, user: User, request_id: str, accept: bool
) -> TakeoverRequest:
    request = db.get(TakeoverRequest, request_id)
    if request is None or request.user_id != user.id:
        raise LifecycleError("Takeover request not found")
    if request.status != "pending":
        raise LifecycleError("Takeover request is already resolved")
    now = datetime.now(timezone.utc)
    request.responded_at = now
    if accept:
        request.status = "accepted"
        user.account_state = "active"
        cancel_notices(db, user.id)
        db.flush()
        remaining = db.scalar(
            select(func.count())
            .select_from(User)
            .where(User.role == "member", User.account_state.in_(FROZEN_STATES))
        ) or 0
        admin = db.scalar(select(User.id).where(User.role == "admin"))
        if remaining == 0 and admin is not None:
            set_state(db, STATE_ACTIVE)
    else:
        request.status = "rejected"
        user.account_state = "frozen_rejected"
        cancel_notices(db, user.id)
    audit(
        db,
        "takeover.accepted" if accept else "takeover.rejected",
        actor_type="user",
        actor=user.id,
        target=request.admin_id,
        metadata={"request_id": request.id},
    )
    db.commit()
    db.refresh(request)
    _notify_email(
        db,
        user.email,
        "SicFAN 接管申请已处理",
        "你已接受接管申请，账号已恢复为 active。"
        if accept
        else "你已拒绝接管申请；账号保持冻结，仍可导出本人数据或主动注销。",
        user_id=user.id,
    )
    db.commit()
    return request


def request_self_deletion(
    db: Session, user: User, *, password: str, confirmation: str
) -> DataDeletionNotice:
    """Member-initiated account deletion: freeze immediately, purge after grace."""
    if user.role != "member":
        raise LifecycleError("Only members can self-delete through this flow")
    if confirmation.strip() != "DELETE MY ACCOUNT":
        raise LifecycleError("Confirmation phrase does not match")
    if not verify_password(password, user.password_hash):
        raise LifecycleError("Password is invalid")
    now = datetime.now(timezone.utc)
    shared_conversations = int(
        db.scalar(
            select(func.count())
            .select_from(Conversation)
            .where(Conversation.owner_id == user.id, Conversation.shared.is_(True))
        )
        or 0
    )
    notice = DataDeletionNotice(
        user_id=user.id,
        job_id=None,
        reason="用户主动注销",
        status="delivered",
        delivered_at=now,
        purge_eligible_at=now + timedelta(hours=GRACE_HOURS),
    )
    db.add(notice)
    user.account_state = "frozen"
    user.token_version += 1
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    audit(
        db,
        "user.self_delete_requested",
        actor_type="user",
        actor=user.id,
        target=user.id,
        metadata={
            "purge_eligible_at": notice.purge_eligible_at.isoformat(),
            "shared_conversations": shared_conversations,
        },
    )
    db.commit()
    db.refresh(notice)
    _notify_email(
        db,
        user.email,
        "SicFAN 账号注销已提交",
        "你的账号已冻结，72 小时宽限期后系统将清理你的数据。",
        user_id=user.id,
    )
    db.commit()
    return notice


def respond_takeover(db: Session, user: User, request_id: str, accept: bool) -> TakeoverRequest:
    return _respond_takeover(db, user, request_id, accept)


def _remove_user_root(settings_value: str, username: str) -> bool:
    if not settings_value.strip():
        return False
    root = Path(settings_value).expanduser().resolve()
    target = (root / username).resolve()
    if target.parent != root or not target.is_dir():
        return False
    shutil.rmtree(target)
    return True


def purge_due(db: Session, settings: Settings) -> list[str]:
    now = datetime.now(timezone.utc)
    notices = list(
        db.scalars(
            select(DataDeletionNotice).where(
                DataDeletionNotice.status.in_(["delivered", "acknowledged"]),
                DataDeletionNotice.purge_eligible_at.is_not(None),
                DataDeletionNotice.purge_eligible_at <= now,
            )
        )
    )
    purged: list[str] = []
    for notice in notices:
        user = db.get(User, notice.user_id)
        if user is None or user.role != "member" or user.account_state not in FROZEN_STATES:
            continue
        pending_takeover = db.scalar(
            select(TakeoverRequest).where(
                TakeoverRequest.user_id == user.id,
                TakeoverRequest.status == "pending",
            )
        )
        if pending_takeover is not None:
            continue
        username = user.username
        target_hash = actor_hash(user.id)
        try:
            _remove_user_root(settings.dsh_home_root, username)
            _remove_user_root(settings.workspace_root, username)
        except OSError as exc:
            log_event(
                "lifecycle.purge_failed",
                target_hash=target_hash[:12],
                error=type(exc).__name__,
            )
            already_audited = db.scalar(
                select(LifecycleAudit.id)
                .where(
                    LifecycleAudit.action == "user.purge_failed",
                    LifecycleAudit.target_hash == target_hash,
                )
                .limit(1)
            )
            if already_audited is None:
                audit(
                    db,
                    "user.purge_failed",
                    actor_type="system",
                    target=user.id,
                    metadata={"error": type(exc).__name__},
                )
                db.commit()
            continue
        shared_conversations = int(
            db.scalar(
                select(func.count())
                .select_from(Conversation)
                .where(Conversation.owner_id == user.id, Conversation.shared.is_(True))
            )
            or 0
        )
        audit(
            db,
            "user.purged",
            actor_type="system",
            target=user.id,
            metadata={
                "retention_mode": "purge",
                "shared_conversations_deleted": shared_conversations,
            },
        )
        db.delete(user)
        db.flush()
        purged.append(target_hash)
    if purged:
        db.commit()
    return purged


def purge_failed_count(db: Session) -> int:
    """Distinct users whose purge failed and has not completed since."""
    failed = set(
        db.scalars(
            select(LifecycleAudit.target_hash).where(
                LifecycleAudit.action == "user.purge_failed",
                LifecycleAudit.target_hash.is_not(None),
            )
        )
    )
    purged = set(
        db.scalars(
            select(LifecycleAudit.target_hash).where(
                LifecycleAudit.action == "user.purged",
                LifecycleAudit.target_hash.is_not(None),
            )
        )
    )
    return len(failed - purged)
