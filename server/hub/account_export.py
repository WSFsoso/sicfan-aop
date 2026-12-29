from __future__ import annotations

import json
import os
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from hub.config import Settings
from hub.models import Conversation, Device, Event, Message, Task, User


class ExportTooLarge(RuntimeError):
    pass


SECRET_NAMES = {".credentials.yaml", ".env"}
SECRET_PREFIXES = (".env.", ".credentials.")
SKIP_DIRECTORIES = {".cache", ".npm", "node_modules", ".pnpm-store", "__pycache__"}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _write_json(
    archive: zipfile.ZipFile,
    name: str,
    value: Any,
    max_bytes: int,
    used: list[int],
) -> None:
    payload = json.dumps(value, ensure_ascii=False, indent=2, default=str).encode("utf-8")
    if used[0] + len(payload) > max_bytes:
        raise ExportTooLarge("Export exceeds the configured size limit")
    archive.writestr(name, payload)
    used[0] += len(payload)


def _safe_root(value: str, username: str) -> Path | None:
    if not value.strip():
        return None
    root = (Path(value).expanduser().resolve() / username).resolve()
    if root.parent != Path(value).expanduser().resolve():
        raise ValueError("Invalid user data root")
    return root if root.is_dir() else None


def _add_tree(
    archive: zipfile.ZipFile,
    root: Path,
    prefix: str,
    max_bytes: int,
    used: list[int],
) -> int:
    added = 0
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(name for name in dirnames if name not in SKIP_DIRECTORIES)
        current = Path(directory)
        for filename in sorted(filenames):
            source = current / filename
            if source.is_symlink() or not source.is_file():
                continue
            if filename in SECRET_NAMES or filename.startswith(SECRET_PREFIXES):
                continue
            try:
                relative = source.relative_to(root)
            except ValueError:
                continue
            if ".." in relative.parts:
                continue
            size = source.stat().st_size
            if used[0] + size > max_bytes:
                raise ExportTooLarge("Export exceeds the configured size limit")
            archive.write(source, f"{prefix}/{relative.as_posix()}")
            used[0] += size
            added += 1
    return added


def build_user_export(db: Session, user: User, settings: Settings) -> BinaryIO:
    buffer = tempfile.TemporaryFile()
    used = [0]
    try:
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            conversation_visibility = Conversation.owner_id == user.id
            if user.role != "admin":
                conversation_visibility = or_(
                    conversation_visibility, Conversation.shared.is_(True)
                )
            conversations = list(
                db.scalars(
                    select(Conversation)
                    .where(conversation_visibility)
                    .order_by(Conversation.updated_at.desc())
                )
            )
            conversation_payload = []
            for conversation in conversations:
                if conversation.owner_id == user.id:
                    messages = list(
                        db.scalars(
                            select(Message)
                            .where(Message.conversation_id == conversation.id)
                            .order_by(Message.created_at, Message.id)
                        )
                    )
                else:
                    messages = list(
                        db.scalars(
                            select(Message)
                            .where(
                                Message.conversation_id == conversation.id,
                                Message.author_id == user.id,
                            )
                            .order_by(Message.created_at, Message.id)
                        )
                    )
                conversation_payload.append(
                    {
                        "id": conversation.id,
                        "title": conversation.title,
                        "shared": conversation.shared,
                        "owned_by_me": conversation.owner_id == user.id,
                        "summary": conversation.summary if conversation.owner_id == user.id else "",
                        "created_at": _iso(conversation.created_at),
                        "updated_at": _iso(conversation.updated_at),
                        "messages": [
                            {
                                "id": message.id,
                                "role": message.role,
                                "content": message.content,
                                "metadata": message.extra,
                                "created_at": _iso(message.created_at),
                            }
                            for message in messages
                        ],
                    }
                )

            tasks = list(
                db.scalars(
                    select(Task)
                    .where(Task.owner_id == user.id)
                    .order_by(Task.created_at)
                )
            )
            devices = list(
                db.scalars(select(Device).where(Device.owner_id == user.id).order_by(Device.created_at))
            )
            events = list(
                db.scalars(
                    select(Event).where(Event.user_id == user.id).order_by(Event.id).limit(10_000)
                )
            )

            _write_json(
                archive,
                "account/profile.json",
                {
                    "id": user.id,
                    "username": user.username,
                    "display_name": user.display_name,
                    "email": user.email,
                    "role": user.role,
                    "is_active": user.is_active,
                    "created_at": _iso(user.created_at),
                },
                settings.export_max_bytes,
                used,
            )
            _write_json(
                archive,
                "account/conversations.json",
                conversation_payload,
                settings.export_max_bytes,
                used,
            )
            _write_json(
                archive,
                "account/tasks.json",
                [
                    {
                        "id": task.id,
                        "device_id": task.device_id,
                        "conversation_id": task.conversation_id,
                        "kind": task.kind,
                        "payload": task.payload,
                        "status": task.status,
                        "result": task.result,
                        "error": task.error,
                        "created_at": _iso(task.created_at),
                        "completed_at": _iso(task.completed_at),
                    }
                    for task in tasks
                ],
                settings.export_max_bytes,
                used,
            )
            _write_json(
                archive,
                "account/devices.json",
                [
                    {
                        "id": device.id,
                        "name": device.name,
                        "platform": device.platform,
                        "capabilities": device.capabilities,
                        "shared": device.shared,
                        "created_at": _iso(device.created_at),
                    }
                    for device in devices
                ],
                settings.export_max_bytes,
                used,
            )
            _write_json(
                archive,
                "account/events.json",
                [
                    {
                        "id": event.id,
                        "type": event.type,
                        "data": event.data,
                        "created_at": _iso(event.created_at),
                    }
                    for event in events
                ],
                settings.export_max_bytes,
                used,
            )

            dsh_home = _safe_root(settings.dsh_home_root, user.username)
            workspace = _safe_root(settings.workspace_root, user.username)
            counts = {"dsh_home_files": 0, "workspace_files": 0}
            if dsh_home is not None:
                counts["dsh_home_files"] = _add_tree(
                    archive, dsh_home, "dsh-home", settings.export_max_bytes, used
                )
            if workspace is not None:
                counts["workspace_files"] = _add_tree(
                    archive, workspace, "workspace", settings.export_max_bytes, used
                )

            _write_json(
                archive,
                "manifest.json",
                {
                    "format": "aop-user-export-v1",
                    "generated_at": datetime.now().astimezone().isoformat(),
                    "user_id": user.id,
                    "username": user.username,
                    "included": [
                        "profile",
                        "owned/shared conversation metadata",
                        "messages authored by this user",
                        "owned tasks and devices",
                        "owned events",
                        "DSH_HOME files",
                        "workspace files",
                    ],
                    "excluded": [
                        "password hashes",
                        "access/refresh tokens",
                        "device keys",
                        "DSH .credentials.yaml and .env secrets",
                        "other users' private content and credentials",
                        "system configuration",
                    ],
                    "shared_conversation_note": "For shared conversations not owned by the user, only messages authored by this user are included.",
                    "file_counts": counts,
                    "total_uncompressed_bytes": used[0],
                },
                settings.export_max_bytes,
                used,
            )
        buffer.seek(0)
        return buffer
    except Exception:
        buffer.close()
        raise
