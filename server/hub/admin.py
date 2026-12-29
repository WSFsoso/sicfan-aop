from html import escape
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from hub import __version__
from hub.config import get_settings
from hub.database import get_db
from hub.dependencies import get_admin
from hub.model_defaults import (
    ModelDefaultError,
    info as model_default_info,
    update as update_model_default,
)
from hub.notifications import deliver_email
from hub.models import (
    Conversation,
    Device,
    Message,
    RegistrationInvite,
    Task,
    User,
    WorkspaceInstance,
    utcnow,
)
from hub.recovery import create_password_reset, public_base_url, reset_path
from hub.supervisor import get_supervisor
from hub.workspace_store import WorkspaceUrlError, bind_admin_url, normalize_dsh_url
from hub.schemas import (
    AdminStats,
    AdminUserOut,
    DshWebUpdate,
    EmailUpdate,
    InviteCreate,
    InviteCreated,
    InviteOut,
    ModelDefaultInfo,
    ModelDefaultUpdate,
    RecoveryLinkOut,
)
from hub.security import create_opaque_token, hash_token

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])
started_at = datetime.now(timezone.utc)


@router.get("/model-default", response_model=ModelDefaultInfo)
def get_model_default(
    _admin: User = Depends(get_admin), db: Session = Depends(get_db)
) -> dict:
    try:
        return model_default_info(db, get_settings())
    except ModelDefaultError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.put("/model-default", response_model=ModelDefaultInfo)
