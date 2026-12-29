from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from fastapi import Request
from sqlalchemy import update
from sqlalchemy.orm import Session

from hub.config import get_settings
from hub.email import EmailDeliveryError
from hub.models import PasswordResetToken, User, utcnow
from hub.security import create_opaque_token, hash_token
from hub.system_settings import stored_public_base_url

RESET_TOKEN_MINUTES = 30


def public_base_url(request: Request | None = None, db: Session | None = None) -> str:
    """Link base URL: verified console public domain > env > current request."""
    stored = stored_public_base_url(db)
    if stored:
        return stored
    configured = get_settings().public_base_url.strip().rstrip("/")
    if configured:
        return configured
    if request is not None:
        return str(request.base_url).rstrip("/")
    return ""


def reset_path(token: str) -> str:
    return f"/web/?reset={quote(token)}"


def reset_url(token: str, request: Request | None = None, db: Session | None = None) -> str:
    return f"{public_base_url(request, db)}{reset_path(token)}"


def create_password_reset(
    db: Session, user: User, expires_minutes: int = RESET_TOKEN_MINUTES
) -> tuple[str, datetime]:
    now = utcnow()
    db.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.user_id == user.id, PasswordResetToken.used_at.is_(None))
        .values(used_at=now)
    )
    token = create_opaque_token("dsh_reset")
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=expires_minutes)
    db.add(
        PasswordResetToken(
            user_id=user.id,
            token_hash=hash_token(token),
            expires_at=expires_at,
        )
    )
    db.flush()
    return token, expires_at


def password_reset_message(
    user: User,
    token: str,
    request: Request | None = None,
    db: Session | None = None,
) -> tuple[str, str]:
    if not user.email:
        raise EmailDeliveryError("User has no email address")
    url = reset_url(token, request, db)
    body = (
        "你好：\n\n"
        "有人请求重置你的 SicFAN 密码。若这是你本人发起的操作，请打开：\n\n"
        f"{url}\n\n"
        f"链接 {RESET_TOKEN_MINUTES} 分钟内有效，且只能使用一次。\n"
        "如果不是你发起的，请忽略这封邮件。\n"
    )
    return "SicFAN 密码重置", body
