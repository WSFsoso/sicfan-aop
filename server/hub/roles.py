from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from hub.character_card import CardValidationError, export_card, normalize_card
from hub.config import get_settings
from hub.png_card import (
    MAX_PNG_BYTES,
    PngCardError,
    embed_card_in_png,
    extract_card_from_png,
    placeholder_png,
    validate_png,
)
from hub.role_policy import (
    RolePolicyError,
    activation_preview,
    normalize_policy,
    policy_hash,
    terminal_allowed,
)
from hub.database import get_db
from hub.dependencies import RoleContext, get_active_user, get_current_device, get_role_context
from hub.models import (
    Device,
    LifecycleAudit,
    Project,
    Role,
    RoleProjectBinding,
    RoleSession,
    Task,
    User,
)
from hub.privacy import audit_admin_content_denied
from hub.schemas import (
    DeviceRoleRuntimeOut,
    RoleActivateRequest,
    RoleDeviceOut,
    RoleProjectOut,
    RoleSessionOut,
    RoleSessionSelfCreate,
    RoleActivationPreview,
    RoleCreate,
    RoleOut,
    RoleTaskCreate,
    RoleTerminalTokenOut,
    RoleTerminalTokenRequest,
    RoleUpdate,
    TaskOut,
)
from hub.security import create_role_terminal_token, hash_token
from hub.workspace_tickets import record_workspace_audit

router = APIRouter(prefix="/api/v1/roles", tags=["roles"])
role_task_router = APIRouter(prefix="/api/v1/role", tags=["role-terminal"])


def owned_role(db: Session, user: User, role_id: str) -> Role:
    role = db.get(Role, role_id)
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Role not found")
    if role.owner_id != user.id:
        audit_admin_content_denied(
            db, user, resource="role", resource_id=role.id, operation="access"
        )
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Role not found")
    return role


@router.get("", response_model=list[RoleOut])
def list_roles(
    user: User = Depends(get_active_user), db: Session = Depends(get_db)
) -> list[Role]:
    return list(
        db.scalars(select(Role).where(Role.owner_id == user.id).order_by(Role.created_at))
    )


