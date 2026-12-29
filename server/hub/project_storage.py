"""Project workspace allocation and archive extraction.

Every project gets a hub-managed directory under the owner's workspace:

    <HUB_WORKSPACE_ROOT>/<username>/projects/<slug>-<project id prefix>/

The directory is created when the project is created, either as an empty
project with a README or seeded from an uploaded archive (zip / tar.*). All
archive entries are validated so they can never escape that directory.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import tarfile
import zipfile
from pathlib import Path

from hub.config import Settings
from hub.models import Project, User

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")

ARCHIVE_SUFFIXES = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")


class ProjectStorageError(RuntimeError):
    """Base error for project filesystem operations."""


class ProjectPathError(ProjectStorageError):
    """A requested path is outside the project directory or malformed."""


class ArchiveError(ProjectStorageError):
    """An uploaded archive is invalid, unsupported, or unsafe."""


def _secure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def user_workspace_root(settings: Settings, user: User) -> Path:
    value = (settings.workspace_root or "").strip()
    if not value:
        raise ProjectStorageError("HUB_WORKSPACE_ROOT is not configured")
    if not USERNAME_RE.fullmatch(user.username):
        raise ProjectStorageError("Username cannot be mapped to a workspace directory")
    root = Path(value).expanduser().resolve()
    user_root = (root / user.username).resolve()
    if user_root.parent != root:
        raise ProjectStorageError("Workspace path escapes its configured root")
    return user_root


def project_slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")[:40].strip("-")
    return slug or "project"


def allocate_project_directory(
    settings: Settings, user: User, project_id: str, name: str
) -> Path:
    user_root = user_workspace_root(settings, user)
    projects_root = user_root / "projects"
    candidate = projects_root / f"{project_slug(name)}-{project_id[:8]}"
    resolved_parent = candidate.parent.resolve(strict=False)
    if resolved_parent != projects_root.resolve(strict=False):
        raise ProjectStorageError("Project path escapes the user workspace")
    return candidate


def _write_readme(directory: Path, name: str, description: str) -> None:
    body = [f"# {name}", ""]
    if description.strip():
        body.extend([description.strip(), ""])
    body.append("_该项目由 SicFAN 自动初始化。_")
    (directory / "README.md").write_text("\n".join(body) + "\n", encoding="utf-8")


def prepare_project_directory(
    settings: Settings,
    user: User,
    project_id: str,
    name: str,
    description: str,
    *,
    archive_bytes: bytes | None = None,
    archive_name: str | None = None,
) -> Path:
    """Create the managed directory for a new project and return its path.

    With an archive the contents are extracted into a staging directory first
    and moved into place atomically, so a bad archive leaves no partial files.
    """
    final = allocate_project_directory(settings, user, project_id, name)
    projects_root = final.parent
    _secure_dir(user_workspace_root(settings, user))
    _secure_dir(projects_root)
    if final.exists():
        raise ProjectStorageError("Project directory already exists")
    staging = projects_root / f".staging-{project_id}"
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    _secure_dir(staging)
    try:
        if archive_bytes is not None:
            extract_archive(
                archive_bytes,
                archive_name or "",
                staging,
                max_bytes=int(settings.project_archive_max_bytes),
                max_total_bytes=int(settings.project_extract_max_bytes),
                max_files=int(settings.project_extract_max_files),
            )
            if not any(staging.iterdir()):
                _write_readme(staging, name, description)
        else:
            _write_readme(staging, name, description)
        staging.rename(final)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return final


def project_root(
    settings: Settings, user: User, project: Project, *, create: bool = False
) -> Path:
    """Return the project's managed directory, refusing legacy paths outside it."""
    raw = (project.workspace_path or "").strip()
    if not raw:
        raise ProjectPathError("项目尚未分配工作目录")
    user_root = user_workspace_root(settings, user)
    root = Path(raw).expanduser().resolve(strict=False)
    if root == user_root or user_root not in root.parents:
        raise ProjectPathError("项目目录不在当前用户工作区内，无法进行文件操作")
    if not root.exists():
        if create:
            _secure_dir(root)
        else:
            raise ProjectPathError("项目目录不存在")
    elif not root.is_dir():
        raise ProjectPathError("项目目录不可用")
    return root


def _relative_parts(value: str) -> list[str]:
    """Validate a user-supplied relative path and split it into segments."""
    text = (value or "").strip().replace("\\", "/")
    if "\x00" in text:
        raise ProjectPathError("路径包含非法字符")
    if text.startswith("/") or _DRIVE_RE.match(text):
        raise ProjectPathError("请使用项目内的相对路径")
    parts: list[str] = []
    for segment in text.split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            raise ProjectPathError("路径不能包含 ..")
        parts.append(segment)
    return parts


def resolve_project_path(root: Path, relative: str = "") -> tuple[Path, str]:
    """Resolve a relative path inside *root* and return (absolute, normalized)."""
    root = root.resolve()
    parts = _relative_parts(relative)
    candidate = root.joinpath(*parts) if parts else root
    resolved = candidate.resolve(strict=False)
    if resolved != root and root not in resolved.parents:
        raise ProjectPathError("路径超出项目目录范围")
    normalized = "" if resolved == root else resolved.relative_to(root).as_posix()
    return resolved, normalized


