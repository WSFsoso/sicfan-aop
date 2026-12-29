"""Project file browser API."""

from __future__ import annotations

import mimetypes
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from hub.config import Settings, get_settings
from hub.database import get_db
from hub.dependencies import get_active_user
from hub.models import Project, User
from hub.project_storage import (
    ProjectPathError,
    ProjectStorageError,
    project_root,
    resolve_project_path,
    validate_entry_name,
)
from hub.projects import owned_project
from hub.schemas import (
    ProjectFileEntry,
    ProjectFileListing,
    ProjectFileMove,
    ProjectFolderCreate,
)

router = APIRouter(prefix="/api/v1/projects", tags=["project-files"])

MAX_LIST_ENTRIES = 2000


def _root_for(
    db: Session, user: User, project_id: str
) -> tuple[Project, Path, Settings]:
    project = owned_project(db, user, project_id)
    settings = get_settings()
    try:
        root = project_root(settings, user, project)
    except ProjectStorageError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return project, root, settings


def _resolve(root: Path, relative: str) -> tuple[Path, str]:
    try:
        return resolve_project_path(root, relative)
    except ProjectPathError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


def _entry(path: Path, root: Path, relative: str | None = None) -> ProjectFileEntry:
    stat = path.stat()
    rel = relative if relative is not None else path.relative_to(root).as_posix()
    is_dir = path.is_dir()
    return ProjectFileEntry(
        name=path.name,
        path=rel,
        kind="dir" if is_dir else "file",
        size=0 if is_dir else stat.st_size,
        modified_at=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc),
    )


@router.get("/{project_id}/files", response_model=ProjectFileListing)
def list_project_files(
    project_id: str,
    path: str = "",
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> ProjectFileListing:
    _project, root, _settings = _root_for(db, user, project_id)
    target, current = _resolve(root, path)
    if not target.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "目录不存在")
    if not target.is_dir():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "目标不是目录")
    entries: list[ProjectFileEntry] = []
    truncated = False
    for child in sorted(target.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower())):
        if child.is_symlink():
            continue
        try:
            entries.append(_entry(child, root))
        except OSError:
            continue
        if len(entries) >= MAX_LIST_ENTRIES:
            truncated = True
            break
    return ProjectFileListing(path=current, entries=entries, truncated=truncated)


@router.get("/{project_id}/files/download")
def download_project_file(
    project_id: str,
    path: str = Query(..., min_length=1, max_length=1024),
    inline: bool = False,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> FileResponse:
    _project, root, _settings = _root_for(db, user, project_id)
    target, rel = _resolve(root, path)
    if not rel:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "不能下载项目根目录")
    if not target.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "文件不存在")
    if target.is_dir():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "目标是目录，不能下载")
    media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return FileResponse(
        target,
        media_type=media_type,
        filename=target.name,
        content_disposition_type="inline" if inline else "attachment",
        headers={"Cache-Control": "no-store"},
    )


@router.post(
    "/{project_id}/files/upload",
    response_model=ProjectFileEntry,
    status_code=status.HTTP_201_CREATED,
)
async def upload_project_file(
    project_id: str,
    request: Request,
    dir: str = "",
    name: str = Query(..., min_length=1, max_length=255),
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> ProjectFileEntry:
    _project, root, settings = _root_for(db, user, project_id)
    try:
        clean_name = validate_entry_name(name)
    except ProjectPathError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    target_dir, dir_rel = _resolve(root, dir)
    if target_dir.exists() and not target_dir.is_dir():
        raise HTTPException(status.HTTP_409_CONFLICT, "目标路径不是目录")
    data = await request.body()
    limit = int(settings.project_file_max_bytes)
    if len(data) > limit:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"文件超过大小限制（{limit // (1024 * 1024)} MB）",
        )
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "无法创建目标目录") from exc
    destination = target_dir / clean_name
    if destination.exists() and destination.is_dir():
        raise HTTPException(status.HTTP_409_CONFLICT, "同名目录已存在")
    temporary = target_dir / f".upload-{uuid.uuid4().hex}.tmp"
    try:
        temporary.write_bytes(data)
        os.replace(temporary, destination)
    except OSError as exc:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "保存文件失败") from exc
    finally:
        try:
            if temporary.exists():
                temporary.unlink()
        except OSError:
            pass
    rel = f"{dir_rel}/{clean_name}" if dir_rel else clean_name
    return _entry(destination, root, rel)


@router.post(
    "/{project_id}/files/folder",
    response_model=ProjectFileEntry,
    status_code=status.HTTP_201_CREATED,
)
def create_project_folder(
    project_id: str,
    body: ProjectFolderCreate,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> ProjectFileEntry:
    _project, root, _settings = _root_for(db, user, project_id)
    target, rel = _resolve(root, body.path)
    if not rel:
        raise HTTPException(status.HTTP_409_CONFLICT, "目录已存在")
    if target.exists():
        raise HTTPException(status.HTTP_409_CONFLICT, "同名文件或目录已存在")
    try:
        target.mkdir(parents=True)
    except OSError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "无法创建目录") from exc
    return _entry(target, root, rel)


@router.post("/{project_id}/files/move", response_model=ProjectFileEntry)
def move_project_file(
    project_id: str,
    body: ProjectFileMove,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> ProjectFileEntry:
    _project, root, _settings = _root_for(db, user, project_id)
    source, source_rel = _resolve(root, body.path)
    destination, destination_rel = _resolve(root, body.destination)
    if not source_rel:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "不能移动项目根目录")
    if not destination_rel:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "目标路径无效")
    if not source.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "源文件或目录不存在")
    if destination.exists():
        raise HTTPException(status.HTTP_409_CONFLICT, "目标已存在")
    if source.is_dir() and (destination == source or source in destination.parents):
        raise HTTPException(status.HTTP_409_CONFLICT, "不能把目录移动到自身内部")
    if not destination.parent.is_dir():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "目标上级目录不存在")
    try:
        source.rename(destination)
    except OSError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "移动失败") from exc
    return _entry(destination, root, destination_rel)


@router.delete("/{project_id}/files", status_code=status.HTTP_204_NO_CONTENT)
def delete_project_file(
    project_id: str,
    path: str = Query(..., min_length=1, max_length=1024),
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> None:
    _project, root, _settings = _root_for(db, user, project_id)
    target, rel = _resolve(root, path)
    if not rel:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "不能删除项目根目录")
    if not target.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "文件或目录不存在")
    try:
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
    except OSError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "删除失败") from exc
