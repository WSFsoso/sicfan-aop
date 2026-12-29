import secrets

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from hub.auth import issue_tokens
from hub.config import get_settings
from hub.database import get_db
from hub.email import EmailDeliveryError, SmtpConfig, verify_smtp
from hub.lifecycle import (
    STATE_ACTIVE,
    STATE_CLAIM_PENDING,
    STATE_DORMANT,
    STATE_PURGE_GRACE,
    admin_summary,
    current_state,
    set_state,
)
from hub.models import User, utcnow
from hub.notifications import record_notification
from hub.schemas import BootstrapAdminCreate, BootstrapStatus, TokenPair
from hub.security import hash_password
from hub.system_settings import (
    SystemSettingsError,
    normalize_public_base_url,
    set_public_base_url,
    set_smtp_config,
    verify_public_base_url,
)

router = APIRouter(prefix="/api/v1/bootstrap", tags=["bootstrap"])


def admin_exists(db: Session) -> bool:
    return db.scalar(select(User.id).where(User.role == "admin")) is not None


@router.get("/status", response_model=BootstrapStatus)
def bootstrap_status(db: Session = Depends(get_db)) -> BootstrapStatus:
    settings = get_settings()
    exists = admin_exists(db)
    state = current_state(db)
    return BootstrapStatus(
        initialized=exists,
        admin_exists=exists,
        bootstrap_token_required=not exists,
        bootstrap_token_configured=settings.bootstrap_token is not None,
        state=state,
        user_access_allowed=(
            not exists
            and state in {STATE_DORMANT, STATE_PURGE_GRACE}
        ),
    )


@router.post("/admin", response_model=TokenPair, status_code=status.HTTP_201_CREATED)
def create_initial_admin(
    request: BootstrapAdminCreate, db: Session = Depends(get_db)
) -> TokenPair:
    settings = get_settings()
    if admin_exists(db):
        raise HTTPException(status.HTTP_409_CONFLICT, "Administrator already exists")
    if settings.bootstrap_token is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Bootstrap token is not configured on this server",
        )
    expected = settings.bootstrap_token.get_secret_value()
    if not secrets.compare_digest(request.bootstrap_token, expected):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid bootstrap token")
    if db.scalar(select(User.id).where(User.username == request.username)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Username already exists")

    smtp_config = SmtpConfig(
        host=request.smtp_host,
        port=request.smtp_port,
        username=request.smtp_username,
        password=request.smtp_password,
        from_addr=request.smtp_from,
        starttls=request.smtp_starttls,
        ssl_mode=request.smtp_ssl,
    )
    try:
        verify_smtp(smtp_config)
    except EmailDeliveryError as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"SMTP 验证失败：{exc}"
        ) from exc

    public_base_url = ""
    if request.public_base_url and request.public_base_url.strip():
        try:
            public_base_url = normalize_public_base_url(request.public_base_url)
            verify_public_base_url(public_base_url)
        except SystemSettingsError as exc:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, f"公网域名验证失败：{exc}"
            ) from exc

    user = User(
        username=request.username,
        display_name=request.display_name,
        email=request.email,
        email_verified_at=utcnow() if request.email else None,
        password_hash=hash_password(request.password),
        role="admin",
    )
    db.add(user)
    try:
        db.flush()
        now = utcnow()
        set_smtp_config(db, smtp_config, updated_by=user.id, verified_at=now)
        set_public_base_url(
            db,
            base_url=public_base_url,
            verified_at=now if public_base_url else None,
            updated_by=user.id,
        )
        notice = (
            "已完成首次安装：SMTP 连接、加密与登录验证通过，邮件通知已启用。"
            + (
                f" 公网域名 {public_base_url} 已通过回源验证，所有链接将以此为基础。"
                if public_base_url
                else " 未配置公网域名，链接将按当前访问地址或管理员所选组网基址生成。"
            )
        )
        record_notification(
            db,
            subject="系统初始化完成",
            body=notice,
            kind="system",
            recipient=user.email or "",
            user_id=user.id,
            email_status="info",
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Administrator already exists or username is taken",
        ) from exc
    db.refresh(user)
    previous_state = current_state(db)
    needs_claim = (
        previous_state in {STATE_DORMANT, STATE_PURGE_GRACE}
        and admin_summary(db)["frozen_members"] > 0
    )
    set_state(db, STATE_CLAIM_PENDING if needs_claim else STATE_ACTIVE)
    db.commit()
    return issue_tokens(db, user)