def validate_entry_name(name: str) -> str:
    value = (name or "").strip()
    if not value or value in {".", ".."}:
        raise ProjectPathError("文件名无效")
    if "/" in value or "\\" in value or "\x00" in value or any(ord(ch) < 32 for ch in value):
        raise ProjectPathError("文件名包含非法字符")
    if len(value.encode("utf-8")) > 255:
        raise ProjectPathError("文件名过长")
    return value


def _validate_archive_member(name: str) -> str:
    text = (name or "").replace("\\", "/")
    if "\x00" in text:
        raise ArchiveError("压缩包内含非法文件名")
    if text.startswith("/") or _DRIVE_RE.match(text):
        raise ArchiveError("压缩包包含绝对路径或盘符，已拒绝")
    parts: list[str] = []
    for segment in text.split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            raise ArchiveError("压缩包包含 .. 路径，已拒绝")
        parts.append(segment)
    if not parts:
        return ""
    return "/".join(parts)


def _copy_limited(source, destination: Path, budget: list[int]) -> int:
    written = 0
    with destination.open("wb") as target:
        while True:
            chunk = source.read(64 * 1024)
            if not chunk:
                break
            written += len(chunk)
            budget[0] += len(chunk)
            if budget[0] > budget[1]:
                raise ArchiveError("压缩包解压后的体积超过限制")
            target.write(chunk)
    return written


def _safe_target(base: Path, member_rel: str) -> Path:
    candidate = (base / member_rel).resolve(strict=False)
    base_resolved = base.resolve()
    if candidate != base_resolved and base_resolved not in candidate.parents:
        raise ArchiveError("压缩包条目超出目标目录")
    return candidate


def _zip_member_name(info: zipfile.ZipInfo) -> str:
    raw = info.filename
    # Zips created on Chinese Windows often store GBK names without the UTF-8
    # flag; zipfile decodes those bytes as cp437, so try the GBK roundtrip.
    if not (info.flag_bits & 0x800):
        try:
            raw = raw.encode("cp437").decode("gbk")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return raw


def _extract_zip(data: bytes, target: Path, max_files: int, max_total: int) -> int:
    budget = [0, max_total]
    files = 0
    entries = 0
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ArchiveError("不是有效的 zip 压缩包") from exc
    with archive:
        for info in archive.infolist():
            name = _zip_member_name(info)
            rel = _validate_archive_member(name)
            if not rel:
                continue
            entries += 1
            if entries > max_files:
                raise ArchiveError("压缩包内的条目数量超过限制")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise ArchiveError("压缩包包含符号链接，已拒绝")
            destination = _safe_target(target, rel)
            if info.is_dir() or name.endswith("/"):
                destination.mkdir(parents=True, exist_ok=True)
                continue
            files += 1
            destination.parent.mkdir(parents=True, exist_ok=True)
            try:
                with archive.open(info, "r") as source:
                    _copy_limited(source, destination, budget)
            except (zipfile.BadZipFile, RuntimeError, OSError) as exc:
                raise ArchiveError(f"解压失败：{rel}") from exc
    return files


def _extract_tar(data: bytes, target: Path, max_files: int, max_total: int) -> int:
    budget = [0, max_total]
    files = 0
    entries = 0
    try:
        archive = tarfile.open(fileobj=io.BytesIO(data), mode="r:*")
    except tarfile.TarError as exc:
        raise ArchiveError("不是有效的 tar 压缩包") from exc
    with archive:
        for member in archive:
            rel = _validate_archive_member(member.name)
            if not rel:
                continue
            if member.issym() or member.islnk():
                raise ArchiveError("压缩包包含符号链接或硬链接，已拒绝")
            entries += 1
            if entries > max_files:
                raise ArchiveError("压缩包内的条目数量超过限制")
            if member.isdir():
                _safe_target(target, rel).mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                raise ArchiveError("压缩包包含不支持的条目类型")
            files += 1
            if member.size > max_total:
                raise ArchiveError("压缩包解压后的体积超过限制")
            destination = _safe_target(target, rel)
            destination.parent.mkdir(parents=True, exist_ok=True)
            try:
                source = archive.extractfile(member)
            except tarfile.TarError as exc:
                raise ArchiveError(f"解压失败：{rel}") from exc
            if source is None:
                raise ArchiveError(f"解压失败：{rel}")
            with source:
                _copy_limited(source, destination, budget)
    return files


def extract_archive(
    data: bytes,
    filename: str,
    target: Path,
    *,
    max_bytes: int,
    max_total_bytes: int,
    max_files: int,
) -> int:
    name = (filename or "").strip().lower()
    suffix = next((suffix for suffix in ARCHIVE_SUFFIXES if name.endswith(suffix)), None)
    if suffix is None:
        raise ArchiveError(
            "仅支持 zip、tar、tar.gz、tgz、tar.bz2、tar.xz 压缩包"
        )
    if len(data) == 0:
        raise ArchiveError("压缩包为空")
    if len(data) > max_bytes:
        raise ArchiveError("压缩包超过大小限制")
    if suffix == ".zip":
        return _extract_zip(data, target, max_files, max_total_bytes)
    return _extract_tar(data, target, max_files, max_total_bytes)


def remove_project_directory(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
