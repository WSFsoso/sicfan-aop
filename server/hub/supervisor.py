from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from hub.config import Settings, get_settings
from hub.database import SessionLocal
from hub.dsh_compat import DshCompatError, DshRuntimeInfo, check_runtime
from hub.paths import runtime_root
from hub.model_defaults import ModelDefaultError, effective as effective_model
from hub.models import (
    ModelDefault,
    Project,
    Role,
    RoleProjectBinding,
    RoleSession,
    User,
    WorkspaceInstance,
    utcnow,
)
from hub.security import hash_token
from hub.workspace_secrets import WorkspaceSecretError, decrypt_secret, encrypt_secret
from hub.workspace_tickets import record_workspace_audit, revoke_tickets

DSH_WEB_LINE = re.compile(r"dsh web:\s+(https?://\S+)")
TOKEN_QUERY_RE = re.compile(r"([?&]token=)[^&\s]+")
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")

# Environment variables a DSH child may inherit. Everything else, notably all
# HUB_* secrets, NODE_OPTIONS and SSH_* session markers, is dropped.
INHERITED_ENV = (
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "TEMP",
    "TMP",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "OS",
)


class DshSupervisorError(RuntimeError):
    pass


@dataclass
class _Runtime:
    user_id: str
    process: subprocess.Popen
    internal_port: int
    token: str | None = None
    ready: threading.Event = field(default_factory=threading.Event)
    log_handle: Any = None
    reader: threading.Thread | None = None
    tail: list[str] = field(default_factory=list)


def current_config_version(db: Session) -> int:
    row = db.get(ModelDefault, "default")
    return int(row.version or 0) if row is not None else 0


def _secure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def _safe_error(exc: Exception) -> str:
    if isinstance(
        exc, (DshSupervisorError, ModelDefaultError, WorkspaceSecretError, DshCompatError)
    ):
        message = str(exc)
    else:
        message = f"{type(exc).__name__}: {exc}"
    return message[:500]


