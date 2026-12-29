from __future__ import annotations

import re
import socket
from urllib.parse import parse_qs, urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from hub.config import Settings
from hub.models import User, WorkspaceInstance, new_id
from hub.workspace_secrets import encrypt_secret


class WorkspaceUrlError(ValueError):
    pass


def normalize_dsh_url(url: str) -> tuple[str, str, str | None]:
    """Return (public_url, netloc, startup_token) for an admin-bound DSH entry.

    The public URL is reduced to its origin (scheme://host[:port]/) and never
    carries the DSH startup token. Any token query parameter is returned
    separately so it can be moved into the encrypted secret store.
    """
    value = url.strip()
    if not value:
        raise WorkspaceUrlError("URL is required")
    if any(character.isspace() for character in value):
        raise WorkspaceUrlError("URL must not contain whitespace")
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise WorkspaceUrlError("URL must be an absolute http or https URL")
    if parsed.username is not None or parsed.password is not None:
        raise WorkspaceUrlError("URL must not contain user credentials")
    try:
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise WorkspaceUrlError("URL contains an invalid host or port") from exc
    if not hostname:
        raise WorkspaceUrlError("URL must contain a host")
    tokens = parse_qs(parsed.query, keep_blank_values=True).get("token", [])
    token = None
    if len(tokens) > 1:
        raise WorkspaceUrlError("URL must not contain multiple startup tokens")
    if tokens and tokens[0].strip():
        token = tokens[0].strip()
    host = hostname.lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    default_port = (parsed.scheme == "http" and port == 80) or (
        parsed.scheme == "https" and port == 443
    )
    netloc = host if port is None or default_port else f"{host}:{port}"
    return f"{parsed.scheme}://{netloc}/", netloc, token


_DNS_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def auto_workspace_url(settings: Settings, username: str) -> str | None:
    """Build the per-user workspace URL from HUB_WORKSPACE_PUBLIC_BASE_URL.

    The setting is an origin such as https://example.com or
    http://localhost:3181; the username becomes a single DNS label under it.
    """
    base = (settings.workspace_public_base_url or "").strip().rstrip("/")
    if not base:
        return None
    label = username.strip().lower()
    if not _DNS_LABEL_RE.fullmatch(label):
        return None
    parsed = urlsplit(base)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    host = parsed.hostname.lower()
    if ":" in host:
        # Literal IPv6 cannot be combined with a per-user DNS label.
        return None
    netloc = f"{label}.{host}" + (f":{port}" if port else "")
    return f"{parsed.scheme}://{netloc}/"


def _port_base_origin(settings: Settings) -> tuple[str, str] | None:
    """Return (scheme, hostname) of workspace_public_base_url for port mode."""
    base = (settings.workspace_public_base_url or "").strip().rstrip("/")
    if not base:
        return None
    parsed = urlsplit(base)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        return None
    return parsed.scheme, parsed.hostname.lower()


def port_mode_enabled(settings: Settings) -> bool:
    return int(settings.workspace_port_base or 0) > 0 and _port_base_origin(settings) is not None


def workspace_port_url(settings: Settings, port: int) -> str | None:
    origin = _port_base_origin(settings)
    if origin is None or not (1 <= int(port) <= 65535):
        return None
    scheme, host = origin
    host_part = f"[{host}]" if ":" in host else host
    return f"{scheme}://{host_part}:{int(port)}/"


def allocate_workspace_port(
    db: Session, settings: Settings, *, exclude_workspace_id: str | None = None
) -> int | None:
    """Pick the lowest free gateway port in the configured port-direct range."""
    start = int(settings.workspace_port_base or 0)
    span = max(1, int(settings.workspace_port_span or 0))
    if start <= 0:
        return None
    query = select(WorkspaceInstance.gateway_port).where(
        WorkspaceInstance.gateway_port.is_not(None)
    )
    if exclude_workspace_id:
        query = query.where(WorkspaceInstance.id != exclude_workspace_id)
    used = {port for port in db.scalars(query) if port is not None}
    for port in range(start, min(start + span, 65536)):
        if port in used:
            continue
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.bind(("0.0.0.0", port))
        except OSError:
            continue
        finally:
            probe.close()
        return port
    return None


