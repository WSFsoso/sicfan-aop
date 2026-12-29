"""In-console notification center and email delivery records.

Every outgoing notification (invite, password reset, lifecycle, system) is stored
in ``notifications`` with its email delivery status so admins and users can view
what the system sent or attempted to send. Email delivery uses the SMTP
authorization stored at first-run setup (falling back to environment SMTP).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from hub.config import get_settings
from hub.database import get_db
from hub.dependencies import get_admin, get_current_user
from hub.email import EmailDeliveryError, SmtpConfig, send_email, verify_smtp
from hub.models import Notification, User, utcnow
from hub.observability import log_event
from hub.schemas import (
    LinkCandidate,
    NotificationListOut,
    NotificationOut,
    NotificationSettingsOut,
    PublicBaseUrlUpdate,
    SmtpInfo,
    SmtpSettingsUpdate,
)
from hub.system_settings import (
    SystemSettingsError,
    decrypt_secret,
    get_system_settings,
    link_candidates,
    normalize_public_base_url,
    resolve_smtp_config,
    set_public_base_url,
    set_smtp_config,
    smtp_info,
    stored_public_base_url,
    verify_public_base_url,
)

router = APIRouter(prefix="/api/v1", tags=["notifications"])

MAX_ERROR_CHARS = 240


def record_notification(
    db: Session,
    *,
    subject: str,
    body: str = "",
    kind: str = "system",
    recipient: str = "",
    user_id: str | None = None,
    email_status: str = "skipped",
    email_error: str | None = None,
) -> Notification:
    row = Notification(
        user_id=user_id,
        recipient=(recipient or "").strip()[:320],
        subject=subject[:255],
        body=body or "",
        kind=(kind or "system")[:32],
        email_status=email_status[:16],
        email_error=(email_error[:MAX_ERROR_CHARS] if email_error else None),
    )
    db.add(row)
    db.flush()
    return row


def deliver_email(
    db: Session,
    *,
    recipient: str | None,
    subject: str,
    body: str,
    kind: str,
    html_body: str | None = None,
    summary: str | None = None,
    user_id: str | None = None,
) -> str:
    """Best-effort email + always record a notification row; never raises.

    Returns the email status: ``sent``, ``failed`` or ``skipped``. The caller is
    responsible for committing the session.
    """
    recipient_text = (recipient or "").strip()
    stored_body = summary if summary is not None else body[:1000]
    if not recipient_text:
        record_notification(
            db,
            subject=subject,
            body=stored_body,
            kind=kind,
            recipient="",
            user_id=user_id,
            email_status="skipped",
            email_error="未绑定邮箱地址",
        )
        return "skipped"
    try:
        config = resolve_smtp_config(db)
    except SystemSettingsError as exc:
        record_notification(
            db,
            subject=subject,
            body=stored_body,
            kind=kind,
            recipient=recipient_text,
            user_id=user_id,
            email_status="failed",
            email_error=str(exc),
        )
        return "failed"
    if config is None:
        record_notification(
            db,
            subject=subject,
            body=stored_body,
            kind=kind,
            recipient=recipient_text,
            user_id=user_id,
            email_status="skipped",
            email_error="SMTP 未配置",
        )
        return "skipped"
    try:
        send_email(
            recipient_text,
            subject,
            body,
            html_body=html_body,
            config=config,
        )
    except EmailDeliveryError as exc:
        message = str(exc) or "Email delivery failed"
        record_notification(
            db,
            subject=subject,
            body=stored_body,
            kind=kind,
            recipient=recipient_text,
            user_id=user_id,
            email_status="failed",
            email_error=message,
        )
        log_event(
            "notification.email_failed",
            kind=kind,
            error=type(exc).__name__,
        )
        return "failed"
    record_notification(
        db,
        subject=subject,
        body=stored_body,
        kind=kind,
        recipient=recipient_text,
        user_id=user_id,
        email_status="sent",
    )
    return "sent"


def notifications_enabled(db: Session) -> bool:
    try:
        return resolve_smtp_config(db) is not None
    except SystemSettingsError:
        return False


def _settings_out(db: Session, request: Request) -> NotificationSettingsOut:
    row = get_system_settings(db)
    public = stored_public_base_url(db)
    return NotificationSettingsOut(
        smtp=SmtpInfo(**smtp_info(db)),
        public_base_url=public or None,
        public_base_url_verified_at=(
            row.public_base_url_verified_at if row is not None and public else None
        ),
        notifications_enabled=notifications_enabled(db),
        link_candidates=[
            LinkCandidate(**item) for item in link_candidates(db, request)
        ],
    )


@router.get("/notifications", response_model=NotificationListOut)
def list_notifications(
    limit: int = Query(default=100, ge=1, le=200),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationListOut:
    stmt = select(Notification)
    if user.role != "admin":
        conditions = [Notification.user_id == user.id]
        if user.email:
            conditions.append(func.lower(Notification.recipient) == user.email.lower())
        stmt = stmt.where(or_(*conditions))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    items = list(
        db.scalars(
            stmt.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(
                limit
            )
        )
    )
    return NotificationListOut(
        items=[NotificationOut.model_validate(item) for item in items],
        total=int(total),
    )


@router.get("/admin/notifications/settings", response_model=NotificationSettingsOut)
def get_notification_settings(
    http_request: Request,
    _admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> NotificationSettingsOut:
    return _settings_out(db, http_request)


@router.put("/admin/notifications/smtp", response_model=NotificationSettingsOut)
def update_smtp_settings(
    request: SmtpSettingsUpdate,
    http_request: Request,
    admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> NotificationSettingsOut:
    password = (request.smtp_password or "").strip()
    if not password:
        row = get_system_settings(db)
        if row is not None and row.smtp_password_encrypted:
            try:
                password = decrypt_secret(
                    get_settings(), row.smtp_password_encrypted
                )
            except SystemSettingsError as exc:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    if not password:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "请填写 SMTP 授权码"
        )
    config = SmtpConfig(
        host=request.smtp_host,
        port=request.smtp_port,
        username=request.smtp_username,
        password=password,
        from_addr=request.smtp_from,
        starttls=request.smtp_starttls,
        ssl_mode=request.smtp_ssl,
    )
    try:
        verify_smtp(config)
    except EmailDeliveryError as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"SMTP 验证失败：{exc}"
        ) from exc
    now = utcnow()
    set_smtp_config(db, config, updated_by=admin.id, verified_at=now)
    record_notification(
        db,
        subject="SMTP 邮件配置已更新",
        body=(
            f"已通过 {config.host}:{config.port} 连接、加密与登录验证，"
            "邀请、密码找回与账号生命周期邮件将正常发送。"
        ),
        kind="system",
        recipient=admin.email or "",
        user_id=admin.id,
        email_status="info",
    )
    db.commit()
    return _settings_out(db, http_request)


@router.put("/admin/notifications/public-base-url", response_model=NotificationSettingsOut)
def update_public_base_url(
    request: PublicBaseUrlUpdate,
    http_request: Request,
    admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> NotificationSettingsOut:
    try:
        base_url = normalize_public_base_url(request.public_base_url)
        if base_url:
            verify_public_base_url(base_url)
    except SystemSettingsError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    now = utcnow()
    set_public_base_url(
        db,
        base_url=base_url,
        verified_at=now if base_url else None,
        updated_by=admin.id,
    )
    if base_url:
        subject = "公网访问域名已更新"
        body = (
            f"公网域名 {base_url} 已通过回源验证，之后所有邀请、密码找回与邮件链接均以此域名生成。"
        )
    else:
        subject = "公网访问域名已清除"
        body = "已清除公网域名，链接将回退为当前访问地址或管理员选择的组网基址。"
    record_notification(
        db,
        subject=subject,
        body=body,
        kind="system",
        recipient=admin.email or "",
        user_id=admin.id,
        email_status="info",
    )
    db.commit()
    return _settings_out(db, http_request)