class DshSupervisor:
    """Per-user DSH process supervisor.

    Maintains one managed DSH Web process per configured user, with allocate-on-
    demand ports, health checks, bounded crash restarts, log rotation, token
    rotation and config-version based rolling restarts.
    """

    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        self._lock = threading.RLock()
        self._runtimes: dict[str, _Runtime] = {}
        self._failures: dict[str, int] = {}
        self._next_retry: dict[str, float] = {}
        self._health_failures: dict[str, int] = {}
        self._last_activity: dict[str, float] = {}
        self._rollout_blocked_version: int | None = None

    # ------------------------------------------------------------------ paths
    def _resolve_node(self) -> str:
        configured = self.settings.dsh_node_bin.strip()
        if configured:
            path = Path(configured).expanduser()
            if path.is_file():
                return str(path)
            raise DshSupervisorError("Configured DSH node binary does not exist")
        candidates = sorted(runtime_root().glob("node-*/node.exe")) + sorted(
            runtime_root().glob("node-*/bin/node")
        )
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate)
        found = shutil.which("node")
        if found:
            try:
                result = subprocess.run(
                    [found, "--version"], capture_output=True, text=True, timeout=10
                )
                version = result.stdout.strip().lstrip("v")
                major_minor = tuple(int(part) for part in version.split(".")[:2])
                if major_minor >= (24, 9):
                    return found
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
        raise DshSupervisorError(
            "Node.js 24.9+ is required for supervised DSH (configure HUB_DSH_NODE_BIN)"
        )

    def _resolve_entry(self) -> str:
        configured = self.settings.dsh_entry_bin.strip()
        if configured:
            path = Path(configured).expanduser()
            if path.is_file():
                return str(path)
            raise DshSupervisorError("Configured DSH entry script does not exist")
        local = (
            runtime_root()
            / "dsh"
            / "node_modules"
            / "@deepseek-ai"
            / "dsh"
            / "lib"
            / "bin.js"
        )
        if local.is_file():
            return str(local)
        raise DshSupervisorError(
            "DSH runtime is not installed (configure HUB_DSH_ENTRY_BIN or run setup_dsh_runtime.py)"
        )

    def _home_root(self) -> Path:
        value = self.settings.dsh_home_root.strip()
        if not value:
            raise DshSupervisorError("HUB_DSH_HOME_ROOT is not configured")
        return Path(value).expanduser().resolve()

    def _workspace_root(self) -> Path:
        value = self.settings.workspace_root.strip()
        if not value:
            raise DshSupervisorError("HUB_WORKSPACE_ROOT is not configured")
        return Path(value).expanduser().resolve()

    def _user_dirs(self, user: User) -> tuple[Path, Path]:
        if not USERNAME_RE.fullmatch(user.username):
            raise DshSupervisorError("Username cannot be mapped to a workspace directory")
        home_root = self._home_root()
        workspace_root = self._workspace_root()
        home = (home_root / user.username).resolve()
        workspace = (workspace_root / user.username).resolve()
        if home.parent != home_root or workspace.parent != workspace_root:
            raise DshSupervisorError("Workspace path escapes its configured root")
        _secure_dir(home_root)
        _secure_dir(workspace_root)
        _secure_dir(home)
        _secure_dir(workspace)
        return home, workspace

    def _log_dir(self) -> Path:
        configured = self.settings.dsh_log_dir.strip()
        if configured:
            return Path(configured).expanduser().resolve()
        return self._home_root().parent / "dsh-logs"

    def _log_path(self, slug: str) -> Path:
        return self._log_dir() / slug / "dsh.log"

    def _rotate_log(self, path: Path) -> None:
        if not path.is_file():
            return
        try:
            size = path.stat().st_size
        except OSError:
            return
        if size < max(1, int(self.settings.dsh_log_max_bytes)):
            return
        backups = max(0, int(self.settings.dsh_log_backups))
        if backups == 0:
            try:
                path.unlink()
            except OSError:
                pass
            return
        for index in range(backups, 0, -1):
            source = path if index == 1 else path.with_name(f"dsh.log.{index - 1}")
            target = path.with_name(f"dsh.log.{index}")
            try:
                if target.exists():
                    target.unlink()
                if source.exists():
                    os.replace(source, target)
            except OSError:
                pass

    # -------------------------------------------------------------- processes
    def _child_env(
        self,
        db: Session,
        user: User,
        home: Path,
        node_dir: Path,
        model: dict[str, str] | None = None,
    ) -> dict[str, str]:
        env: dict[str, str] = {}
        for key in INHERITED_ENV:
            value = os.environ.get(key)
            if value:
                env[key] = value
        if model is None:
            model = effective_model(db, self.settings)
        if model.get("api_key"):
            env["DEEPSEEK_API_KEY"] = model["api_key"]
        if model.get("base_url"):
            env["DEEPSEEK_BASE_URL"] = model["base_url"]
        env.update(
            {
                "HOME": str(home),
                "USERPROFILE": str(home),
                "DSH_HOME": str(home),
                "XDG_CACHE_HOME": str(home / ".cache"),
                "XDG_CONFIG_HOME": str(home / ".config"),
                "XDG_DATA_HOME": str(home / ".local" / "share"),
                "XDG_STATE_HOME": str(home / ".local" / "state"),
                "NO_COLOR": "1",
                "DO_NOT_TRACK": "1",
            }
        )
        parent_path = os.environ.get("PATH") or os.environ.get("Path") or ""
        env["PATH"] = f"{node_dir}{os.pathsep}{parent_path}" if parent_path else str(node_dir)
        return env

    def _allocate_port(self, db: Session, user_id: str) -> int:
        used = {runtime.internal_port for runtime in self._runtimes.values()}
        for instance in db.scalars(select(WorkspaceInstance)):
            if instance.user_id == user_id:
                continue
            if not instance.public_url:
                continue
            try:
                parsed = urlsplit(instance.public_url)
                if (parsed.hostname or "").lower() in {"localhost", "127.0.0.1", "::1"}:
                    if parsed.port:
                        used.add(parsed.port)
            except ValueError:
                continue
        start = int(self.settings.dsh_port_start)
        count = max(1, int(self.settings.dsh_port_count))
        for port in range(start, start + count):
            if port in used:
                continue
            probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                probe.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
            finally:
                probe.close()
        raise DshSupervisorError("No free local port is available for DSH")

    def _pump(self, runtime: _Runtime) -> None:
        process = runtime.process
        try:
            assert process.stdout is not None
            for raw in process.stdout:
                line = raw.rstrip("\r\n")
                match = DSH_WEB_LINE.search(line)
                if match and runtime.token is None:
                    url = match.group(1)
                    tokens = parse_qs(urlsplit(url).query).get("token", [])
                    if tokens and tokens[0]:
                        runtime.token = tokens[0]
                        runtime.ready.set()
                safe = TOKEN_QUERY_RE.sub(r"\1***", line)
                if runtime.token:
                    safe = safe.replace(runtime.token, "***")
                runtime.tail.append(safe)
                if len(runtime.tail) > 40:
                    runtime.tail.pop(0)
                handle = runtime.log_handle
                if handle is not None and not handle.closed:
                    try:
                        handle.write(safe + "\n")
                        handle.flush()
                    except OSError:
                        pass
        finally:
            runtime.ready.set()
            handle = runtime.log_handle
            if handle is not None and not handle.closed:
                try:
                    handle.close()
                except OSError:
                    pass

    def _terminate(self, runtime: _Runtime) -> None:
        process = runtime.process
        if process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                try:
                    process.kill()
                    process.wait(timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            except OSError:
                pass
        if runtime.reader is not None and runtime.reader.is_alive():
            runtime.reader.join(timeout=3)
        handle = runtime.log_handle
        if handle is not None and not handle.closed:
            try:
                handle.close()
            except OSError:
                pass

    def _probe(self, port: int) -> bool:
        try:
            with socket.create_connection(
                ("127.0.0.1", port),
                timeout=max(0.05, float(self.settings.dsh_health_timeout_seconds)),
            ):
                return True
        except OSError:
            return False

    # ------------------------------------------------------------ role restore
    def _restore_role_sessions(self, db: Session, user: User) -> tuple[int, int]:
        now = utcnow()
        restored = 0
        orphaned = 0
        sessions = list(
            db.scalars(
                select(RoleSession).where(
                    RoleSession.owner_id == user.id, RoleSession.status == "active"
                )
            )
        )
        for session in sessions:
            role = db.get(Role, session.role_id)
            project = db.get(Project, session.project_id)
            binding = db.scalar(
                select(RoleProjectBinding).where(
                    RoleProjectBinding.role_id == session.role_id,
                    RoleProjectBinding.project_id == session.project_id,
                )
            )
            valid = (
                role is not None
                and role.active
                and role.owner_id == user.id
                and project is not None
                and project.owner_id == user.id
                and binding is not None
            )
            session.restored_at = now
            if valid:
                restored += 1
            else:
                session.status = "orphaned"
                orphaned += 1
        return restored, orphaned

    # -------------------------------------------------------------- snapshots
    def _snapshot(self, db: Session, instance: WorkspaceInstance, user: User) -> dict[str, Any]:
        runtime = self._runtimes.get(instance.user_id)
        alive = runtime is not None and runtime.process.poll() is None
        return {
            "user_id": instance.user_id,
            "username": user.username,
            "slug": instance.slug,
            "public_url": instance.public_url,
            "host": instance.host,
            "status": instance.status,
            "healthy": bool(alive and instance.status == "running"),
            "desired_state": instance.desired_state,
            "internal_port": instance.internal_port,
            "pid": instance.pid,
            "token_version": int(instance.token_version or 0),
            "config_version": current_config_version(db),
            "running_version": int(instance.running_version or 0),
            "restart_count": int(instance.restart_count or 0),
            "role_sessions_restored": int(instance.role_sessions_restored or 0),
            "dsh_version": instance.dsh_version,
            "node_version": instance.node_version,
            "last_health_at": instance.last_health_at,
            "last_error": instance.last_error,
            "started_at": instance.started_at,
            "stopped_at": instance.stopped_at,
        }

    def snapshot_all(self) -> list[dict[str, Any]]:
        with self._lock, SessionLocal() as db:
            rows = db.execute(
                select(WorkspaceInstance, User).join(User, User.id == WorkspaceInstance.user_id).order_by(WorkspaceInstance.slug)
            ).all()
            return [self._snapshot(db, instance, user) for instance, user in rows]

    def snapshot(self, user_id: str) -> dict[str, Any] | None:
        with self._lock, SessionLocal() as db:
            instance = db.scalar(
                select(WorkspaceInstance).where(WorkspaceInstance.user_id == user_id)
            )
            if instance is None:
                return None
            user = db.get(User, instance.user_id)
            if user is None:
                return None
            return self._snapshot(db, instance, user)

    # ------------------------------------------------------------------ start
    def start_instance(
        self,
        user_id: str,
        *,
        manual: bool = False,
        config_override: dict[str, str] | None = None,
        version_override: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            with SessionLocal() as db:
                instance = db.scalar(
                    select(WorkspaceInstance).where(WorkspaceInstance.user_id == user_id)
                )
                user = db.get(User, user_id)
                if instance is None or user is None or not instance.public_url:
                    raise DshSupervisorError("Workspace is not configured for this user")
                if not user.is_active or (
                    user.role != "admin" and user.account_state != "active"
                ):
                    raise DshSupervisorError("User account is not active")
                existing = self._runtimes.get(user_id)
                if existing is not None and existing.process.poll() is None:
                    instance.desired_state = "running"
                    db.commit()
                    return self._snapshot(db, instance, user)
                if existing is not None:
                    self._runtimes.pop(user_id, None)
                    self._terminate(existing)
                if manual:
                    self._failures.pop(user_id, None)
                    self._next_retry.pop(user_id, None)
                instance.status = "starting"
                instance.last_error = None
                instance.pid = None
                db.commit()

            runtime: _Runtime | None = None
            compat: DshRuntimeInfo | None = None
            log_handle = None
            target_version = 0
            applied_model: dict[str, str] | None = None
            try:
                node = self._resolve_node()
                entry = self._resolve_entry()
                compat = check_runtime(node, entry)
                with SessionLocal() as db:
                    instance = db.get(WorkspaceInstance, instance.id)
                    assert instance is not None
                    user = db.get(User, instance.user_id)
                    assert user is not None
                    home, workspace = self._user_dirs(user)
                    port = self._allocate_port(db, user_id)
                    if config_override is not None:
                        model = {
                            "api_key": config_override.get("api_key", ""),
                            "base_url": config_override.get("base_url", ""),
                        }
                        target_version = int(
                            version_override
                            if version_override is not None
                            else current_config_version(db)
                        )
                    else:
                        model = effective_model(db, self.settings)
                        target_version = current_config_version(db)
                        applied_model = model
                    env = self._child_env(db, user, home, Path(node).parent, model)
                    public_url = instance.public_url
                    trusted_host = urlsplit(public_url).hostname or instance.host or "localhost"
                    log_path = self._log_path(instance.slug or user.username)
                    log_path.parent.mkdir(parents=True, exist_ok=True)
                    self._rotate_log(log_path)
                    log_handle = log_path.open("a", encoding="utf-8", newline="\n")
                command = [
                    node,
                    entry,
                    "web",
                    "--no-open",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--public-url",
                    public_url,
                    "--trusted-host",
                    trusted_host,
                ]
                process = subprocess.Popen(
                    command,
                    cwd=str(workspace),
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                )
                runtime = _Runtime(
                    user_id=user_id,
                    process=process,
                    internal_port=port,
                    log_handle=log_handle,
                )
                runtime.reader = threading.Thread(
                    target=self._pump,
                    args=(runtime,),
                    name=f"dsh-log-{instance.slug}",
                    daemon=True,
                )
                runtime.reader.start()
                self._runtimes[user_id] = runtime
            except Exception as exc:
                if runtime is not None:
                    self._terminate(runtime)
                    self._runtimes.pop(user_id, None)
                elif log_handle is not None and not log_handle.closed:
                    try:
                        log_handle.close()
                    except OSError:
                        pass
                message = _safe_error(exc)
                self._mark_start_error(instance.id, message)
                if isinstance(exc, DshSupervisorError):
                    raise
                raise DshSupervisorError(message) from exc

            deadline = time.monotonic() + max(1, int(self.settings.dsh_start_timeout_seconds))
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    self._runtimes.pop(user_id, None)
                    if runtime.reader is not None:
                        runtime.reader.join(timeout=3)
                    tail = " | ".join(runtime.tail[-5:])
                    message = f"DSH exited during startup (code {process.returncode})"
                    if tail:
                        message = f"{message}: {tail}"
                    self._mark_start_error(instance.id, message[:500])
                    raise DshSupervisorError(message)
                if runtime.ready.wait(0.1) and runtime.token:
                    break
            else:
                self._terminate(runtime)
                self._runtimes.pop(user_id, None)
                message = "DSH did not report a startup URL in time"
                self._mark_start_error(instance.id, message)
                raise DshSupervisorError(message)

            token = runtime.token
            assert token
            assert compat is not None
            with SessionLocal() as db:
                instance = db.get(WorkspaceInstance, instance.id)
                assert instance is not None
                user = db.get(User, instance.user_id)
                assert user is not None
                restored, orphaned = self._restore_role_sessions(db, user)
                now = utcnow()
                instance.internal_port = runtime.internal_port
                instance.token_encrypted = encrypt_secret(self.settings, token)
                instance.token_version = int(instance.token_version or 0) + 1
                instance.dsh_version = compat.dsh_version
                instance.node_version = compat.node_version
                instance.status = "running"
                instance.desired_state = "running"
                instance.pid = process.pid
                instance.started_at = now
                instance.stopped_at = None
                instance.last_health_at = now
                instance.last_error = None
                instance.running_version = target_version
                instance.config_version = target_version
                if applied_model is not None:
                    if applied_model.get("api_key"):
                        instance.applied_api_key_encrypted = encrypt_secret(
                            self.settings, applied_model["api_key"]
                        )
                    else:
                        instance.applied_api_key_encrypted = None
                    instance.applied_base_url = applied_model.get("base_url") or None
                instance.role_sessions_restored = restored
                if manual:
                    instance.restart_count = 0
                record_workspace_audit(
                    db,
                    "workspace.dsh.started",
                    actor_type="supervisor",
                    actor_id=user_id,
                    target_id=instance.id,
                    metadata={
                        "port": runtime.internal_port,
                        "token_version": instance.token_version,
                        "running_version": target_version,
                        "role_sessions_restored": restored,
                        "role_sessions_orphaned": orphaned,
                    },
                )
                db.commit()
                self._failures.pop(user_id, None)
                self._next_retry.pop(user_id, None)
                self._health_failures.pop(user_id, None)
                self._last_activity[user_id] = time.monotonic()
                return self._snapshot(db, instance, user)

    def _mark_start_error(self, instance_id: str, message: str) -> None:
        with SessionLocal() as db:
            instance = db.get(WorkspaceInstance, instance_id)
            if instance is None:
                return
            instance.status = "error"
            instance.pid = None
            instance.token_encrypted = None
            instance.last_error = message[:500]
            instance.stopped_at = utcnow()
            record_workspace_audit(
                db,
                "workspace.dsh.start_failed",
                actor_type="supervisor",
                actor_id=instance.user_id,
                target_id=instance.id,
                metadata={"reason": message[:200]},
            )
            db.commit()

    # ------------------------------------------------------------------- stop
    def stop_instance(
        self, user_id: str, *, keep_desired: bool = False, reason: str = "stopped"
    ) -> dict[str, Any] | None:
        with self._lock:
            runtime = self._runtimes.pop(user_id, None)
            if runtime is not None:
                self._terminate(runtime)
            self._failures.pop(user_id, None)
            self._next_retry.pop(user_id, None)
            self._health_failures.pop(user_id, None)
            self._last_activity.pop(user_id, None)
            with SessionLocal() as db:
                instance = db.scalar(
                    select(WorkspaceInstance).where(WorkspaceInstance.user_id == user_id)
                )
                if instance is None:
                    return None
                if not keep_desired:
                    instance.desired_state = "stopped"
                    instance.applied_api_key_encrypted = None
                    instance.applied_base_url = None
                instance.status = "stopped"
                instance.pid = None
                instance.stopped_at = utcnow()
                instance.token_encrypted = None
                instance.last_health_at = None
                instance.last_error = None
                revoked = revoke_tickets(db, instance.id)
                record_workspace_audit(
                    db,
                    "workspace.dsh.stopped",
                    actor_type="supervisor",
                    actor_id=user_id,
                    target_id=instance.id,
                    metadata={
                        "reason": reason,
                        "keep_desired": keep_desired,
                        "tickets_revoked": revoked,
                    },
                )
                db.commit()
                user = db.get(User, instance.user_id)
                if user is None:
                    return None
                return self._snapshot(db, instance, user)

    def restart_instance(self, user_id: str, *, manual: bool = True) -> dict[str, Any]:
        with self._lock:
            with SessionLocal() as db:
                instance = db.scalar(
                    select(WorkspaceInstance).where(WorkspaceInstance.user_id == user_id)
                )
                if instance is None or not instance.public_url:
                    raise DshSupervisorError("Workspace is not configured for this user")
            self.stop_instance(user_id, keep_desired=True, reason="restart")
            return self.start_instance(user_id, manual=manual)

    def ensure_running(self, user_id: str) -> dict[str, Any]:
        with self._lock:
            with SessionLocal() as db:
                instance = db.scalar(
                    select(WorkspaceInstance).where(WorkspaceInstance.user_id == user_id)
                )
                user = db.get(User, user_id) if instance is not None else None
                if instance is None or user is None or not instance.public_url:
                    raise DshSupervisorError("Workspace is not configured for this user")
                runtime = self._runtimes.get(user_id)
                if (
                    runtime is not None
                    and runtime.process.poll() is None
                    and instance.status == "running"
                ):
                    self._last_activity[user_id] = time.monotonic()
                    return self._snapshot(db, instance, user)
            return self.start_instance(user_id, manual=True)

    def touch(self, user_id: str) -> None:
        with self._lock:
            self._last_activity[user_id] = time.monotonic()

    # ------------------------------------------------------------------ crash
    def _record_crash(
        self, db: Session, instance: WorkspaceInstance, reason: str
    ) -> None:
        runtime = self._runtimes.pop(instance.user_id, None)
        if runtime is not None:
            self._terminate(runtime)
        failures = self._failures.get(instance.user_id, 0) + 1
        self._failures[instance.user_id] = failures
        attempt_limit = max(1, int(self.settings.dsh_max_restart_attempts))
        backoff = max(0.0, float(self.settings.dsh_restart_backoff_seconds))
        now = utcnow()
        instance.pid = None
        instance.stopped_at = now
        instance.token_encrypted = None
        instance.last_health_at = None
        revoke_tickets(db, instance.id, now)
        if failures >= attempt_limit:
            instance.status = "error"
            instance.last_error = f"{reason}; restart limit reached"[:500]
            self._next_retry.pop(instance.user_id, None)
        else:
            instance.status = "crashed"
            instance.last_error = reason[:500]
            delay = min(300.0, backoff * (2 ** max(0, failures - 1)))
            self._next_retry[instance.user_id] = time.monotonic() + delay
        record_workspace_audit(
            db,
            "workspace.dsh.crashed",
            actor_type="supervisor",
            actor_id=instance.user_id,
            target_id=instance.id,
            metadata={"reason": reason[:200], "failures": failures},
        )
        db.commit()

    # ------------------------------------------------------------------- tick
    def _recover_orphans(self) -> None:
        with SessionLocal() as db:
            rows = list(
                db.scalars(
                    select(WorkspaceInstance).where(
                        WorkspaceInstance.status.in_(("running", "starting"))
                    )
                )
            )
            for instance in rows:
                if instance.user_id in self._runtimes:
                    continue
                now = utcnow()
                instance.status = "crashed"
                instance.pid = None
                instance.token_encrypted = None
                instance.stopped_at = now
                instance.last_health_at = None
                instance.last_error = "Supervisor restarted while DSH was running"
                revoke_tickets(db, instance.id, now)
                self._failures[instance.user_id] = max(
                    1, self._failures.get(instance.user_id, 1)
                )
                self._next_retry.setdefault(instance.user_id, time.monotonic())
                record_workspace_audit(
                    db,
                    "workspace.dsh.orphaned",
                    actor_type="supervisor",
                    actor_id=instance.user_id,
                    target_id=instance.id,
                    metadata={"status": "crashed"},
                )
            if rows:
                db.commit()

    def _check_health(self) -> None:
        user_ids = list(self._runtimes.keys())
        if not user_ids:
            return
        with SessionLocal() as db:
            rows = list(
                db.scalars(
                    select(WorkspaceInstance).where(WorkspaceInstance.user_id.in_(user_ids))
                )
            )
            for instance in rows:
                runtime = self._runtimes.get(instance.user_id)
                if runtime is None:
                    continue
                code = runtime.process.poll()
                if code is not None:
                    self._record_crash(
                        db, instance, f"DSH process exited unexpectedly (code {code})"
                    )
                    continue
                if self._probe(runtime.internal_port):
                    self._health_failures[instance.user_id] = 0
                    instance.last_health_at = utcnow()
                    db.commit()
                else:
                    count = self._health_failures.get(instance.user_id, 0) + 1
                    self._health_failures[instance.user_id] = count
                    if count >= max(1, int(self.settings.dsh_health_failures)):
                        self._record_crash(db, instance, "DSH health check failed")

    def _auto_restart(self) -> None:
        with SessionLocal() as db:
            candidates = [
                (instance.id, instance.user_id)
                for instance in db.scalars(
                    select(WorkspaceInstance)
                    .where(
                        WorkspaceInstance.desired_state == "running",
                        WorkspaceInstance.status.in_(("crashed", "stopped")),
                    )
                    .order_by(WorkspaceInstance.slug)
                )
                if instance.user_id not in self._runtimes
            ]
        attempt_limit = max(1, int(self.settings.dsh_max_restart_attempts))
        backoff = max(0.0, float(self.settings.dsh_restart_backoff_seconds))
        for instance_id, user_id in candidates:
            if user_id in self._runtimes:
                continue
            failures = self._failures.get(user_id, 0)
            if failures >= attempt_limit:
                continue
            if time.monotonic() < self._next_retry.get(user_id, 0):
                continue
            with SessionLocal() as db:
                row = db.get(WorkspaceInstance, instance_id)
                if (
                    row is None
                    or row.desired_state != "running"
                    or row.status not in ("crashed", "stopped")
                ):
                    continue
                row.restart_count = int(row.restart_count or 0) + 1
                db.commit()
            try:
                self.start_instance(user_id, manual=False)
            except DshSupervisorError:
                failures = self._failures.get(user_id, 0) + 1
                self._failures[user_id] = failures
                with SessionLocal() as db:
                    row = db.get(WorkspaceInstance, instance_id)
                    if row is None:
                        continue
                    if failures >= attempt_limit:
                        row.status = "error"
                        row.last_error = (
                            (row.last_error or "DSH restart failed")
                            + "; restart limit reached"
                        )[:500]
                        self._next_retry.pop(user_id, None)
                    else:
                        row.status = "crashed"
                        delay = min(300.0, backoff * (2 ** max(0, failures - 1)))
                        self._next_retry[user_id] = time.monotonic() + delay
                    db.commit()

    def _idle_stop(self) -> None:
        idle = int(self.settings.dsh_idle_seconds)
        if idle <= 0:
            return
        now = time.monotonic()
        with SessionLocal() as db:
            rows = list(
                db.scalars(
                    select(WorkspaceInstance).where(
                        WorkspaceInstance.user_id.in_(list(self._runtimes.keys()))
                    )
                )
            )
            for instance in rows:
                if instance.desired_state != "running" or instance.status != "running":
                    continue
                last = self._last_activity.get(instance.user_id, now)
                if now - last >= idle:
                    self.stop_instance(instance.user_id, keep_desired=False, reason="idle")

    def _rollout(self) -> None:
        if not self.settings.dsh_rollout_enabled:
            return
        with SessionLocal() as db:
            target = current_config_version(db)
            if target <= 0 or self._rollout_blocked_version == target:
                return
            stale = [
                (
                    instance.id,
                    instance.user_id,
                    int(instance.running_version or 0),
                    instance.applied_api_key_encrypted,
                    instance.applied_base_url or "",
                )
                for instance in db.scalars(
                    select(WorkspaceInstance)
                    .where(
                        WorkspaceInstance.status == "running",
                        WorkspaceInstance.desired_state == "running",
                    )
                    .order_by(WorkspaceInstance.slug)
                )
                if instance.user_id in self._runtimes
                and int(instance.running_version or 0) < target
            ]
        for instance_id, user_id, previous_version, applied_key_enc, applied_base_url in stale:
            if self._rollout_blocked_version == target:
                break
            with SessionLocal() as db:
                row = db.get(WorkspaceInstance, instance_id)
                if row is None or row.status != "running":
                    continue
            try:
                self.restart_instance(user_id, manual=False)
            except DshSupervisorError:
                rollback_ok = False
                if applied_key_enc is not None or applied_base_url:
                    try:
                        previous_key = (
                            decrypt_secret(self.settings, applied_key_enc)
                            if applied_key_enc is not None
                            else ""
                        )
                        self.start_instance(
                            user_id,
                            manual=False,
                            config_override={
                                "api_key": previous_key,
                                "base_url": applied_base_url,
                            },
                            version_override=previous_version,
                        )
                        rollback_ok = True
                    except (WorkspaceSecretError, DshSupervisorError):
                        rollback_ok = False
                self._rollout_blocked_version = target
                with SessionLocal() as db:
                    record_workspace_audit(
                        db,
                        "workspace.dsh.rollout_rollback",
                        actor_type="supervisor",
                        actor_id=user_id,
                        target_id=instance_id,
                        metadata={
                            "target_version": target,
                            "restored_version": previous_version,
                            "ok": rollback_ok,
                        },
                    )
                    record_workspace_audit(
                        db,
                        "workspace.dsh.rollout_paused",
                        actor_type="supervisor",
                        actor_id=user_id,
                        target_id=instance_id,
                        metadata={"target_version": target, "rolled_back": rollback_ok},
                    )
                    db.commit()
                break

    def tick(self) -> None:
        with self._lock:
            self._recover_orphans()
            self._check_health()
            self._auto_restart()
            self._idle_stop()
            self._rollout()

    def resume_rollout(self) -> list[dict[str, Any]]:
        with self._lock:
            self._rollout_blocked_version = None
            with SessionLocal() as db:
                failed = [
                    instance.user_id
                    for instance in db.scalars(
                        select(WorkspaceInstance).where(
                            WorkspaceInstance.status == "error",
                            WorkspaceInstance.desired_state == "running",
                        )
                    )
                ]
            for user_id in failed:
                try:
                    self.start_instance(user_id, manual=True)
                except DshSupervisorError:
                    pass
            self.tick()
            return self.snapshot_all()

    def shutdown(self) -> None:
        with self._lock:
            for user_id in list(self._runtimes.keys()):
                try:
                    self.stop_instance(user_id, keep_desired=True, reason="shutdown")
                except Exception:
                    pass


_supervisor_lock = threading.Lock()
_supervisor: DshSupervisor | None = None


def get_supervisor() -> DshSupervisor:
    global _supervisor
    with _supervisor_lock:
        if _supervisor is None:
            _supervisor = DshSupervisor(get_settings())
        return _supervisor


def reset_supervisor() -> None:
    global _supervisor
    with _supervisor_lock:
        if _supervisor is not None:
            _supervisor.shutdown()
        _supervisor = None