def set_model_default(
    request: ModelDefaultUpdate,
    admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> dict:
    try:
        return update_model_default(
            db,
            get_settings(),
            api_key=request.api_key,
            base_url=request.base_url,
            clear_key=request.clear_key,
            updated_by=admin.id,
        )
    except ModelDefaultError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.get("/users", response_model=list[AdminUserOut])
def list_users(
    _admin: User = Depends(get_admin), db: Session = Depends(get_db)
) -> list[User]:
    return list(db.scalars(select(User).order_by(User.username)))


@router.patch("/users/{user_id}/email", response_model=AdminUserOut)
def set_email(
    user_id: str,
    request: EmailUpdate,
    _admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    user.email = request.email
    user.email_verified_at = utcnow()
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Email is already registered") from exc
    db.refresh(user)
    return user


@router.post("/users/{user_id}/password-reset", response_model=RecoveryLinkOut)
def create_recovery_link(
    user_id: str,
    http_request: Request,
    _admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> RecoveryLinkOut:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    token, expires_at = create_password_reset(db, user)
    db.commit()
    path = reset_path(token)
    url = f"{public_base_url(http_request, db)}{path}"
    return RecoveryLinkOut(
        token=token, reset_path=path, url=url, expires_at=expires_at
    )


INVITE_EMAIL_SUBJECT = "SicFAN 注册邀请"


def _invite_email_bodies(url: str, expires_hours: int) -> tuple[str, str]:
    """Plain-text fallback plus a styled HTML invitation with a clear CTA."""
    plain = (
        "你好：\n\n"
        "管理员邀请你注册 SicFAN。\n"
        "请点击或复制以下链接，设置用户名和密码：\n\n"
        f"{url}\n\n"
        f"邀请链接将在 {expires_hours} 小时后失效，且只能使用一次。\n"
        "如果这不是发给你的，请忽略并删除本邮件。\n\n"
        "—— 此邮件由系统自动发送，请勿直接回复。\n"
    )
    safe_url = escape(url, quote=True)
    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{INVITE_EMAIL_SUBJECT}</title>
</head>
<body style="margin:0;padding:0;background-color:#f4f7fb;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC','Microsoft YaHei',Arial,sans-serif;color:#172033;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color:#f4f7fb;padding:32px 16px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background-color:#ffffff;border:1px solid #dce5f0;border-radius:16px;">
          <tr>
            <td style="background-color:#111d33;border-radius:15px 15px 0 0;padding:28px 32px;">
              <div style="width:44px;height:44px;line-height:44px;text-align:center;border-radius:12px;background-color:#165dff;color:#ffffff;font-weight:800;font-size:15px;letter-spacing:-0.5px;">SF</div>
              <div style="margin-top:18px;color:#8fb0ff;font-size:11px;font-weight:700;letter-spacing:2px;">SICFAN</div>
              <h1 style="margin:8px 0 0;color:#ffffff;font-size:22px;line-height:1.35;font-weight:700;">你收到了注册邀请</h1>
            </td>
          </tr>
          <tr>
            <td style="padding:30px 32px 8px;font-size:15px;line-height:1.8;color:#34445c;">
              <p style="margin:0 0 14px;">你好：</p>
              <p style="margin:0 0 22px;">管理员邀请你加入 <strong>SicFAN</strong>。点击下方按钮设置用户名和密码，即可开始使用你的专属工作区。</p>
            </td>
          </tr>
          <tr>
            <td align="center" style="padding:4px 32px 24px;">
              <a href="{safe_url}" style="display:inline-block;padding:13px 30px;border-radius:10px;background-color:#165dff;color:#ffffff;text-decoration:none;font-size:15px;font-weight:700;">接受邀请并创建账号</a>
            </td>
          </tr>
          <tr>
            <td style="padding:0 32px 26px;font-size:13px;line-height:1.7;color:#66758c;">
              <p style="margin:0 0 8px;">如果按钮无法点击，请复制以下链接到浏览器打开：</p>
              <p style="margin:0;padding:10px 12px;background-color:#f4f7fb;border:1px solid #dce5f0;border-radius:8px;word-break:break-all;font-size:12px;"><a href="{safe_url}" style="color:#165dff;text-decoration:none;">{safe_url}</a></p>
            </td>
          </tr>
          <tr>
            <td style="padding:18px 32px 28px;font-size:12px;line-height:1.8;color:#66758c;border-top:1px solid #e8eef6;">
              <p style="margin:0 0 6px;">此邀请链接将在 <strong>{expires_hours} 小时后失效</strong>，且只能使用一次。</p>
              <p style="margin:0 0 6px;">如果这不是发给你的，或你并未预期收到此邮件，请忽略并删除本邮件。</p>
              <p style="margin:0;">此邮件由系统自动发送，请勿直接回复。</p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""
    return plain, html


@router.post("/invites", response_model=InviteCreated, status_code=status.HTTP_201_CREATED)
def create_invite(
    request: InviteCreate,
    http_request: Request,
    admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> InviteCreated:
    token = create_opaque_token("dsh_invite")
    invite = RegistrationInvite(
        email=request.email,
        role=request.role,
        token_hash=hash_token(token),
        created_by=admin.id,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=request.expires_hours),
    )
    db.add(invite)
    db.commit()
    db.refresh(invite)
    invite_path = f"/web/?invite={token}"
    url = f"{public_base_url(http_request, db)}{invite_path}"
    body, html_body = _invite_email_bodies(url, request.expires_hours)
    email_status = deliver_email(
        db,
        recipient=invite.email,
        subject=INVITE_EMAIL_SUBJECT,
        body=body,
        html_body=html_body,
        summary=(
            f"注册邀请邮件已发送至 {invite.email}，"
            f"{request.expires_hours} 小时内有效且只能使用一次。"
        ),
        kind="invite",
    )
    db.commit()
    return InviteCreated(
        **InviteOut.model_validate(invite).model_dump(),
        token=token,
        invite_path=invite_path,
        invite_url=url,
        email_sent=email_status == "sent",
    )


@router.get("/invites", response_model=list[InviteOut])
def list_invites(
    _admin: User = Depends(get_admin), db: Session = Depends(get_db)
) -> list[RegistrationInvite]:
    return list(
        db.scalars(
            select(RegistrationInvite)
            .order_by(RegistrationInvite.created_at.desc())
            .limit(100)
        )
    )


@router.patch("/users/{user_id}/dsh-web", response_model=AdminUserOut)
def set_dsh_web(
    user_id: str,
    request: DshWebUpdate,
    _admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    try:
        parsed = normalize_dsh_url(request.url) if request.url is not None else None
    except WorkspaceUrlError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    existing = db.scalar(
        select(WorkspaceInstance).where(WorkspaceInstance.user_id == user.id)
    )
    needs_stop = existing is not None and (
        parsed is None
        or existing.host != parsed[1]
        or (parsed[2] is not None and existing.status in ("running", "starting"))
    )
    if needs_stop:
        db.rollback()
        try:
            get_supervisor().stop_instance(user.id)
        except Exception:
            pass
        db.expire_all()
        user = db.get(User, user_id)
        if user is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    try:
        bind_admin_url(db, get_settings(), user, request.url)
        db.commit()
    except WorkspaceUrlError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    db.refresh(user)
    return user


def scalar_count(db: Session, statement) -> int:
    return int(db.scalar(statement) or 0)


@router.get("/stats", response_model=AdminStats)
def stats(_admin: User = Depends(get_admin), db: Session = Depends(get_db)) -> AdminStats:
    settings = get_settings()
    database_path = settings.database_url.removeprefix("sqlite:///")
    data_dir = Path(database_path).parent if database_path != settings.database_url else Path.cwd()
    data_dir.mkdir(parents=True, exist_ok=True)
    database_bytes = Path(database_path).stat().st_size if Path(database_path).is_file() else 0
    disk = shutil.disk_usage(data_dir)
    return AdminStats(
        version=__version__,
        started_at=started_at,
        users=scalar_count(db, select(func.count()).select_from(User)),
        devices=scalar_count(
            db, select(func.count()).select_from(Device).where(Device.revoked_at.is_(None))
        ),
        shared_devices=scalar_count(
            db,
            select(func.count())
            .select_from(Device)
            .where(Device.revoked_at.is_(None), Device.shared.is_(True)),
        ),
        conversations=scalar_count(db, select(func.count()).select_from(Conversation)),
        messages=scalar_count(db, select(func.count()).select_from(Message)),
        tasks_queued=scalar_count(
            db, select(func.count()).select_from(Task).where(Task.status == "queued")
        ),
        tasks_running=scalar_count(
            db, select(func.count()).select_from(Task).where(Task.status == "running")
        ),
        tasks_finished=scalar_count(
            db,
            select(func.count())
            .select_from(Task)
            .where(Task.status.in_(["succeeded", "failed", "canceled"])),
        ),
        database_bytes=database_bytes,
        disk_free_bytes=disk.free,
    )
