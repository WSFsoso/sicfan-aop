"""Consistent AOP backups: SQLite snapshots and encrypted full bundles.

Full bundle layout (tar.gz before optional encryption):
  manifest.json                 format, versions, hashes, tree stats, env key names
  db/hub.db                     SQLite online backup
  dsh_home/...                  copy of HUB_DSH_HOME_ROOT
  workspace/...                 copy of HUB_WORKSPACE_ROOT
  config/environment.json       HUB_* / DEEPSEEK_API_KEY values from process env
  config/aop.env                optional --env-file copy

Use ``aop backup --full --encrypt`` for production. Restore always extracts to
an empty staging directory so operators can inspect before swapping live data.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from hub import __version__
from hub.backup_crypto import BackupCryptoError, decrypt_file, encrypt_file, rotate_file
from hub.config import Settings

BACKUP_FORMAT = "aop-full-backup-v1"
ENV_PREFIXES = ("HUB_",)
ENV_EXACT = {"DEEPSEEK_API_KEY"}


class BackupError(RuntimeError):
    pass


def _sqlite_path(settings: Settings) -> Path:
    database_url = settings.database_url
    if not database_url.startswith("sqlite:///") or database_url == "sqlite:///:memory:":
        raise BackupError("Backup currently supports file-backed SQLite only")
    source = Path(database_url.removeprefix("sqlite:///"))
    if not source.is_file():
        raise BackupError(f"SQLite database not found: {source}")
    return source


def _backup_key(settings: Settings) -> str:
    configured = settings.backup_encryption_key
    if configured is None:
        raise BackupError("HUB_BACKUP_ENCRYPTION_KEY is not configured")
    return configured.get_secret_value()


def check_output_path(output: Path, *, force: bool) -> None:
    if output.exists() and not force:
        raise BackupError("Output already exists; choose another path or use --force")
    output.parent.mkdir(parents=True, exist_ok=True)


def _snapshot_sqlite(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    source_db = sqlite3.connect(source)
    output_db = sqlite3.connect(destination)
    try:
        source_db.backup(output_db)
    finally:
        output_db.close()
        source_db.close()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _alembic_revision(database: Path) -> str | None:
    connection = sqlite3.connect(database)
    try:
        try:
            row = connection.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
        except sqlite3.OperationalError:
            return None
    finally:
        connection.close()
    return str(row[0]) if row else None


def _tree_stats(root: Path) -> dict[str, int]:
    files = 0
    directories = 0
    total_bytes = 0
    for path in root.rglob("*"):
        if path.is_file():
            files += 1
            try:
                total_bytes += path.stat().st_size
            except OSError:
                pass
        elif path.is_dir():
            directories += 1
    return {"files": files, "directories": directories, "bytes": total_bytes}


def backup_database(
    settings: Settings,
    output: str | os.PathLike[str],
    *,
    force: bool = False,
    encrypt: bool = False,
) -> dict[str, Any]:
    source = _sqlite_path(settings)
    output_path = Path(output)
    check_output_path(output_path, force=force)
    if not encrypt:
        _snapshot_sqlite(source, output_path)
        return {"output": str(output_path), "encrypted": False, "sha256": _sha256_file(output_path)}
    with tempfile.TemporaryDirectory(prefix="aop-db-backup-") as temp_dir:
        snapshot = Path(temp_dir) / "hub.db"
        _snapshot_sqlite(source, snapshot)
        digest = _sha256_file(snapshot)
        try:
            encrypt_file(snapshot, output_path, _backup_key(settings))
        except BackupCryptoError:
            output_path.unlink(missing_ok=True)
            raise
    return {"output": str(output_path), "encrypted": True, "plaintext_sha256": digest}


def decrypt_backup(
    input_path: str | os.PathLike[str],
    output: str | os.PathLike[str],
    settings: Settings,
    *,
    force: bool = False,
) -> None:
    target = Path(output)
    check_output_path(target, force=force)
    decrypt_file(input_path, target, _backup_key(settings))


def rotate_backup_key(
    input_path: str | os.PathLike[str],
    output: str | os.PathLike[str],
    settings: Settings,
    *,
    force: bool = False,
) -> dict[str, Any]:
    new_key = _backup_key(settings)
    previous = settings.backup_encryption_key_old
    if previous is None:
        raise BackupError("HUB_BACKUP_ENCRYPTION_KEY_OLD is not configured")
    old_key = previous.get_secret_value()
    if old_key == new_key:
        raise BackupError("HUB_BACKUP_ENCRYPTION_KEY_OLD must differ from HUB_BACKUP_ENCRYPTION_KEY")
    target = Path(output)
    check_output_path(target, force=force)
    rotate_file(input_path, target, old_key, new_key)
    return {"output": str(target), "encrypted": True}


def _environment_snapshot() -> dict[str, str]:
    return {
        key: value
        for key, value in sorted(os.environ.items())
        if key.startswith(ENV_PREFIXES) or key in ENV_EXACT
    }


def _add_bytes(archive: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = 0o600
    info.mtime = int(time.time())
    archive.addfile(info, io.BytesIO(data))


def _add_tree(archive: tarfile.TarFile, source: Path, arcname: str) -> None:
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source).as_posix()
        archive.add(path, arcname=f"{arcname}/{relative}", recursive=False)


def create_full_backup(
    settings: Settings,
    output: str | os.PathLike[str],
    *,
    force: bool = False,
    encrypt: bool = False,
    env_file: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    if not settings.dsh_home_root or not settings.workspace_root:
        raise BackupError("HUB_DSH_HOME_ROOT and HUB_WORKSPACE_ROOT are required for a full backup")
    dsh_home_root = Path(settings.dsh_home_root)
    workspace_root = Path(settings.workspace_root)
    for label, root in (("HUB_DSH_HOME_ROOT", dsh_home_root), ("HUB_WORKSPACE_ROOT", workspace_root)):
        if not root.is_dir():
            raise BackupError(f"{label} is not a directory: {root}")
    source_db = _sqlite_path(settings)
    output_path = Path(output)
    check_output_path(output_path, force=force)
    if encrypt:
        _backup_key(settings)
    env_path = Path(env_file) if env_file else None
    if env_path is not None and not env_path.is_file():
        raise BackupError(f"Env file not found: {env_path}")

    env_snapshot = _environment_snapshot()
    env_file_bytes = env_path.read_bytes() if env_path is not None else None
    dsh_stats = _tree_stats(dsh_home_root)
    workspace_stats = _tree_stats(workspace_root)

    handle, temp_name = tempfile.mkstemp(
        prefix=f".{output_path.name}.", suffix=".tar.gz", dir=output_path.parent
    )
    os.close(handle)
    temp_tar = Path(temp_name)
    try:
        with tempfile.TemporaryDirectory(prefix="aop-full-backup-") as temp_dir:
            snapshot = Path(temp_dir) / "hub.db"
            _snapshot_sqlite(source_db, snapshot)
            manifest: dict[str, Any] = {
                "format": BACKUP_FORMAT,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "app_version": __version__,
                "alembic_revision": _alembic_revision(snapshot),
                "database": {
                    "path": "db/hub.db",
                    "sha256": _sha256_file(snapshot),
                    "bytes": snapshot.stat().st_size,
                },
                "trees": {
                    "dsh_home": {"path": "dsh_home", **dsh_stats},
                    "workspace": {"path": "workspace", **workspace_stats},
                },
                "environment": {
                    "path": "config/environment.json",
                    "keys": sorted(env_snapshot),
                },
            }
            if env_file_bytes is not None:
                manifest["env_file"] = {
                    "path": "config/aop.env",
                    "sha256": hashlib.sha256(env_file_bytes).hexdigest(),
                    "bytes": len(env_file_bytes),
                }
            manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
            with tarfile.open(temp_tar, "w:gz") as archive:
                _add_bytes(archive, "manifest.json", manifest_bytes)
                archive.add(snapshot, arcname="db/hub.db", recursive=False)
                _add_bytes(
                    archive,
                    "config/environment.json",
                    json.dumps(env_snapshot, ensure_ascii=False, indent=2).encode("utf-8"),
                )
                if env_file_bytes is not None:
                    _add_bytes(archive, "config/aop.env", env_file_bytes)
                _add_tree(archive, dsh_home_root, "dsh_home")
                _add_tree(archive, workspace_root, "workspace")
        if encrypt:
            try:
                encrypt_file(temp_tar, output_path, _backup_key(settings))
            except BackupCryptoError:
                output_path.unlink(missing_ok=True)
                raise
        else:
            os.replace(temp_tar, output_path)
        return {
            "output": str(output_path),
            "encrypted": encrypt,
            "manifest": manifest,
        }
    finally:
        temp_tar.unlink(missing_ok=True)


def _open_manifest(path: Path, encrypted: bool, settings: Settings) -> tuple[dict[str, Any], Path | None]:
    temp_dir: tempfile.TemporaryDirectory[str] | None = None
    plain_path = path
    try:
        if encrypted:
            temp_dir = tempfile.TemporaryDirectory(prefix="aop-backup-read-")
            plain_path = Path(temp_dir.name) / "bundle.tar.gz"
            decrypt_file(path, plain_path, _backup_key(settings))
        with tarfile.open(plain_path, "r:gz") as archive:
            try:
                member = archive.getmember("manifest.json")
            except KeyError as exc:
                raise BackupError("Backup archive has no manifest.json") from exc
            extracted = archive.extractfile(member)
            if extracted is None:
                raise BackupError("Backup manifest cannot be read")
            manifest = json.loads(extracted.read().decode("utf-8"))
        if manifest.get("format") != BACKUP_FORMAT:
            raise BackupError("Unsupported backup format")
        return manifest, temp_dir
    except (tarfile.TarError, OSError, ValueError) as exc:
        if temp_dir is not None:
            temp_dir.cleanup()
        raise BackupError(f"Unable to read backup archive: {exc}") from exc
    except Exception:
        if temp_dir is not None:
            temp_dir.cleanup()
        raise


def inspect_full_backup(
    settings: Settings,
    input_path: str | os.PathLike[str],
    *,
    encrypted: bool = False,
) -> dict[str, Any]:
    manifest, temp_dir = _open_manifest(Path(input_path), encrypted, settings)
    if temp_dir is not None:
        temp_dir.cleanup()
    return manifest


def restore_full_backup(
    settings: Settings,
    input_path: str | os.PathLike[str],
    target_dir: str | os.PathLike[str],
    *,
    encrypted: bool = False,
) -> dict[str, Any]:
    target = Path(target_dir)
    if target.exists() and any(target.iterdir()):
        raise BackupError("Restore target directory must be empty")
    target.mkdir(parents=True, exist_ok=True)
    temp_dir: tempfile.TemporaryDirectory[str] | None = None
    plain_path = Path(input_path)
    try:
        if encrypted:
            temp_dir = tempfile.TemporaryDirectory(prefix="aop-backup-restore-")
            plain_path = Path(temp_dir.name) / "bundle.tar.gz"
            decrypt_file(input_path, plain_path, _backup_key(settings))
        try:
            with tarfile.open(plain_path, "r:gz") as archive:
                archive.extractall(target, filter="data")
        except (tarfile.TarError, OSError) as exc:
            raise BackupError(f"Unable to extract backup archive: {exc}") from exc
        manifest_path = target / "manifest.json"
        if not manifest_path.is_file():
            raise BackupError("Restored bundle has no manifest.json")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("format") != BACKUP_FORMAT:
            raise BackupError("Unsupported backup format")
        database = target / "db" / "hub.db"
        if not database.is_file():
            raise BackupError("Restored bundle has no database snapshot")
        expected = manifest.get("database", {}).get("sha256")
        if expected and _sha256_file(database) != expected:
            raise BackupError("Restored database checksum does not match manifest")
        for name in ("dsh_home", "workspace"):
            entry = manifest.get("trees", {}).get(name)
            if not entry:
                continue
            stats = _tree_stats(target / entry.get("path", name))
            for key in ("files", "bytes"):
                if key in entry and stats[key] != entry[key]:
                    raise BackupError(f"Restored {name} {key} does not match manifest")
        return manifest
    finally:
        if temp_dir is not None:
            temp_dir.cleanup()