@router.post("", response_model=RoleOut, status_code=status.HTTP_201_CREATED)
def create_role(
    request: RoleCreate,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Role:
    try:
        policy = normalize_policy(request.policy)
    except RolePolicyError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    role = Role(
        owner_id=user.id,
        name=request.name.strip(),
        description=request.description,
        card=request.card,
        policy=policy,
    )
    db.add(role)
    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Role name already exists") from exc
    db.refresh(role)
    return role


@router.post("/import", response_model=RoleOut, status_code=status.HTTP_201_CREATED)
def import_character_card(
    card: dict,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Role:
    try:
        normalized = normalize_card(card)
    except CardValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    data = normalized["data"]
    description = (data.get("creator_notes") or data.get("description") or "")[:500]
    try:
        policy = normalize_policy(
            (data.get("extensions") or {}).get("aop", {}).get("policy")
        )
    except RolePolicyError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    role = Role(
        owner_id=user.id,
        name=data["name"][:100],
        description=description,
        card=normalized,
        policy=policy,
    )
    db.add(role)
    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Role name already exists") from exc
    db.refresh(role)
    return role


@router.post("/import-png", response_model=RoleOut, status_code=status.HTTP_201_CREATED)
async def import_png_character_card(
    request: Request,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Role:
    payload = await request.body()
    if len(payload) > MAX_PNG_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "PNG exceeds 8 MiB")
    try:
        normalized = extract_card_from_png(payload)
    except PngCardError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    data = normalized["data"]
    description = (data.get("creator_notes") or data.get("description") or "")[:500]
    try:
        policy = normalize_policy(
            (data.get("extensions") or {}).get("aop", {}).get("policy")
        )
    except RolePolicyError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    avatar = None
    if len(payload) <= 4 * 1024 * 1024:
        try:
            validate_png(payload)
            avatar = payload
        except PngCardError:
            avatar = None
    role = Role(
        owner_id=user.id,
        name=data["name"][:100],
        description=description,
        card=normalized,
        policy=policy,
        avatar_png=avatar,
    )
    db.add(role)
    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Role name already exists") from exc
    db.refresh(role)
    return role


@router.post("/{role_id}/avatar", response_model=RoleOut)
async def upload_role_avatar(
    role_id: str,
    request: Request,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Role:
    role = owned_role(db, user, role_id)
    payload = await request.body()
    if len(payload) > 4 * 1024 * 1024:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Avatar exceeds 4 MiB")
    try:
        validate_png(payload)
    except PngCardError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    role.avatar_png = payload
    db.commit()
    db.refresh(role)
    return role


@router.get("/{role_id}/avatar")
def get_role_avatar(
    role_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Response:
    role = owned_role(db, user, role_id)
    if not role.avatar_png:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Role has no avatar")
    return Response(
        content=role.avatar_png,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=300"},
    )


@router.delete("/{role_id}/avatar", status_code=status.HTTP_204_NO_CONTENT)
def delete_role_avatar(
    role_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> None:
    role = owned_role(db, user, role_id)
    role.avatar_png = None
    db.commit()


@router.get("/{role_id}/export-png")
def export_role_png(
    role_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Response:
    role = owned_role(db, user, role_id)
    card = export_card(role)
    try:
        base = role.avatar_png if role.avatar_png else placeholder_png()
        output = embed_card_in_png(base, card)
    except PngCardError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return Response(
        content=output,
        media_type="image/png",
        headers={
            "Content-Disposition": f'attachment; filename="role-{role.id}.png"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/{role_id}/export", response_model=dict)
def export_character_card(
    role_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> dict:
    role = owned_role(db, user, role_id)
    return export_card(role)


@router.get("/{role_id}", response_model=RoleOut)
def get_role(
    role_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Role:
    return owned_role(db, user, role_id)


@router.patch("/{role_id}", response_model=RoleOut)
def update_role(
    role_id: str,
    request: RoleUpdate,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Role:
    role = owned_role(db, user, role_id)
    if request.name is not None:
        role.name = request.name.strip()
    if request.description is not None:
        role.description = request.description
    if request.card is not None:
        role.card = request.card
    if request.policy is not None:
        try:
            role.policy = normalize_policy(request.policy)
        except RolePolicyError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Role name already exists") from exc
    db.refresh(role)
    return role


@router.delete("/{role_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_role(
    role_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> None:
    role = owned_role(db, user, role_id)
    db.delete(role)
    db.commit()


@router.get("/{role_id}/activation-preview", response_model=RoleActivationPreview)
def activation_preview_route(
    role_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        return activation_preview(owned_role(db, user, role_id))
    except RolePolicyError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"Role policy must be updated first: {exc}"
        ) from exc


@router.post("/{role_id}/activate", response_model=RoleOut)
def activate_role(
    role_id: str,
    request: RoleActivateRequest,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Role:
    role = owned_role(db, user, role_id)
    try:
        expected = policy_hash(role.policy)
    except RolePolicyError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"Role policy must be updated first: {exc}"
        ) from exc
    if not request.confirm:
        raise HTTPException(status.HTTP_409_CONFLICT, "Activation requires explicit confirmation")
    if request.policy_hash != expected:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Policy changed since preview; request activation preview again",
        )
    db.execute(
        update(Role)
        .where(Role.owner_id == user.id, Role.id != role.id, Role.active.is_(True))
        .values(active=False)
    )
    role.active = True
    record_workspace_audit(
        db,
        "role.activated",
        actor_type="user",
        actor_id=user.id,
        target_id=role.id,
        metadata={"policy_hash": expected[:12]},
    )
    db.commit()
    db.refresh(role)
    return role


@router.post("/{role_id}/deactivate", response_model=RoleOut)
def deactivate_role(
    role_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Role:
    role = owned_role(db, user, role_id)
    role.active = False
    record_workspace_audit(
        db, "role.deactivated", actor_type="user", actor_id=user.id, target_id=role.id
    )
    db.commit()
    db.refresh(role)
    return role


@router.post("/{role_id}/terminal-token", response_model=RoleTerminalTokenOut)
def issue_role_terminal_token(
    role_id: str,
    request: RoleTerminalTokenRequest,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> RoleTerminalTokenOut:
    role = owned_role(db, user, role_id)
    if not role.active:
        raise HTTPException(status.HTTP_409_CONFLICT, "Role is not active")
    if not terminal_allowed(role.policy):
        raise HTTPException(status.HTTP_409_CONFLICT, "Role terminal permission is disabled")
    device = db.get(Device, request.device_id)
    if device is None or device.owner_id != user.id or device.revoked_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Device not found")
    if "dsh.run" not in (device.capabilities or []):
        raise HTTPException(status.HTTP_409_CONFLICT, "Device does not support dsh.run")
    settings = get_settings()
    scopes = ["dsh.run"]
    record_workspace_audit(
        db,
        "role.terminal_token.issued",
        actor_type="user",
        actor_id=user.id,
        target_id=role.id,
        metadata={"device_id": device.id},
    )
    db.commit()
    return RoleTerminalTokenOut(
        access_token=create_role_terminal_token(
            role.id, user.id, device.id, device.credential_version, scopes
        ),
        expires_in=settings.role_token_minutes * 60,
        role_id=role.id,
        device_id=device.id,
        scopes=scopes,
    )


@role_task_router.post("/tasks", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
def create_role_task(
    request: RoleTaskCreate,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=100),
    context: RoleContext = Depends(get_role_context),
    db: Session = Depends(get_db),
) -> Task:
    if idempotency_key:
        existing = db.scalar(
            select(Task).where(
                Task.owner_id == context.user.id,
                Task.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            if (
                existing.role_id != context.role.id
                or existing.device_id != context.device.id
                or existing.kind != request.kind
                or existing.payload != request.payload
                or existing.project_id != request.project_id
            ):
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "Idempotency key reused with different content",
                )
            response.status_code = status.HTTP_200_OK
            return existing
    if not terminal_allowed(context.role.policy):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Role terminal permission is disabled")
    try:
        policy = normalize_policy(context.role.policy)
    except RolePolicyError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"Role policy must be updated first: {exc}"
        ) from exc
    if request.project_id:
        project = db.get(Project, request.project_id)
        if project is None or project.owner_id != context.user.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
        binding = db.scalar(
            select(RoleProjectBinding).where(
                RoleProjectBinding.project_id == project.id,
                RoleProjectBinding.role_id == context.role.id,
            )
        )
        if binding is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Role is not bound to this project")
    policy = normalize_policy(context.role.policy)
    window_start = datetime.now(timezone.utc) - timedelta(hours=1)
    recent = db.scalar(
        select(func.count())
        .select_from(Task)
        .where(
            Task.role_id == context.role.id,
            Task.owner_id == context.user.id,
            Task.created_at >= window_start,
        )
    )
    if (recent or 0) >= policy["max_terminal_tasks_per_hour"]:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Role terminal task rate limit exceeded",
        )
    task = Task(
        owner_id=context.user.id,
        device_id=context.device.id,
        role_id=context.role.id,
        project_id=request.project_id,
        kind=request.kind,
        payload=request.payload,
        idempotency_key=idempotency_key,
    )
    db.add(task)
    record_workspace_audit(
        db,
        "role.task.dispatched",
        actor_type="role",
        actor_id=context.user.id,
        target_id=context.role.id,
        metadata={"kind": request.kind, "project": bool(request.project_id)},
    )
    db.commit()
    db.refresh(task)
    return task


@router.get("/{role_id}/usage")
def role_usage(
    role_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> dict:
    """Per-role task counters, recent tasks and audit trail for the owner."""
    role = owned_role(db, user, role_id)
    now = datetime.now(timezone.utc)
    base = select(func.count()).select_from(Task).where(
        Task.owner_id == user.id, Task.role_id == role.id
    )
    total = db.scalar(base) or 0
    last_24h = db.scalar(base.where(Task.created_at >= now - timedelta(hours=24))) or 0
    last_7d = db.scalar(base.where(Task.created_at >= now - timedelta(days=7))) or 0
    last_hour = db.scalar(base.where(Task.created_at >= now - timedelta(hours=1))) or 0
    by_status = {
        status: count
        for status, count in db.execute(
            select(Task.status, func.count())
            .where(Task.owner_id == user.id, Task.role_id == role.id)
            .group_by(Task.status)
        )
    }
    recent = list(
        db.scalars(
            select(Task)
            .where(Task.owner_id == user.id, Task.role_id == role.id)
            .order_by(Task.created_at.desc())
            .limit(10)
        )
    )
    events = list(
        db.scalars(
            select(LifecycleAudit)
            .where(LifecycleAudit.target_hash == hash_token(role.id))
            .order_by(LifecycleAudit.created_at.desc(), LifecycleAudit.id.desc())
            .limit(20)
        )
    )
    try:
        hourly_limit: int | None = int(normalize_policy(role.policy)["max_terminal_tasks_per_hour"])
        policy_valid = True
    except RolePolicyError:
        hourly_limit = None
        policy_valid = False
    return {
        "role_id": role.id,
        "active": bool(role.active),
        "policy_valid": policy_valid,
        "hourly_limit": hourly_limit,
        "tasks": {
            "total": total,
            "last_24h": last_24h,
            "last_7d": last_7d,
            "last_hour": last_hour,
            "by_status": by_status,
        },
        "recent_tasks": [
            {
                "id": task.id,
                "kind": task.kind,
                "status": task.status,
                "project_id": task.project_id,
                "device_id": task.device_id,
                "created_at": task.created_at.isoformat() if task.created_at else None,
                "completed_at": task.completed_at.isoformat() if task.completed_at else None,
                "has_result": task.result is not None,
                "error": (task.error or "")[:200] or None,
            }
            for task in recent
        ],
        "audit": [
            {
                "action": event.action,
                "actor_type": event.actor_type,
                "created_at": event.created_at.isoformat() if event.created_at else None,
                "metadata": event.metadata_json or {},
            }
            for event in events
        ],
    }


@role_task_router.get("/tasks/{task_id}", response_model=TaskOut)
def get_role_task(
    task_id: str,
    context: RoleContext = Depends(get_role_context),
    db: Session = Depends(get_db),
) -> Task:
    task = db.get(Task, task_id)
    if (
        task is None
        or task.owner_id != context.user.id
        or task.role_id != context.role.id
        or task.device_id != context.device.id
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    return task


@role_task_router.get("/role-runtime", response_model=DeviceRoleRuntimeOut)
def device_role_runtime(
    device: Device = Depends(get_current_device),
    db: Session = Depends(get_db),
) -> DeviceRoleRuntimeOut:
    if "dsh.run" not in (device.capabilities or []):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Device does not support dsh.run")
    role = db.scalar(
        select(Role).where(Role.owner_id == device.owner_id, Role.active.is_(True))
    )
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No active role")
    try:
        policy = normalize_policy(role.policy)
    except RolePolicyError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"Role policy must be updated first: {exc}"
        ) from exc
    return DeviceRoleRuntimeOut(
        role_id=role.id,
        name=role.name,
        card=role.card,
        policy=policy,
        actor=device.owner_id,
    )


@role_task_router.post("/token", response_model=RoleTerminalTokenOut)
def device_role_token(
    device: Device = Depends(get_current_device),
    db: Session = Depends(get_db),
) -> RoleTerminalTokenOut:
    if "dsh.run" not in (device.capabilities or []):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Device does not support dsh.run")
    role = db.scalar(
        select(Role).where(Role.owner_id == device.owner_id, Role.active.is_(True))
    )
    if role is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No active role")
    if not terminal_allowed(role.policy):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Role terminal permission is disabled")
    settings = get_settings()
    scopes = ["dsh.run"]
    return RoleTerminalTokenOut(
        access_token=create_role_terminal_token(
            role.id, device.owner_id, device.id, device.credential_version, scopes
        ),
        expires_in=settings.role_token_minutes * 60,
        role_id=role.id,
        device_id=device.id,
        scopes=scopes,
    )


@role_task_router.get("/devices", response_model=list[RoleDeviceOut])
def role_devices(
    context: RoleContext = Depends(get_role_context),
    db: Session = Depends(get_db),
) -> list[Device]:
    if not terminal_allowed(context.role.policy):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Role terminal permission is disabled")
    devices = list(
        db.scalars(
            select(Device).where(
                Device.owner_id == context.user.id,
                Device.revoked_at.is_(None),
                Device.shared.is_(False),
            ).order_by(Device.created_at)
        )
    )
    return [device for device in devices if "dsh.run" in (device.capabilities or [])]


@role_task_router.get("/tasks", response_model=list[TaskOut])
def role_tasks(
    context: RoleContext = Depends(get_role_context),
    db: Session = Depends(get_db),
) -> list[Task]:
    if not terminal_allowed(context.role.policy):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Role terminal permission is disabled")
    return list(
        db.scalars(
            select(Task)
            .where(
                Task.owner_id == context.user.id,
                Task.role_id == context.role.id,
                Task.device_id == context.device.id,
            )
            .order_by(Task.created_at.desc())
            .limit(100)
        )
    )


@role_task_router.get("/projects", response_model=list[RoleProjectOut])
def role_projects(
    context: RoleContext = Depends(get_role_context),
    db: Session = Depends(get_db),
) -> list[RoleProjectOut]:
    rows = db.execute(
        select(Project, RoleProjectBinding)
        .join(RoleProjectBinding, RoleProjectBinding.project_id == Project.id)
        .where(
            RoleProjectBinding.role_id == context.role.id,
            Project.owner_id == context.user.id,
        )
        .order_by(RoleProjectBinding.is_default.desc(), Project.created_at)
    ).all()
    return [
        RoleProjectOut(
            id=project.id,
            name=project.name,
            description=project.description,
            created_at=project.created_at,
            updated_at=project.updated_at,
            access=binding.access,
            is_default=binding.is_default,
        )
        for project, binding in rows
    ]


@role_task_router.post("/sessions", response_model=RoleSessionOut, status_code=status.HTTP_201_CREATED)
def register_role_session(
    body: RoleSessionSelfCreate,
    context: RoleContext = Depends(get_role_context),
    db: Session = Depends(get_db),
) -> RoleSession:
    project = db.get(Project, body.project_id)
    if project is None or project.owner_id != context.user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    binding = db.scalar(
        select(RoleProjectBinding).where(
            RoleProjectBinding.project_id == project.id,
            RoleProjectBinding.role_id == context.role.id,
        )
    )
    if binding is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Role is not bound to this project")
    session = RoleSession(
        owner_id=context.user.id,
        role_id=context.role.id,
        project_id=project.id,
        session_id=body.session_id,
        title=body.title,
    )
    db.add(session)
    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Session already registered") from exc
    db.refresh(session)
    return session
