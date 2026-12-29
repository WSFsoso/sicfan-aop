from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from hub.config import get_settings
from hub.database import get_db
from hub.dependencies import get_current_user
from hub.email import EmailDeliveryError
from hub.gateway_server import ensure_workspace_gateway
from hub.models import PasswordResetToken, RefreshToken, RegistrationInvite, User, utcnow
from hub.metrics import observe_rate_limit
from hub.notifications import deliver_email
from hub.observability import client_ip
from hub.rate_limit import (
    allow_forgot_request,
    clear_login_failures,
    login_blocked_seconds,
    record_login_failure,
)
from hub.recovery import create_password_reset, password_reset_message
from hub.schemas import (
    ForgotPasswordRequest,
    LoginRequest,
    OwnUserOut,
    RefreshRequest,
    RegisterRequest,
    ResetPasswordRequest,
    TokenPair,
)
from hub.security import (
    create_access_token,
    create_refresh_token,
    hash_password,
    hash_token,
    is_expired,
    verify_password,
)
from hub.system_settings import resolve_smtp_config
from hub.workspace_store import provision_workspace_for_user

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def issue_tokens(db: Session, user: User) -> TokenPair:
    settings = get_settings()
    refresh_token = create_refresh_token()
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_token(refresh_token),
            expires_at=datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_days),
        )
    )
    db.commit()
    return TokenPair(
        access_token=create_access_token(user.id, user.token_version),
        refresh_token=refresh_token,
        expires_in=settings.access_token_minutes * 60,
    )


@router.post("/login", response_model=TokenPair)
def login(request: LoginRequest, http_request: Request, db: Session = Depends(get_db)) -> TokenPair:
    settings = get_settings()
    client = client_ip(http_request)
    wait = login_blocked_seconds(settings, request.username, client)
    if wait > 0:
        observe_rate_limit("login")
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many login attempts",
            headers={"Retry-After": str(wait)},
        )
    user = db.scalar(select(User).where(User.username == request.username))
    if user is None or not user.is_active or not verify_password(request.password, user.password_hash):
        record_login_failure(settings, request.username, client)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid username or password")
    clear_login_failures(settings, request.username)
    return issue_tokens(db, user)


@router.post("/register", response_model=TokenPair, status_code=status.HTTP_201_CREATED)
def register(request: RegisterRequest, db: Session = Depends(get_db)) -> TokenPair:
    invite = db.scalar(
        select(RegistrationInvite).where(
            RegistrationInvite.token_hash == hash_token(request.invite_token)
        )
    )
    if invite is None or invite.used_at is not None or is_expired(invite.expires_at):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invite is invalid, expired, or already used")
    if db.scalar(select(User.id).where(User.username == request.username)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Username already exists")
    if db.scalar(select(User.id).where(User.email == invite.email)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Email is already registered")

    user = User(
        username=request.username,
        display_name=request.display_name,
        email=invite.email,
        email_verified_at=utcnow(),
        password_hash=hash_password(request.password),
        role=invite.role,
    )
    db.add(user)
    workspace = None
    try:
        db.flush()
        workspace = provision_workspace_for_user(db, get_settings(), user)
        consumed = db.execute(
            update(RegistrationInvite)
            .where(
                RegistrationInvite.id == invite.id,
                RegistrationInvite.used_at.is_(None),
            )
            .values(used_at=utcnow(), used_by=user.id)
        )
        if consumed.rowcount != 1:
            db.rollback()
            raise HTTPException(status.HTTP_409_CONFLICT, "Invite was already used")
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Username or email already exists") from exc
    if workspace is not None and workspace.gateway_port:
        ensure_workspace_gateway(workspace.gateway_port, workspace.id)
    db.refresh(user)
    return issue_tokens(db, user)


@router.post("/refresh", response_model=TokenPair)
def refresh(request: RefreshRequest, db: Session = Depends(get_db)) -> TokenPair:
    stored = db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(request.refresh_token))
    )
    if stored is None or stored.revoked_at is not None or is_expired(stored.expires_at):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired refresh token")
    user = db.get(User, stored.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User is unavailable")
    stored.revoked_at = utcnow()
    return issue_tokens(db, user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: RefreshRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    stored = db.scalar(
        select(RefreshToken).where(
            RefreshToken.token_hash == hash_token(request.refresh_token),
            RefreshToken.user_id == user.id,
        )
    )
    if stored is not None:
        stored.revoked_at = utcnow()
        db.commit()


@router.post("/password/forgot", status_code=status.HTTP_202_ACCEPTED)
def forgot_password(
    request: ForgotPasswordRequest,
    http_request: Request,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    accepted = {"status": "accepted"}
    settings = get_settings()
    allowed, wait = allow_forgot_request(settings, client_ip(http_request))
    if not allowed:
        observe_rate_limit("forgot")
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many requests",
            headers={"Retry-After": str(wait)},
        )
    user = db.scalar(select(User).where(User.email == request.email, User.is_active.is_(True)))
    if user is None or resolve_smtp_config(db) is None:
        return accepted
    token, _expires_at = create_password_reset(db, user)
    db.commit()
    try:
        subject, body = password_reset_message(user, token, http_request, db)
    except EmailDeliveryError:
        return accepted
    deliver_email(
        db,
        recipient=user.email or "",
        subject=subject,
        body=body,
        summary="密码重置链接已发送至绑定邮箱，30 分钟内有效且只能使用一次。",
        kind="password_reset",
        user_id=user.id,
    )
    db.commit()
    return accepted


@router.post("/password/reset", status_code=status.HTTP_204_NO_CONTENT)
def reset_password(request: ResetPasswordRequest, db: Session = Depends(get_db)) -> None:
    stored = db.scalar(
        select(PasswordResetToken).where(
            PasswordResetToken.token_hash == hash_token(request.token)
        )
    )
    if stored is None or stored.used_at is not None or is_expired(stored.expires_at):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Reset token is invalid or expired")
    user = db.get(User, stored.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Reset token is invalid or expired")

    now = utcnow()
    consumed = db.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.id == stored.id, PasswordResetToken.used_at.is_(None))
        .values(used_at=now)
    )
    if consumed.rowcount != 1:
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Reset token was already used")
    user.password_hash = hash_password(request.new_password)
    user.token_version += 1
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    db.commit()


@router.get("/me", response_model=OwnUserOut)
def me(user: User = Depends(get_current_user)) -> User:
    return user
