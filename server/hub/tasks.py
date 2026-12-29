import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from hub.cards import safe_task_card
from hub.config import get_settings
from hub.connections import device_connections
from hub.conversations import conversation_for_user
from hub.database import get_db
from hub.dependencies import get_active_user, get_current_device, get_current_user
from hub.events import audience_for_conversation, record_event
from hub.models import Conversation, Device, Message, Project, Task, User, utcnow
from hub.privacy import audit_admin_content_denied
from hub.project_storage import (
    ProjectStorageError,
    project_root,
    resolve_project_path,
    validate_entry_name,
)
from hub.schemas import ProjectFileEntry, TaskCreate, TaskOut, TaskResult

router = APIRouter(prefix="/api/v1", tags=["tasks"])

SHELL_EXEC_KIND = "shell.exec"
SHELL_EXEC_PAYLOAD_KEYS = frozenset(
    {"command", "cwd", "timeout_seconds", "output_files"}
)
MAX_SHELL_COMMAND_CHARS = 20_000
MAX_SHELL_TIMEOUT_SECONDS = 3600
MAX_SHELL_OUTPUT_FILES = 20
MAX_RELATIVE_PATH_CHARS = 512
_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")


def _shell_relative_path(
    value: object, field: str, *, allow_empty: bool = False
) -> None:
    if not isinstance(value, str):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{field} must be a string")
    text = value.strip()
    if len(text) > MAX_RELATIVE_PATH_CHARS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{field} is too long")
    if not text:
        if allow_empty:
            return
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{field} must not be empty")
    if "\x00" in text or any(ord(ch) < 32 for ch in text):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"{field} contains invalid characters"
        )
    normalized = text.replace("\\", "/")
    if normalized.startswith("/") or _DRIVE_PREFIX.match(normalized):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"{field} must be a relative path"
        )
    if any(segment == ".." for segment in normalized.split("/")):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"{field} must not contain '..'"
        )


def validate_shell_exec_payload(payload: dict) -> None:
    """Validate the hub-side contract for terminal-executed shell tasks.

    The hub never runs the command itself; it only records the normalized
    request and queues it for a bound terminal with the shell.exec capability.
    """
    unknown = sorted(set(payload) - SHELL_EXEC_PAYLOAD_KEYS)
    if unknown:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Unsupported shell.exec payload fields: {', '.join(unknown)}",
        )
    command = payload.get("command")
    if not isinstance(command, str) or not command.strip():
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "shell.exec payload.command must contain 1–20000 characters",
        )
    if len(command) > MAX_SHELL_COMMAND_CHARS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "shell.exec payload.command is too long",
        )
    if "cwd" in payload:
        _shell_relative_path(payload["cwd"], "payload.cwd", allow_empty=True)
    if "timeout_seconds" in payload:
        timeout = payload["timeout_seconds"]
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "shell.exec payload.timeout_seconds must be a number",
            )
        if not 1 <= timeout <= MAX_SHELL_TIMEOUT_SECONDS:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "shell.exec payload.timeout_seconds must be between 1 and 3600",
            )
    if "output_files" in payload:
        files = payload["output_files"]
        if not isinstance(files, list) or len(files) > MAX_SHELL_OUTPUT_FILES:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "shell.exec payload.output_files must be a list of at most 20 paths",
            )
        for item in files:
            _shell_relative_path(item, "payload.output_files[]")


def _artifact_entry(path: Path, root: Path) -> ProjectFileEntry:
    stat = path.stat()
    return ProjectFileEntry(
        name=path.name,
        path=path.relative_to(root).as_posix(),
        kind="file",
        size=stat.st_size,
        modified_at=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc),
    )


