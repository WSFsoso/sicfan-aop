"""Cross-end structured message cards (notifications, task/export status).

DSH Web remains the only chat and workspace UI. These cards are structured
status notifications synchronized across the AOP console and paired terminal
devices — never a second chat stream. They carry no secrets, prompts or full
task results (only short status text and structured navigation links).

Isolation: every card belongs to ``owner_id``. Both members and admins cannot
read or mutate another user's cards; admin cross-owner attempts receive 404 and
are audited via audit_admin_content_denied. Device credentials only see cards
owned by ``device.owner_id``.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from hub.database import get_db
from hub.dependencies import get_active_user, get_current_device
from hub.models import Device, MessageCard, Task, User, utcnow
from hub.privacy import audit_admin_content_denied
from hub.workspace_tickets import record_workspace_audit

router = APIRouter(prefix="/api/v1", tags=["message-cards"])

TERMINAL_TASK_STATES = {"succeeded", "failed", "canceled"}


def emit_card(
    db: Session,
    *,
    owner_id: str,
    source_key: str,
    kind: str,
    title: str,
    summary: str = "",
    severity: str = "info",
    payload: dict[str, Any] | None = None,
) -> tuple[MessageCard | None, bool]:
    """Insert a card idempotently on (owner_id, source_key) without outer commit."""
    if severity not in {"info", "success", "warning", "error"}:
        severity = "info"
    try:
        with db.begin_nested():
            card = MessageCard(
                owner_id=owner_id,
                source_key=source_key[:200],
                kind=kind[:32],
                title=title[:200],
                summary=summary[:2000],
                severity=severity,
                payload=dict(payload or {}),
            )
            db.add(card)
            db.flush()
        return card, True
    except IntegrityError:
        return None, False


def card_to_dict(card: MessageCard) -> dict[str, Any]:
    return {
        "id": card.id,
        "kind": card.kind,
        "title": card.title,
        "summary": card.summary,
        "severity": card.severity,
        "payload": card.payload or {},
        "status": card.status,
        "read_at": card.read_at.isoformat() if card.read_at else None,
        "acked_at": card.acked_at.isoformat() if card.acked_at else None,
        "created_at": card.created_at.isoformat() if card.created_at else None,
        "updated_at": card.updated_at.isoformat() if card.updated_at else None,
    }


def safe_task_card(db: Session, task_id: str, task_status: str) -> None:
    """Best-effort terminal status card; never breaks task processing."""
    if task_status not in TERMINAL_TASK_STATES:
        return
    try:
        task = db.get(Task, task_id)
        if task is None:
            return
        labels = {
            "succeeded": ("任务已完成", "success"),
            "failed": ("任务执行失败", "error"),
            "canceled": ("任务已取消", "warning"),
        }
        label, severity = labels[task_status]
        summary = f"{label}：{task.kind}"
        emit_card(
            db,
            owner_id=task.owner_id,
            source_key=f"task:{task.id}:{task_status}",
            kind="task_status",
            title=label,
            summary=summary,
            severity=severity,
            payload={
                "task_id": task.id,
                "task_kind": task.kind,
                "status": task_status,
                "links": [{"label": "查看任务详情", "url": "#tasks"}],
            },
        )
        db.commit()
    except Exception:  # noqa: BLE001 - card emission must not affect task state
        db.rollback()


def safe_export_card(db: Session, job_id: str, owner_id: str, ok: bool) -> None:
    try:
        emit_card(
            db,
            owner_id=owner_id,
            source_key=f"export:{job_id}:{'ready' if ok else 'failed'}",
            kind="export_ready" if ok else "notice",
            title="数据导出已就绪" if ok else "数据导出失败",
            summary="加密数据导出包已生成，可在有效期内下载一次。" if ok else "后台导出任务失败，可稍后重试。",
            severity="success" if ok else "error",
            payload={
                "export_id": job_id,
                "status": "ready" if ok else "failed",
                "links": [{"label": "查看导出任务", "url": "#exports"}],
            },
        )
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()


def _owned_card(db: Session, card_id: str, user: User, operation: str) -> MessageCard:
    card = db.get(MessageCard, card_id)
    if card is None or card.owner_id != user.id:
        audit_admin_content_denied(
            db, user, resource="message_card", resource_id=card_id, operation=operation
        )
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Card not found")
    return card


# --------------------------------------------------------------- user routes


@router.get("/cards")
def list_cards(
    card_status: str | None = Query(default=None, alias="status"),
    kind: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(MessageCard).where(MessageCard.owner_id == user.id)
    count_stmt = select(func.count(MessageCard.id)).where(
        MessageCard.owner_id == user.id, MessageCard.status == "unread"
    )
    if card_status in {"unread", "read", "acked"}:
        stmt = stmt.where(MessageCard.status == card_status)
    if kind:
        stmt = stmt.where(MessageCard.kind == kind)
    items = db.scalars(stmt.order_by(MessageCard.created_at.desc()).limit(limit)).all()
    return {
        "items": [card_to_dict(c) for c in items],
        "unread": int(db.scalar(count_stmt) or 0),
    }


@router.get("/cards/unread-count")
def unread_count(
    user: User = Depends(get_active_user), db: Session = Depends(get_db)
) -> dict[str, int]:
    n = db.scalar(
        select(func.count(MessageCard.id)).where(
            MessageCard.owner_id == user.id, MessageCard.status == "unread"
        )
    )
    return {"unread": int(n or 0)}


@router.post("/cards/read-all")
def read_all_cards(
    user: User = Depends(get_active_user), db: Session = Depends(get_db)
) -> dict[str, int]:
    now = utcnow()
    res = db.execute(
        update(MessageCard)
        .where(MessageCard.owner_id == user.id, MessageCard.status == "unread")
        .values(status="read", read_at=now, updated_at=now)
    )
    db.commit()
    return {"updated": int(res.rowcount or 0)}


@router.post("/cards/{card_id}/read")
def read_card(
    card_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    card = _owned_card(db, card_id, user, "read")
    if card.status == "unread":
        card.status = "read"
        card.read_at = utcnow()
        card.updated_at = utcnow()
        db.commit()
        db.refresh(card)
    return card_to_dict(card)


# ------------------------------------------------------------- device routes


@router.get("/device/cards")
def device_list_cards(
    include_acked: bool = False,
    limit: int = Query(default=50, ge=1, le=200),
    device: Device = Depends(get_current_device),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(MessageCard).where(MessageCard.owner_id == device.owner_id)
    if not include_acked:
        stmt = stmt.where(MessageCard.status != "acked")
    items = db.scalars(stmt.order_by(MessageCard.created_at.desc()).limit(limit)).all()
    return {"items": [card_to_dict(c) for c in items]}


@router.post("/device/cards/{card_id}/ack")
def device_ack_card(
    card_id: str,
    device: Device = Depends(get_current_device),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    card = db.get(MessageCard, card_id)
    if card is None or card.owner_id != device.owner_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Card not found")
    if card.status != "acked":
        now = utcnow()
        card.status = "acked"
        card.acked_by_device_id = device.id
        card.acked_at = now
        if card.read_at is None:
            card.read_at = now
        card.updated_at = now
        record_workspace_audit(
            db,
            "card.device.ack",
            actor_type="device",
            actor_id=device.id,
            target_id=card.id,
            metadata={"kind": card.kind, "severity": card.severity},
        )
        db.commit()
        db.refresh(card)
    return card_to_dict(card)