def provision_workspace_for_user(
    db: Session, settings: Settings, user: User
) -> WorkspaceInstance | None:
    """Create a stopped real-DSH workspace binding for a newly created user."""
    if user.dsh_web_url:
        return None
    existing = db.scalar(
        select(WorkspaceInstance).where(WorkspaceInstance.user_id == user.id)
    )
    if existing is not None:
        return None
    if port_mode_enabled(settings):
        # Port-direct mode: one gateway port per user, no wildcard DNS needed.
        port = allocate_workspace_port(db, settings)
        url = workspace_port_url(settings, port) if port is not None else None
        if port is None or url is None:
            return None
        public_url, host, _ = normalize_dsh_url(url)
        if (
            db.scalar(select(WorkspaceInstance.id).where(WorkspaceInstance.host == host))
            is not None
        ):
            return None
        try:
            instance = bind_admin_url(db, settings, user, public_url)
        except WorkspaceUrlError:
            return None
        if instance is not None:
            instance.gateway_port = port
        return instance
    url = auto_workspace_url(settings, user.username)
    if url is None:
        return None
    public_url, host, _ = normalize_dsh_url(url)
    if db.scalar(select(WorkspaceInstance.id).where(WorkspaceInstance.host == host)) is not None:
        return None
    try:
        return bind_admin_url(db, settings, user, public_url)
    except WorkspaceUrlError:
        return None


def configured_instance(db: Session, user: User) -> WorkspaceInstance | None:
    instance = db.scalar(
        select(WorkspaceInstance).where(WorkspaceInstance.user_id == user.id)
    )
    if instance is None or not instance.public_url:
        return None
    return instance


def _revoke_tickets(db: Session, workspace_id: str, now) -> None:
    from sqlalchemy import update

    from hub.models import WorkspaceTicket

    db.execute(
        update(WorkspaceTicket)
        .where(
            WorkspaceTicket.workspace_id == workspace_id,
            WorkspaceTicket.consumed_at.is_(None),
            WorkspaceTicket.revoked_at.is_(None),
        )
        .values(revoked_at=now)
        .execution_options(synchronize_session=False)
    )


def bind_admin_url(
    db: Session, settings: Settings, user: User, url: str | None
) -> WorkspaceInstance | None:
    """Create, update, or clear the workspace mapping for an admin-bound URL."""
    from hub.models import utcnow

    instance = db.scalar(
        select(WorkspaceInstance).where(WorkspaceInstance.user_id == user.id)
    )
    if url is None:
        if instance is not None:
            _revoke_tickets(db, instance.id, utcnow())
            db.delete(instance)
        user.dsh_web_url = None
        return None

    public_url, host, token = normalize_dsh_url(url)
    now = utcnow()
    if instance is None:
        instance = WorkspaceInstance(
            id=new_id(),
            user_id=user.id,
            slug=user.username,
            public_url=public_url,
            host=host,
            status="stopped",
            desired_state="stopped",
        )
        db.add(instance)
        db.flush()
    else:
        host_changed = bool(instance.public_url) and instance.host != host
        instance.public_url = public_url
        instance.host = host
        instance.slug = instance.slug or user.username
        if host_changed:
            instance.token_encrypted = None
            instance.token_version = int(instance.token_version or 0) + 1
            instance.internal_port = None
            instance.gateway_port = None
            instance.applied_api_key_encrypted = None
            instance.applied_base_url = None
            _revoke_tickets(db, instance.id, now)

    if token is not None:
        instance.token_encrypted = encrypt_secret(settings, token)
        instance.token_version = int(instance.token_version or 0) + 1
        instance.applied_api_key_encrypted = None
        instance.applied_base_url = None
        _revoke_tickets(db, instance.id, now)

    user.dsh_web_url = public_url
    return instance