@router.post("/tasks", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
async def create_task(
    request: TaskCreate,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=100),
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Task:
    if idempotency_key:
        existing = db.scalar(
            select(Task).where(Task.owner_id == user.id, Task.idempotency_key == idempotency_key)
        )
        if existing is not None:
            if (
                existing.device_id != request.device_id
                or existing.conversation_id != request.conversation_id
                or existing.kind != request.kind
                or existing.payload != request.payload
                or existing.project_id != request.project_id
            ):
                raise HTTPException(status.HTTP_409_CONFLICT, "Idempotency key reused with different content")
            response.status_code = status.HTTP_200_OK
            return existing
    device = db.get(Device, request.device_id)
    if (
        device is None
        or (device.owner_id != user.id and not device.shared)
        or device.revoked_at is not None
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Device not found")
    if request.kind not in device.capabilities:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Device lacks this capability")
    if request.kind == SHELL_EXEC_KIND:
        validate_shell_exec_payload(request.payload)
    if request.conversation_id is not None:
        conversation_for_user(db, request.conversation_id, user, operation="task")
    if request.project_id is not None:
        project = db.get(Project, request.project_id)
        if project is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
        if project.owner_id != user.id:
            audit_admin_content_denied(
                db, user, resource="project", resource_id=project.id, operation="task"
            )
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    task = Task(
        owner_id=user.id,
        device_id=device.id,
        conversation_id=request.conversation_id,
        project_id=request.project_id,
        kind=request.kind,
        payload=request.payload,
        idempotency_key=idempotency_key,
    )
    db.add(task)
    try:
        db.flush()
        record_event(db, {user.id}, "task.created", {"task_id": task.id, "status": task.status})
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Duplicate idempotency key") from exc
    db.refresh(task)
    await device_connections.send_task(
        device.id,
        {"type": "task.created", "task": TaskOut.model_validate(task).model_dump(mode="json")},
    )
    return task


@router.get("/tasks", response_model=list[TaskOut])
def list_tasks(
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> list[Task]:
    return list(
        db.scalars(select(Task).where(Task.owner_id == user.id).order_by(Task.created_at.desc()).limit(200))
    )


@router.get("/tasks/{task_id}", response_model=TaskOut)
def get_task(
    task_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Task:
    task = db.get(Task, task_id)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    if task.owner_id != user.id:
        audit_admin_content_denied(
            db, user, resource="task", resource_id=task.id, operation="read"
        )
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    return task


@router.post("/tasks/{task_id}/cancel", response_model=TaskOut)
def cancel_task(
    task_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> Task:
    task = db.get(Task, task_id)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    if task.owner_id != user.id:
        audit_admin_content_denied(
            db, user, resource="task", resource_id=task.id, operation="cancel"
        )
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    if task.status != "queued":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only queued tasks can be canceled")
    canceled = db.execute(
        update(Task)
        .where(Task.id == task.id, Task.owner_id == user.id, Task.status == "queued")
        .values(status="canceled", completed_at=utcnow(), updated_at=utcnow())
    )
    if canceled.rowcount != 1:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Only queued tasks can be canceled")
    record_event(db, {user.id}, "task.updated", {"task_id": task.id, "status": "canceled"})
    db.commit()
    safe_task_card(db, task.id, "canceled")
    db.refresh(task)
    return task


def device_task(db: Session, task_id: str, device: Device) -> Task:
    task = db.get(Task, task_id)
    if task is None or task.device_id != device.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    return task


@router.post("/device/tasks/{task_id}/ack", response_model=TaskOut)
def acknowledge_task(
    task_id: str,
    device: Device = Depends(get_current_device),
    db: Session = Depends(get_db),
) -> Task:
    task = device_task(db, task_id, device)
    if task.status in {"running", "succeeded"}:
        return task
    if task.status != "queued":
        raise HTTPException(status.HTTP_409_CONFLICT, "Task is not queued")
    claimed = db.execute(
        update(Task)
        .where(Task.id == task.id, Task.device_id == device.id, Task.status == "queued")
        .values(status="running", updated_at=utcnow())
    )
    if claimed.rowcount == 1:
        db.commit()
        db.refresh(task)
        return task
    db.rollback()
    current = db.get(Task, task_id)
    if current is not None and current.status in {"running", "succeeded"}:
        return current
    raise HTTPException(status.HTTP_409_CONFLICT, "Task is not queued")


@router.post("/device/tasks/{task_id}/result", response_model=TaskOut)
def complete_task(
    task_id: str,
    request: TaskResult,
    device: Device = Depends(get_current_device),
    db: Session = Depends(get_db),
) -> Task:
    task = device_task(db, task_id, device)
    terminal = {"succeeded", "failed", "canceled"}
    if task.status in terminal:
        if (
            task.status == request.status
            and task.result == request.result
            and task.error == request.error
        ):
            return task
        raise HTTPException(status.HTTP_409_CONFLICT, "Task is already complete")
    if task.status not in {"queued", "running"}:
        raise HTTPException(status.HTTP_409_CONFLICT, "Task is already complete")
    if request.status == "failed" and request.message is not None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Failed tasks cannot append a message")

    completed = db.execute(
        update(Task)
        .where(Task.id == task.id, Task.device_id == device.id, Task.status.in_(("queued", "running")))
        .values(
            status=request.status,
            result=request.result,
            error=request.error,
            completed_at=utcnow(),
            updated_at=utcnow(),
        )
    )
    if completed.rowcount == 0:
        db.rollback()
        current = db.get(Task, task_id)
        if (
            current is not None
            and current.status == request.status
            and current.result == request.result
            and current.error == request.error
        ):
            return current
        raise HTTPException(status.HTTP_409_CONFLICT, "Task is already complete")
    db.commit()
    db.refresh(task)

    audience = {task.owner_id}
    message_id = None
    if request.status == "succeeded" and request.message and task.conversation_id:
        conversation = db.get(Conversation, task.conversation_id)
        if conversation is not None and (
            conversation.shared or conversation.owner_id == task.owner_id
        ):
            message = Message(
                conversation_id=conversation.id,
                author_id=None,
                role="assistant",
                content=request.message,
                extra={"source": "device", "task_id": task.id, "device_id": device.id},
            )
            conversation.updated_at = utcnow()
            db.add(message)
            db.flush()
            message_id = message.id
            conversation_audience = audience_for_conversation(
                db, conversation.owner_id, conversation.shared
            )
            record_event(db, conversation_audience, "message.created", {
                "message_id": message.id,
                "conversation_id": conversation.id,
                "role": "assistant",
                "source": "device",
                "task_id": task.id,
                "device_id": device.id,
            })
            audience = audience | conversation_audience
    record_event(db, audience, "task.updated", {
        "task_id": task.id,
        "status": task.status,
        "message_id": message_id,
    })
    db.commit()
    safe_task_card(db, task.id, task.status)
    db.refresh(task)
    return task


@router.post(
    "/device/tasks/{task_id}/artifacts",
    response_model=ProjectFileEntry,
    status_code=status.HTTP_201_CREATED,
)
async def upload_task_artifact(
    task_id: str,
    request: Request,
    name: str = Query(..., min_length=1, max_length=255),
    device: Device = Depends(get_current_device),
    db: Session = Depends(get_db),
) -> ProjectFileEntry:
    """Store a file produced by a bound terminal for the task's project.

    The terminal uploads raw bytes for each declared output file; the hub only
    validates ownership and writes the artifact under artifacts/<task_id>/.
    """
    task = device_task(db, task_id, device)
    if task.kind != SHELL_EXEC_KIND:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Artifacts are only accepted for shell.exec tasks"
        )
    if task.status not in {"queued", "running"}:
        raise HTTPException(status.HTTP_409_CONFLICT, "Task is already complete")
    if not task.project_id:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Task is not linked to a project"
        )
    project = db.get(Project, task.project_id)
    owner = db.get(User, task.owner_id)
    if project is None or owner is None or project.owner_id != task.owner_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found")
    settings = get_settings()
    try:
        clean_name = validate_entry_name(name)
        root = project_root(settings, owner, project)
        target, rel = resolve_project_path(
            root, f"artifacts/{task.id}/{clean_name}"
        )
    except ProjectStorageError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    data = await request.body()
    limit = int(settings.project_file_max_bytes)
    if len(data) > limit:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"Artifact exceeds the size limit ({limit // (1024 * 1024)} MB)",
        )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "无法创建产出目录") from exc
    temporary = target.parent / f".artifact-{uuid.uuid4().hex}.tmp"
    try:
        temporary.write_bytes(data)
        os.replace(temporary, target)
    except OSError as exc:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "保存产出文件失败") from exc
    finally:
        try:
            if temporary.exists():
                temporary.unlink()
        except OSError:
            pass
    entry = _artifact_entry(target, root)
    record_event(
        db,
        {task.owner_id},
        "task.artifact",
        {"task_id": task.id, "path": rel or entry.path, "size": entry.size},
    )
    db.commit()
    return entry


