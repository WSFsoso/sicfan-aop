"""Admin-only third-party plugin governance (P2).

Security model:
  * Hub NEVER imports, executes or spawns plugin code. It verifies bytes,
    Ed25519 signatures and SHA-256 tree digests, enforces an exact
    (name, version, tree_sha256) allowlist and a permission ceiling, and writes
    declarative profile manifests (``dependencies`` + ``dsh.profile.bundles``).
  * Only administrators can manage trust keys, allowlist entries or packages.
  * Install / upgrade / rollback / revoke update DSH profile manifests first and
    then trigger rolling restarts of running DSH instances (DSH loads bundles on
    process start; revoking = removing from manifest + restart).
  * Audit rows (LifecycleAudit via record_workspace_audit) only store hashes and
    package metadata, never file contents, private keys or tokens.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import ipaddress
import json
import os
import re
import shutil
import socket
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from hub.config import Settings, get_settings
from hub.database import SessionLocal, get_db
from hub.dependencies import get_admin
from hub.models import PluginAllowlist, PluginInstallation, PluginTrustKey, User, WorkspaceInstance
from hub.observability import log_event
from hub.supervisor import DshSupervisorError, get_supervisor
from hub.workspace_tickets import record_workspace_audit

router = APIRouter(prefix="/api/v1/admin/plugins", tags=["admin-plugins"])

PACKAGE_NAME_RE = re.compile(r"^(@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*$")
VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+-]{0,63}$")
PERM_RE = re.compile(r"^[a-z0-9][a-z0-9:._-]{0,63}$")
USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{1,64}$")
MAX_FILES = 500
MAX_PACKAGE_BYTES = 20 * 1024 * 1024
EXCLUDED_DIRS = {"node_modules", ".git", "__pycache__"}
EXCLUDED_SUFFIXES = {".pyc"}
EXCLUDED_NAMES = {".DS_Store"}
META_FILENAME = ".aop-package-meta.json"
MAX_BUNDLE_DOWNLOAD_BYTES = 28 * 1024 * 1024
MAX_REDIRECTS = 5
MAX_URL_CHARS = 2048
PLUGIN_DOWNLOAD_TIMEOUT = httpx.Timeout(20.0, connect=5.0)
BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "metadata",
    "metadata.google.internal",
    "instance-data",
}
BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa")
ALLOWED_BUNDLE_CONTENT_TYPES = {
    "",
    "application/json",
    "text/json",
    "application/octet-stream",
    "text/plain",
}
_PLUGIN_UPDATE_LOCK = threading.Lock()
CHECK_STATUS_UP_TO_DATE = "up_to_date"
CHECK_STATUS_UPDATE_AVAILABLE = "update_available"
CHECK_STATUS_BLOCKED = "blocked"
CHECK_STATUS_UPDATED = "updated"
CHECK_STATUS_ERROR = "error"


# --------------------------------------------------------------------- helpers


def key_fingerprint(raw_public_key: bytes) -> str:
    return hashlib.sha256(raw_public_key).hexdigest()[:32]


def decode_b64(value: str, label: str) -> bytes:
    try:
        return base64.b64decode(value.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Invalid base64 for {label}") from exc


def canonical_signing_payload(
    name: str, version: str, tree_sha256: str, permissions: list[str]
) -> bytes:
    payload = {
        "name": name,
        "permissions": sorted(set(permissions)),
        "tree_sha256": tree_sha256,
        "version": version,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )


def is_safe_rel_path(rel: str) -> bool:
    if not rel or "\\" in rel or "\x00" in rel or rel.startswith("/") or ":" in rel:
        return False
    pure = PurePosixPath(rel)
    if pure.is_absolute() or any(part in ("", ".", "..") for part in pure.parts):
        return False
    if any(part in EXCLUDED_DIRS for part in pure.parts):
        return False
    name = pure.parts[-1]
    if name in EXCLUDED_NAMES or name.endswith(tuple(EXCLUDED_SUFFIXES)):
        return False
    return True


def compute_tree_sha256(file_blobs: dict[str, bytes]) -> tuple[str, list[dict[str, Any]]]:
    tree = hashlib.sha256()
    entries: list[dict[str, Any]] = []
    for rel in sorted(file_blobs):
        data = file_blobs[rel]
        digest = hashlib.sha256(data).hexdigest()
        entries.append({"path": rel, "bytes": len(data), "sha256": digest})
        tree.update(f"{rel}:{len(data)}:{digest}\n".encode("utf-8"))
    return tree.hexdigest(), entries


def safe_store_slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", name)


def store_root(settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    if settings.plugin_store_dir.strip():
        return Path(settings.plugin_store_dir).expanduser().resolve()
    if settings.dsh_home_root.strip():
        return Path(settings.dsh_home_root).expanduser().resolve().parent / "managed-plugins"
    return Path("data/managed-plugins").resolve()


def _dir_digest(package_dir: Path) -> tuple[str, list[dict[str, Any]], dict[str, bytes]]:
    blobs: dict[str, bytes] = {}
    for path in package_dir.rglob("*"):
        if not path.is_file() or path.name == META_FILENAME:
            continue
        rel = path.relative_to(package_dir).as_posix()
        if is_safe_rel_path(rel):
            blobs[rel] = path.read_bytes()
    tree_sha, entries = compute_tree_sha256(blobs)
    return tree_sha, entries, blobs


def write_package_atomic(target_dir: Path, blobs: dict[str, bytes], meta: dict[str, Any]) -> None:
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".staging-", dir=str(target_dir.parent)))
    try:
        for rel, data in blobs.items():
            out = tmp / Path(*PurePosixPath(rel).parts)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(data)
        (tmp / META_FILENAME).write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        if target_dir.exists():
            shutil.rmtree(target_dir)
        os.replace(tmp, target_dir)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


# ------------------------------------------------------- DSH profile + restart


def sync_profiles(db: Session, settings: Settings | None = None) -> dict[str, Any]:
    """Write enabled third-party bundles into user DSH profile manifests.

    Only touches package names known to plugin_installations; existing bundles
    such as @deepseek-ai/dsh-base are preserved in their original order.
    """
    settings = settings or get_settings()
    root_value = settings.dsh_home_root.strip()
    if not root_value:
        return {"manifests_updated": 0, "home_root_configured": False}
    home_root = Path(root_value).expanduser().resolve()
    if not home_root.is_dir():
        return {"manifests_updated": 0, "home_root_configured": True}

    rows = db.scalars(select(PluginInstallation)).all()
    managed_names = {row.name for row in rows}
    enabled: dict[str, Path] = {}
    bundle_declared: dict[str, bool] = {}
    for row in rows:
        if row.status != "installed":
            continue
        pkg_dir = Path(row.store_path)
        enabled[row.name] = pkg_dir.resolve()
        try:
            pkg_json = json.loads((pkg_dir / "package.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pkg_json = {}
        bundle_declared[row.name] = bool(
            isinstance(pkg_json, dict)
            and isinstance(pkg_json.get("dsh"), dict)
            and isinstance(pkg_json["dsh"].get("bundle"), dict)
            and pkg_json["dsh"]["bundle"].get("patch")
        )

    updated = 0
    for user in db.scalars(select(User)).all():
        if not USERNAME_RE.fullmatch(user.username):
            continue
        profiles_dir = home_root / user.username / "profiles"
        if not profiles_dir.is_dir():
            continue
        for manifest_path in sorted(profiles_dir.glob("*/package.json")):
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(manifest, dict):
                continue
            dependencies = dict(manifest.get("dependencies") or {})
            dsh = dict(manifest.get("dsh") or {})
            profile = dict(dsh.get("profile") or {})
            bundles = list(profile.get("bundles") or [])
            changed = False
            for name in managed_names:
                if name in dependencies:
                    dependencies.pop(name)
                    changed = True
                while name in bundles:
                    bundles.remove(name)
                    changed = True
            for name, pkg_dir in enabled.items():
                spec = f"file:{pkg_dir.as_posix()}"
                if dependencies.get(name) != spec:
                    dependencies[name] = spec
                    changed = True
                if bundle_declared.get(name, True) and name not in bundles:
                    bundles.append(name)
                    changed = True
            if changed:
                manifest["dependencies"] = dependencies
                profile["bundles"] = bundles
                dsh["profile"] = profile
                manifest["dsh"] = dsh
                tmp_path = manifest_path.with_suffix(".json.aop-tmp")
                tmp_path.write_text(
                    json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
                os.replace(tmp_path, manifest_path)
                updated += 1
    return {"manifests_updated": updated, "home_root_configured": True}


def restart_running_instances(db: Session) -> list[dict[str, Any]]:
    """Rolling restart of running instances so bundle add/remove takes effect."""
    results: list[dict[str, Any]] = []
    rows = db.scalars(
        select(WorkspaceInstance).where(WorkspaceInstance.status == "running")
    ).all()
    sup = get_supervisor()
    for instance in rows:
        user_id = instance.user_id
        try:
            sup.restart_instance(user_id, manual=False)
            results.append({"user_id": user_id, "ok": True})
        except Exception as exc:  # noqa: BLE001 - one failed restart must not block others
            results.append({"user_id": user_id, "ok": False, "error": str(exc)[:200]})
    return results


def _audit(
    db: Session,
    action: str,
    admin: User | None,
    target_id: str,
    metadata: dict[str, Any],
) -> None:
    record_workspace_audit(
        db,
        action,
        actor_type="system" if admin is None else "user",
        actor_id=None if admin is None else admin.id,
        target_id=target_id,
        metadata=metadata,
    )


# -------------------------------------------------------------------- schemas


class TrustKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    public_key: str = Field(min_length=40, max_length=128)


class AllowlistCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    version: str = Field(min_length=1, max_length=64)
    tree_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    allowed_permissions: list[str] = Field(default_factory=list, max_length=32)
    note: str = Field(default="", max_length=500)


class PluginInstallRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    version: str = Field(min_length=1, max_length=64)
    tree_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    permissions: list[str] = Field(default_factory=list, max_length=32)
    files: dict[str, str]
    signature: str = Field(min_length=40, max_length=256)
    key_id: str | None = Field(default=None, max_length=64)
    source_url: str | None = Field(default=None, max_length=MAX_URL_CHARS)
    auto_update: bool | None = None


class PluginUrlPreviewRequest(BaseModel):
    url: str = Field(min_length=8, max_length=MAX_URL_CHARS)


class PluginSettingsUpdate(BaseModel):
    source_url: str | None = Field(default=None, max_length=MAX_URL_CHARS)
    auto_update: bool | None = None


class PluginCheckRequest(BaseModel):
    name: str | None = Field(default=None, max_length=120)


def _validate_permissions(perms: list[str]) -> None:
    if any(not PERM_RE.fullmatch(p) for p in perms):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid permission name")


def _validate_package_payload(
    name: str,
    version: str,
    tree_sha256: str,
    permissions: list[str],
    files: dict[str, str],
) -> tuple[dict[str, bytes], list[dict[str, Any]]]:
    """Validate decoded package files, package.json identity and tree digest.

    Shared by ``POST /install`` and ``POST /preview-url`` so that the preview
    never approves a bundle that install would reject (or vice versa).
    """
    if not PACKAGE_NAME_RE.fullmatch(name) or not VERSION_RE.fullmatch(version):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid package name or version")
    _validate_permissions(permissions)
    if not files or len(files) > MAX_FILES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid file count in package")

    blobs: dict[str, bytes] = {}
    total = 0
    for rel, b64 in files.items():
        if not is_safe_rel_path(rel):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Unsafe or excluded package path: {rel}")
        data = decode_b64(b64, f"files[{rel}]")
        total += len(data)
        if total > MAX_PACKAGE_BYTES:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Package exceeds size limit")
        blobs[rel] = data

    if "package.json" not in blobs:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Package must contain package.json")
    try:
        pkg_json = json.loads(blobs["package.json"].decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid package.json") from exc
    if not isinstance(pkg_json, dict):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid package.json")
    if pkg_json.get("name") != name or pkg_json.get("version") != version:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "package.json name/version mismatch")

    computed_tree, manifest_entries = compute_tree_sha256(blobs)
    if computed_tree != tree_sha256:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "tree_sha256 does not match package files")
    return blobs, manifest_entries


def _parse_bundle_request(payload: dict[str, Any]) -> PluginInstallRequest:
    if not isinstance(payload, dict):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Plugin bundle must be a JSON object")
    keys = ("name", "version", "tree_sha256", "permissions", "files", "signature", "key_id")
    try:
        return PluginInstallRequest(**{key: payload[key] for key in keys if key in payload})
    except ValidationError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid plugin bundle structure") from exc


def _bundle_public_key_bytes(public_key: str | None) -> bytes | None:
    if not public_key or not isinstance(public_key, str):
        return None
    try:
        raw = base64.b64decode(public_key.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError, ValueError):
        return None
    return raw if len(raw) == 32 else None


def _verify_ed25519(public_key_b64: str, signature_b64: str, payload: bytes) -> bool:
    raw_pub = _bundle_public_key_bytes(public_key_b64)
    if raw_pub is None:
        return False
    try:
        signature = base64.b64decode(signature_b64.encode("ascii"), validate=True)
        Ed25519PublicKey.from_public_bytes(raw_pub).verify(signature, payload)
        return True
    except (InvalidSignature, ValueError, binascii.Error, UnicodeEncodeError):
        return False


def _is_public_ip(raw_ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(raw_ip)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    ):
        return False
    return bool(addr.is_global)


def _parse_download_url(url: str) -> str:
    if not isinstance(url, str):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid URL")
    candidate = url.strip()
    if not candidate or len(candidate) > MAX_URL_CHARS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "URL is empty or too long")
    try:
        parts = urlsplit(candidate)
        parts.port  # noqa: B018 - raises ValueError on malformed ports
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid URL") from exc
    if parts.scheme not in ("http", "https"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Only http and https URLs are supported")
    if parts.username is not None or parts.password is not None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "URL must not include credentials")
    if not parts.hostname:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "URL is missing a host")
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", parts.query, ""))


def _resolve_public_host(host: str) -> list[str]:
    host_clean = (host or "").strip().rstrip(".").lower()
    if not host_clean:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "URL is missing a host")
    if host_clean in BLOCKED_HOSTNAMES or host_clean.endswith(BLOCKED_HOST_SUFFIXES):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "URL host is not allowed")
    try:
        infos = socket.getaddrinfo(host_clean, None, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unable to resolve URL host") from exc
    addresses = sorted({str(info[4][0]) for info in infos if info[4]})
    if not addresses:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unable to resolve URL host")
    for address in addresses:
        if not _is_public_ip(address):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "URL host resolves to a non-public address"
            )
    return addresses


def _verify_connected_peer(response: httpx.Response) -> None:
    """Best-effort guard against DNS rebinding after the connection is open."""
    stream = response.extensions.get("network_stream")
    if stream is None:
        return
    try:
        peer = stream.get_extra_info("server_addr")
    except Exception:  # noqa: BLE001 - extension is optional
        return
    if isinstance(peer, tuple) and peer:
        if not _is_public_ip(str(peer[0])):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "URL connection resolved to a non-public address"
            )


def download_bundle_json(url: str) -> tuple[dict[str, Any], str]:
    """Download a plugin bundle JSON document from an admin-supplied http(s) URL.

    SSRF controls: only http/https, no credentials in URL, every DNS answer and
    redirect hop must be public (no loopback/private/link-local/metadata and no
    local/internal hostnames), max redirects, strict timeout, decompressed body
    capped at MAX_BUNDLE_DOWNLOAD_BYTES, no cookies/auth headers and no ambient
    proxy environment. Only JSON objects are accepted.
    """
    current_url = _parse_download_url(url)
    headers = {
        "User-Agent": "SicFAN-Hub-PluginFetcher/1.0",
        "Accept": "application/json, text/plain;q=0.5, */*;q=0.1",
        "Accept-Encoding": "identity",
    }
    raw = b""
    with httpx.Client(
        timeout=PLUGIN_DOWNLOAD_TIMEOUT, follow_redirects=False, headers=headers, trust_env=False
    ) as client:
        redirects = 0
        while True:
            parts = urlsplit(current_url)
            _resolve_public_host(parts.hostname or "")
            try:
                with client.stream("GET", current_url) as response:
                    _verify_connected_peer(response)
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("location")
                        redirects += 1
                        if redirects > MAX_REDIRECTS:
                            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Too many redirects")
                        if not location:
                            raise HTTPException(
                                status.HTTP_400_BAD_REQUEST, "Redirect missing Location header"
                            )
                        current_url = _parse_download_url(urljoin(current_url, location))
                        continue
                    if response.status_code != 200:
                        raise HTTPException(
                            status.HTTP_400_BAD_REQUEST,
                            f"Download failed with HTTP {response.status_code}",
                        )
                    content_type = (
                        response.headers.get("content-type", "").split(";")[0].strip().lower()
                    )
                    if content_type not in ALLOWED_BUNDLE_CONTENT_TYPES:
                        raise HTTPException(
                            status.HTTP_400_BAD_REQUEST, "URL did not return a JSON document"
                        )
                    declared_length = response.headers.get("content-length")
                    if declared_length:
                        try:
                            if int(declared_length) > MAX_BUNDLE_DOWNLOAD_BYTES:
                                raise HTTPException(
                                    status.HTTP_413_CONTENT_TOO_LARGE,
                                    "Plugin bundle exceeds download size limit",
                                )
                        except ValueError:
                            pass
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_BUNDLE_DOWNLOAD_BYTES:
                            raise HTTPException(
                                status.HTTP_413_CONTENT_TOO_LARGE,
                                "Plugin bundle exceeds download size limit",
                            )
                    raw = bytes(body)
                    break
            except HTTPException:
                raise
            except httpx.HTTPError as exc:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST, "Failed to download plugin bundle from URL"
                ) from exc

    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Downloaded plugin bundle is not valid JSON"
        ) from exc
    if not isinstance(payload, dict):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Downloaded plugin bundle must be a JSON object"
        )
    return payload, current_url


def _preview_bundle(
    db: Session,
    body: PluginInstallRequest,
    extra_public_key: Any,
    *,
    package: tuple[dict[str, bytes], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    if package is None:
        blobs, _manifest_entries = _validate_package_payload(
            body.name, body.version, body.tree_sha256, body.permissions, body.files
        )
    else:
        blobs, _manifest_entries = package
    total_bytes = sum(len(blob) for blob in blobs.values())
    signing_bytes = canonical_signing_payload(
        body.name, body.version, body.tree_sha256, body.permissions
    )
    bundle_public_key = _bundle_public_key_bytes(
        extra_public_key if isinstance(extra_public_key, str) else None
    )
    bundle_public_key_b64 = (
        base64.b64encode(bundle_public_key).decode("ascii") if bundle_public_key else ""
    )

    declared_key_id = body.key_id or (
        key_fingerprint(bundle_public_key) if bundle_public_key else None
    )
    trust = None
    if declared_key_id:
        trust = db.scalar(select(PluginTrustKey).where(PluginTrustKey.key_id == declared_key_id))

    signature_valid = False
    public_key_matches = True
    key_status = "unknown"
    key_name: str | None = None
    public_key_b64 = bundle_public_key_b64
    if trust is not None:
        key_name = trust.name
        public_key_b64 = trust.public_key
        key_status = "revoked" if trust.revoked else "trusted"
        signature_valid = _verify_ed25519(trust.public_key, body.signature, signing_bytes)
        if bundle_public_key is not None and key_fingerprint(bundle_public_key) != trust.key_id:
            public_key_matches = False
            signature_valid = False
    elif bundle_public_key is not None:
        expected_key_id = key_fingerprint(bundle_public_key)
        if declared_key_id and declared_key_id != expected_key_id:
            public_key_matches = False
        else:
            declared_key_id = expected_key_id
            signature_valid = _verify_ed25519(
                bundle_public_key_b64, body.signature, signing_bytes
            )

    permission_set = sorted(set(body.permissions))
    reasons: list[str] = []
    can_install = True
    if key_status == "revoked":
        can_install = False
        reasons.append("信任公钥已吊销，禁止安装")
    if not signature_valid:
        can_install = False
        if key_status == "unknown" and not bundle_public_key_b64:
            reasons.append("未知公钥且包内未提供公钥，无法验证签名")
        elif not public_key_matches:
            reasons.append("包内公钥与 key_id 或已信任公钥不匹配")
        else:
            reasons.append("签名校验失败")

    allow = db.scalar(
        select(PluginAllowlist).where(
            PluginAllowlist.name == body.name,
            PluginAllowlist.version == body.version,
            PluginAllowlist.tree_sha256 == body.tree_sha256,
            PluginAllowlist.active.is_(True),
        )
    )
    extra_permissions: list[str] = []
    allowed_permissions: list[str] = []
    if allow is None:
        allow_matched = False
        needs_allowlist = True
    else:
        allow_matched = True
        needs_allowlist = False
        allowed_permissions = sorted(set(allow.allowed_permissions or []))
        extra_permissions = sorted(set(permission_set) - set(allowed_permissions))
        if extra_permissions:
            can_install = False
            reasons.append(f"申请权限超出白名单上限：{', '.join(extra_permissions)}")

    installed = db.scalar(select(PluginInstallation).where(PluginInstallation.name == body.name))
    installed_summary = (
        {
            "version": installed.version,
            "status": installed.status,
            "previous_version": installed.previous_version,
            "source_url": installed.source_url or "",
            "auto_update": bool(installed.auto_update),
        }
        if installed is not None
        else None
    )
    is_upgrade = bool(installed is not None and installed.version != body.version)
    needs_trust_key = key_status == "unknown" and signature_valid and bool(public_key_b64)

    return {
        "name": body.name,
        "version": body.version,
        "permissions": permission_set,
        "file_count": len(blobs),
        "total_bytes": total_bytes,
        "tree_sha256": body.tree_sha256,
        "key_id": declared_key_id,
        "key_name": key_name,
        "public_key": public_key_b64,
        "bundle_public_key": bundle_public_key_b64,
        "public_key_matches": public_key_matches,
        "signature_valid": signature_valid,
        "trust": {
            "status": key_status,
            "key_id": declared_key_id,
            "name": key_name,
            "public_key": public_key_b64,
        },
        "allowlist": {
            "matched": allow_matched,
            "entry_id": allow.id if allow is not None else None,
            "allowed_permissions": allowed_permissions,
            "extra_permissions": extra_permissions,
            "needs_entry": needs_allowlist,
        },
        "needs": {"trust_key": needs_trust_key, "allowlist": needs_allowlist},
        "can_install": can_install,
        "blocking_reasons": reasons,
        "installed": installed_summary,
        "is_upgrade": is_upgrade,
        "bundle": {
            "name": body.name,
            "version": body.version,
            "tree_sha256": body.tree_sha256,
            "permissions": body.permissions,
            "files": body.files,
            "signature": body.signature,
            "key_id": declared_key_id,
        },
    }


def _overview(db: Session) -> dict[str, Any]:
    keys = db.scalars(select(PluginTrustKey).order_by(PluginTrustKey.created_at)).all()
    allow = db.scalars(select(PluginAllowlist).order_by(PluginAllowlist.name)).all()
    installs = db.scalars(select(PluginInstallation).order_by(PluginInstallation.name)).all()
    return {
        "trust_keys": [
            {
                "id": k.id,
                "key_id": k.key_id,
                "name": k.name,
                "public_key": k.public_key,
                "revoked": k.revoked,
                "created_at": k.created_at.isoformat() if k.created_at else None,
            }
            for k in keys
        ],
        "allowlist": [
            {
                "id": a.id,
                "name": a.name,
                "version": a.version,
                "tree_sha256": a.tree_sha256,
                "allowed_permissions": list(a.allowed_permissions or []),
                "note": a.note,
                "active": a.active,
            }
            for a in allow
        ],
        "installations": [
            {
                "id": i.id,
                "name": i.name,
                "version": i.version,
                "previous_version": i.previous_version,
                "tree_sha256": i.tree_sha256,
                "status": i.status,
                "permissions": list(i.permissions or []),
                "key_id": i.key_id,
                "store_path": i.store_path,
                "file_count": len(i.files_manifest or []),
                "source_url": i.source_url or "",
                "auto_update": bool(i.auto_update),
                "last_checked_at": i.last_checked_at.isoformat() if i.last_checked_at else None,
                "last_check_status": i.last_check_status or "",
                "last_check_error": i.last_check_error or "",
                "available_version": i.available_version,
                "available_tree_sha256": i.available_tree_sha256,
                "available_permissions": sorted(set(i.available_permissions or [])),
                "updated_at": i.updated_at.isoformat() if i.updated_at else None,
            }
            for i in installs
        ],
    }


# --------------------------------------------- installation + auto-update core


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _numeric_version_tuple(version: str) -> tuple[int, ...] | None:
    if not re.fullmatch(r"\d+(?:\.\d+)*", version):
        return None
    return tuple(int(part) for part in version.split("."))


def _is_version_downgrade(candidate: str, current: str) -> bool:
    candidate_tuple = _numeric_version_tuple(candidate)
    current_tuple = _numeric_version_tuple(current)
    if candidate_tuple is None or current_tuple is None:
        return False
    length = max(len(candidate_tuple), len(current_tuple))
    return candidate_tuple + (0,) * (length - len(candidate_tuple)) < current_tuple + (
        0,
    ) * (length - len(current_tuple))


def _url_host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "")[:120]
    except ValueError:
        return ""


def _commit_installation(
    db: Session,
    body: PluginInstallRequest,
    matched_key_id: str,
    blobs: dict[str, bytes],
    manifest_entries: list[dict[str, Any]],
    *,
    actor_id: str | None,
    audit_action: str | None = None,
    audit_extra: dict[str, Any] | None = None,
    source_url: str | None = None,
    auto_update: bool | None = None,
    check_status: str | None = None,
    check_error: str | None = None,
    checked_at: datetime | None = None,
) -> dict[str, Any]:
    """Persist a validated package, sync profiles, restart instances and audit."""
    settings = get_settings()
    target_dir = (
        store_root(settings) / "packages" / safe_store_slug(body.name) / body.version
    ).resolve()
    existing = db.scalar(select(PluginInstallation).where(PluginInstallation.name == body.name))
    previous_version = existing.version if existing is not None else None
    is_upgrade = existing is not None and existing.version != body.version
    meta = {
        "name": body.name,
        "version": body.version,
        "tree_sha256": body.tree_sha256,
        "permissions": sorted(set(body.permissions)),
        "key_id": matched_key_id,
    }
    write_package_atomic(target_dir, blobs, meta)

    if existing is None:
        inst = PluginInstallation(
            name=body.name,
            version=body.version,
            previous_version=None,
            tree_sha256=body.tree_sha256,
            status="installed",
            permissions=meta["permissions"],
            files_manifest=manifest_entries,
            key_id=matched_key_id,
            store_path=str(target_dir),
            installed_by=actor_id,
            source_url=source_url or "",
            auto_update=bool(auto_update),
            available_permissions=[],
        )
        db.add(inst)
    else:
        inst = existing
        inst.version = body.version
        inst.previous_version = (
            previous_version
            if previous_version and previous_version != body.version
            else inst.previous_version
        )
        inst.tree_sha256 = body.tree_sha256
        inst.status = "installed"
        inst.permissions = meta["permissions"]
        inst.files_manifest = manifest_entries
        inst.key_id = matched_key_id
        inst.store_path = str(target_dir)
        if actor_id is not None:
            inst.installed_by = actor_id
        if source_url is not None:
            inst.source_url = source_url
        if auto_update is not None:
            inst.auto_update = bool(auto_update)

    inst.available_version = None
    inst.available_tree_sha256 = None
    inst.available_permissions = []
    if check_status is not None:
        inst.last_check_status = check_status
    if check_error is not None:
        inst.last_check_error = check_error
    if checked_at is not None:
        inst.last_checked_at = checked_at
    db.commit()
    sync_result = sync_profiles(db, settings)
    restarts = restart_running_instances(db)
    restarted_ok = sum(1 for r in restarts if r["ok"])
    action = audit_action or ("plugin.upgrade" if is_upgrade else "plugin.install")
    details = {
        "name": body.name,
        "version": body.version,
        "tree": body.tree_sha256[:16],
        "permissions": meta["permissions"],
        "manifests_updated": sync_result["manifests_updated"],
        "instances_restarted": restarted_ok,
    }
    if audit_extra:
        details.update(audit_extra)
    if actor_id is None:
        record_workspace_audit(
            db, action, actor_type="system", target_id=inst.id, metadata=details
        )
    else:
        record_workspace_audit(
            db,
            action,
            actor_type="user",
            actor_id=actor_id,
            target_id=inst.id,
            metadata=details,
        )
    db.commit()
    return {
        "name": inst.name,
        "version": inst.version,
        "previous_version": inst.previous_version,
        "status": inst.status,
        "tree_sha256": inst.tree_sha256,
        "key_id": inst.key_id,
        "permissions": inst.permissions,
        "source_url": inst.source_url or "",
        "auto_update": bool(inst.auto_update),
        "sync": sync_result,
        "restarts": restarts,
    }


def _record_check_state(
    db: Session,
    inst: PluginInstallation,
    *,
    status_value: str,
    error: str,
    checked_at: datetime,
    candidate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    inst.last_checked_at = checked_at
    inst.last_check_status = status_value
    inst.last_check_error = error[:240]
    if candidate is None:
        inst.available_version = None
        inst.available_tree_sha256 = None
        inst.available_permissions = []
    else:
        inst.available_version = candidate.get("version")
        inst.available_tree_sha256 = candidate.get("tree_sha256")
        inst.available_permissions = sorted(set(candidate.get("permissions") or []))
    db.commit()
    return {
        "name": inst.name,
        "status": status_value,
        "current_version": inst.version,
        "candidate_version": inst.available_version,
        "error": inst.last_check_error,
        "updated": status_value == CHECK_STATUS_UPDATED,
        "source_url": inst.source_url or "",
    }


def _block_candidate(
    db: Session,
    inst: PluginInstallation,
    body: PluginInstallRequest,
    reason: str,
    checked_at: datetime,
) -> dict[str, Any]:
    return _record_check_state(
        db,
        inst,
        status_value=CHECK_STATUS_BLOCKED,
        error=reason,
        checked_at=checked_at,
        candidate={
            "version": body.version,
            "tree_sha256": body.tree_sha256,
            "permissions": body.permissions,
        },
    )


def check_plugin_source(
    db: Session,
    inst: PluginInstallation,
    *,
    apply_auto: bool,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Download and validate ``inst.source_url``; optionally apply a safe upgrade.

    Auto-apply rules: new version (not a downgrade, same version with changed
    tree is blocked), valid signature from the same trusted non-revoked key as
    the currently installed package, and permissions within the union of active
    allowlist ceilings for this plugin. Only then is a new allowlist entry added
    and the package installed; every other outcome is recorded on the row and
    requires an administrator to confirm via the link preview flow.
    """
    with _PLUGIN_UPDATE_LOCK:
        checked_at = now or datetime.now(timezone.utc)
        if not (inst.source_url or "").strip():
            return _record_check_state(
                db,
                inst,
                status_value=CHECK_STATUS_ERROR,
                error="未配置来源链接",
                checked_at=checked_at,
            )
        try:
            payload, _resolved_url = download_bundle_json(inst.source_url)
            body = _parse_bundle_request(payload)
            blobs, manifest_entries = _validate_package_payload(
                body.name, body.version, body.tree_sha256, body.permissions, body.files
            )
            preview = _preview_bundle(
                db, body, payload.get("public_key"), package=(blobs, manifest_entries)
            )
        except HTTPException as exc:
            return _record_check_state(
                db,
                inst,
                status_value=CHECK_STATUS_ERROR,
                error=str(exc.detail),
                checked_at=checked_at,
            )
        except Exception as exc:  # noqa: BLE001 - worker reports any failure on the row
            return _record_check_state(
                db,
                inst,
                status_value=CHECK_STATUS_ERROR,
                error=f"{type(exc).__name__}: {exc}",
                checked_at=checked_at,
            )

        if body.name != inst.name:
            return _block_candidate(
                db, inst, body, "来源链接返回的包名与已安装插件不一致", checked_at
            )
        if body.version == inst.version and body.tree_sha256 == inst.tree_sha256:
            return _record_check_state(
                db,
                inst,
                status_value=CHECK_STATUS_UP_TO_DATE,
                error="",
                checked_at=checked_at,
            )
        if body.version == inst.version:
            return _block_candidate(
                db, inst, body, "同一版本内容发生变化，需人工确认", checked_at
            )
        if _is_version_downgrade(body.version, inst.version):
            return _block_candidate(
                db, inst, body, "候选版本低于当前已安装版本", checked_at
            )
        if preview["trust"]["status"] != "trusted" or not preview["signature_valid"]:
            reason = (preview.get("blocking_reasons") or ["签名校验失败"])[0]
            return _block_candidate(
                db, inst, body, f"自动更新已阻止：{reason}", checked_at
            )
        if preview["key_id"] != inst.key_id:
            return _block_candidate(
                db,
                inst,
                body,
                "新版本签名公钥与当前安装不一致，需人工确认",
                checked_at,
            )

        allow_rows = db.scalars(
            select(PluginAllowlist).where(
                PluginAllowlist.name == inst.name,
                PluginAllowlist.active.is_(True),
            )
        ).all()
        if not allow_rows:
            return _block_candidate(
                db, inst, body, "没有有效的白名单授权上限，需人工确认", checked_at
            )
        ceiling: set[str] = set()
        for row in allow_rows:
            ceiling.update(row.allowed_permissions or [])
        extra_permissions = sorted(set(body.permissions) - ceiling)
        if extra_permissions:
            return _block_candidate(
                db,
                inst,
                body,
                f"新版本申请权限超出已批准上限：{', '.join(extra_permissions)}，需人工确认",
                checked_at,
            )
        exact_allow = db.scalar(
            select(PluginAllowlist).where(
                PluginAllowlist.name == body.name,
                PluginAllowlist.version == body.version,
                PluginAllowlist.tree_sha256 == body.tree_sha256,
                PluginAllowlist.active.is_(True),
            )
        )
        if exact_allow is not None:
            missing = sorted(
                set(body.permissions) - set(exact_allow.allowed_permissions or [])
            )
            if missing:
                return _block_candidate(
                    db,
                    inst,
                    body,
                    f"现有白名单条目权限不足：{', '.join(missing)}，需人工确认",
                    checked_at,
                )

        if not apply_auto:
            return _record_check_state(
                db,
                inst,
                status_value=CHECK_STATUS_UPDATE_AVAILABLE,
                error="",
                checked_at=checked_at,
                candidate={
                    "version": body.version,
                    "tree_sha256": body.tree_sha256,
                    "permissions": body.permissions,
                },
            )

        old_version = inst.version
        source_url = inst.source_url
        try:
            if exact_allow is None:
                entry = PluginAllowlist(
                    name=body.name,
                    version=body.version,
                    tree_sha256=body.tree_sha256,
                    allowed_permissions=sorted(set(body.permissions)),
                    note=f"自动更新：{_url_host(source_url)}"[:500],
                    active=True,
                    created_by=None,
                )
                db.add(entry)
                db.flush()
                _audit(
                    db,
                    "plugin.allowlist.add",
                    None,
                    entry.id,
                    {
                        "name": body.name,
                        "version": body.version,
                        "tree": body.tree_sha256[:16],
                        "auto": True,
                    },
                )
            committed = _commit_installation(
                db,
                body,
                preview["key_id"],
                blobs,
                manifest_entries,
                actor_id=None,
                audit_action="plugin.auto_upgrade",
                audit_extra={"auto": True, "from_version": old_version},
                source_url=source_url,
                auto_update=True,
                check_status=CHECK_STATUS_UPDATED,
                check_error="",
                checked_at=checked_at,
            )
        except Exception as exc:  # noqa: BLE001 - keep old install intact on any failure
            db.rollback()
            refreshed = db.scalar(
                select(PluginInstallation).where(PluginInstallation.name == inst.name)
            )
            if refreshed is None:
                return {
                    "name": inst.name,
                    "status": CHECK_STATUS_ERROR,
                    "current_version": old_version,
                    "candidate_version": body.version,
                    "error": f"升级失败：{type(exc).__name__}: {exc}"[:240],
                    "updated": False,
                    "source_url": source_url,
                }
            result = _record_check_state(
                db,
                refreshed,
                status_value=CHECK_STATUS_ERROR,
                error=f"升级失败：{type(exc).__name__}: {exc}",
                checked_at=checked_at,
                candidate={
                    "version": body.version,
                    "tree_sha256": body.tree_sha256,
                    "permissions": body.permissions,
                },
            )
            return result
        return {
            "name": committed["name"],
            "status": CHECK_STATUS_UPDATED,
            "current_version": committed["version"],
            "candidate_version": body.version,
            "from_version": old_version,
            "error": "",
            "updated": True,
            "source_url": source_url,
        }


def process_due_plugin_updates(now: datetime | None = None) -> list[dict[str, Any]]:
    """Check auto-update plugins whose last check is older than the interval."""
    checked_at = now or datetime.now(timezone.utc)
    interval = max(60, int(get_settings().plugin_update_check_seconds))
    results: list[dict[str, Any]] = []
    with SessionLocal() as db:
        rows = db.scalars(
            select(PluginInstallation)
            .where(
                PluginInstallation.auto_update.is_(True),
                PluginInstallation.source_url != "",
                PluginInstallation.status == "installed",
            )
            .order_by(PluginInstallation.name)
        ).all()
        for inst in rows:
            last = inst.last_checked_at
            if last is not None and _as_utc(last) + timedelta(seconds=interval) > checked_at:
                continue
            results.append(check_plugin_source(db, inst, apply_auto=True, now=checked_at))
    if results:
        log_event(
            "plugin.update.check",
            checked=len(results),
            updated=sum(1 for item in results if item.get("updated")),
            blocked=sum(
                1 for item in results if item.get("status") == CHECK_STATUS_BLOCKED
            ),
            errors=sum(
                1 for item in results if item.get("status") == CHECK_STATUS_ERROR
            ),
        )
    return results


# -------------------------------------------------------------------- routes


@router.get("")
def list_plugins(admin: User = Depends(get_admin), db: Session = Depends(get_db)) -> dict[str, Any]:
    return _overview(db)


@router.post("/trust-keys", status_code=status.HTTP_201_CREATED)
def add_trust_key(
    body: TrustKeyCreate,
    admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    raw = decode_b64(body.public_key, "public_key")
    if len(raw) != 32:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Ed25519 public key must be 32 bytes")
    try:
        Ed25519PublicKey.from_public_bytes(raw)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid Ed25519 public key") from exc
    key_id = key_fingerprint(raw)
    existing = db.scalar(select(PluginTrustKey).where(PluginTrustKey.key_id == key_id))
    if existing is not None:
        if existing.revoked:
            existing.revoked = False
            existing.name = body.name
            db.commit()
        return {"key_id": key_id, "name": existing.name, "revived": True}
    row = PluginTrustKey(
        key_id=key_id,
        name=body.name,
        public_key=body.public_key,
        created_by=admin.id,
    )
    db.add(row)
    _audit(db, "plugin.trust.add", admin, key_id, {"key_id": key_id, "name": body.name})
    db.commit()
    return {"key_id": key_id, "name": body.name, "revived": False}


@router.delete("/trust-keys/{key_id}")
def revoke_trust_key(
    key_id: str,
    admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    row = db.scalar(select(PluginTrustKey).where(PluginTrustKey.key_id == key_id))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Trust key not found")
    row.revoked = True
    _audit(db, "plugin.trust.revoke", admin, key_id, {"key_id": key_id})
    db.commit()
    return {"key_id": key_id, "revoked": True}


@router.post("/allowlist", status_code=status.HTTP_201_CREATED)
def add_allowlist(
    body: AllowlistCreate,
    admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if not PACKAGE_NAME_RE.fullmatch(body.name) or not VERSION_RE.fullmatch(body.version):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid package name or version")
    _validate_permissions(body.allowed_permissions)
    row = PluginAllowlist(
        name=body.name,
        version=body.version,
        tree_sha256=body.tree_sha256,
        allowed_permissions=sorted(set(body.allowed_permissions)),
        note=body.note,
        active=True,
        created_by=admin.id,
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Allowlist entry already exists") from exc
    _audit(
        db,
        "plugin.allowlist.add",
        admin,
        row.id,
        {"name": body.name, "version": body.version, "tree": body.tree_sha256[:16]},
    )
    db.commit()
    return {"id": row.id, "name": row.name, "version": row.version, "tree_sha256": row.tree_sha256}


@router.delete("/allowlist/{entry_id}")
def delete_allowlist(
    entry_id: str,
    admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    row = db.get(PluginAllowlist, entry_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Allowlist entry not found")
    meta = {"name": row.name, "version": row.version, "tree": row.tree_sha256[:16]}
    db.delete(row)
    _audit(db, "plugin.allowlist.remove", admin, entry_id, meta)
    db.commit()
    return {"removed": True}


@router.post("/preview-url")
def preview_plugin_url(
    body: PluginUrlPreviewRequest,
    admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    payload, source_url = download_bundle_json(body.url)
    bundle_request = _parse_bundle_request(payload)
    result = _preview_bundle(db, bundle_request, payload.get("public_key"))
    result["requested_url"] = _parse_download_url(body.url)
    result["source_url"] = source_url
    return result


@router.post("/check-updates")
def check_plugin_updates(
    body: PluginCheckRequest | None = None,
    admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    name = (body.name or "").strip() if body else ""
    if name:
        inst = db.scalar(select(PluginInstallation).where(PluginInstallation.name == name))
        if inst is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Plugin installation not found")
        if inst.status != "installed":
            raise HTTPException(status.HTTP_409_CONFLICT, "Plugin is not installed")
        if not (inst.source_url or "").strip():
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Plugin has no source URL configured")
        rows = [inst]
    else:
        rows = db.scalars(
            select(PluginInstallation)
            .where(
                PluginInstallation.status == "installed",
                PluginInstallation.source_url != "",
            )
            .order_by(PluginInstallation.name)
        ).all()
    now = datetime.now(timezone.utc)
    results = [
        check_plugin_source(db, inst, apply_auto=bool(inst.auto_update), now=now)
        for inst in rows
    ]
    return {"results": results}


@router.post("/install")
def install_plugin(
    body: PluginInstallRequest,
    admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    blobs, manifest_entries = _validate_package_payload(
        body.name, body.version, body.tree_sha256, body.permissions, body.files
    )

    # Ed25519 signature check against non-revoked trust keys.
    query = select(PluginTrustKey).where(PluginTrustKey.revoked.is_(False))
    if body.key_id:
        query = query.where(PluginTrustKey.key_id == body.key_id)
    trust_rows = db.scalars(query).all()
    if not trust_rows:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No active trust key available")
    signing_bytes = canonical_signing_payload(body.name, body.version, body.tree_sha256, body.permissions)
    sig_bytes = decode_b64(body.signature, "signature")
    matched_key: PluginTrustKey | None = None
    for trust in trust_rows:
        try:
            pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(trust.public_key))
            pub.verify(sig_bytes, signing_bytes)
            matched_key = trust
            break
        except (InvalidSignature, ValueError, binascii.Error):
            continue
    if matched_key is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Signature verification failed")

    # Exact source whitelist (name + version + tree) and permission ceiling.
    allow = db.scalar(
        select(PluginAllowlist).where(
            PluginAllowlist.name == body.name,
            PluginAllowlist.version == body.version,
            PluginAllowlist.tree_sha256 == body.tree_sha256,
            PluginAllowlist.active.is_(True),
        )
    )
    if allow is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Package version is not in the allowlist")
    extra_perms = set(body.permissions) - set(allow.allowed_permissions or [])
    if extra_perms:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            f"Requested permissions exceed allowlist: {sorted(extra_perms)}",
        )

    source_url = _parse_download_url(body.source_url) if body.source_url else None
    existing = db.scalar(select(PluginInstallation).where(PluginInstallation.name == body.name))
    effective_source = (
        source_url
        if source_url is not None
        else ((existing.source_url or "") if existing is not None else "")
    )
    if body.auto_update is True and not effective_source:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Auto-update requires a source URL"
        )
    return _commit_installation(
        db,
        body,
        matched_key.key_id,
        blobs,
        manifest_entries,
        actor_id=admin.id,
        source_url=source_url,
        auto_update=body.auto_update,
        check_status="",
        check_error="",
    )


@router.post("/{name}/settings")
def update_plugin_settings(
    name: str,
    body: PluginSettingsUpdate,
    admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    inst = db.scalar(select(PluginInstallation).where(PluginInstallation.name == name))
    if inst is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Plugin installation not found")
    new_source = inst.source_url or ""
    if body.source_url is not None:
        raw = body.source_url.strip()
        new_source = _parse_download_url(raw) if raw else ""
    new_auto = bool(inst.auto_update) if body.auto_update is None else bool(body.auto_update)
    if new_auto and not new_source:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Auto-update requires a source URL"
        )
    source_changed = new_source != (inst.source_url or "")
    inst.source_url = new_source
    inst.auto_update = new_auto
    if source_changed:
        inst.available_version = None
        inst.available_tree_sha256 = None
        inst.available_permissions = []
        inst.last_check_status = ""
        inst.last_check_error = ""
        inst.last_checked_at = None
    _audit(
        db,
        "plugin.settings.update",
        admin,
        inst.id,
        {
            "name": inst.name,
            "auto_update": bool(inst.auto_update),
            "source_set": bool(inst.source_url),
            "source_host": _url_host(inst.source_url),
        },
    )
    db.commit()
    return {
        "name": inst.name,
        "source_url": inst.source_url or "",
        "auto_update": bool(inst.auto_update),
        "last_check_status": inst.last_check_status or "",
        "last_check_error": inst.last_check_error or "",
    }


@router.post("/{name}/apply-update")
def apply_plugin_update(
    name: str,
    admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    inst = db.scalar(select(PluginInstallation).where(PluginInstallation.name == name))
    if inst is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Plugin installation not found")
    if inst.status != "installed":
        raise HTTPException(status.HTTP_409_CONFLICT, "Plugin is not installed")
    if not (inst.source_url or "").strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Plugin has no source URL configured")
    result = check_plugin_source(db, inst, apply_auto=True)
    if result["status"] in (CHECK_STATUS_UPDATED, CHECK_STATUS_UP_TO_DATE):
        return result
    raise HTTPException(
        status.HTTP_409_CONFLICT, result.get("error") or "Plugin update is not available"
    )


@router.post("/{name}/revoke")
def revoke_plugin(
    name: str,
    admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    inst = db.scalar(select(PluginInstallation).where(PluginInstallation.name == name))
    if inst is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Plugin installation not found")
    inst.status = "revoked"
    db.commit()
    sync_result = sync_profiles(db)
    restarts = restart_running_instances(db)
    _audit(
        db,
        "plugin.revoke",
        admin,
        inst.id,
        {"name": name, "version": inst.version, "manifests_updated": sync_result["manifests_updated"]},
    )
    db.commit()
    return {
        "name": inst.name,
        "version": inst.version,
        "status": inst.status,
        "sync": sync_result,
        "restarts": restarts,
    }


@router.post("/{name}/rollback")
def rollback_plugin(
    name: str,
    admin: User = Depends(get_admin),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    inst = db.scalar(select(PluginInstallation).where(PluginInstallation.name == name))
    if inst is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Plugin installation not found")
    target_version = inst.previous_version
    if not target_version or target_version == inst.version:
        raise HTTPException(status.HTTP_409_CONFLICT, "No previous version available for rollback")
    target_dir = (store_root() / "packages" / safe_store_slug(name) / target_version).resolve()
    meta_path = target_dir / META_FILENAME
    if not meta_path.is_file():
        raise HTTPException(status.HTTP_409_CONFLICT, "Previous version files are not retained")
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "Corrupt package metadata") from exc
    actual_tree, manifest_entries, _ = _dir_digest(target_dir)
    if actual_tree != meta.get("tree_sha256"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Previous version files failed integrity check")

    # Verify previous version is still allowlisted before re-enabling it.
    allow = db.scalar(
        select(PluginAllowlist).where(
            PluginAllowlist.name == name,
            PluginAllowlist.version == target_version,
            PluginAllowlist.tree_sha256 == actual_tree,
            PluginAllowlist.active.is_(True),
        )
    )
    if allow is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Previous version is no longer allowlisted")

    old_version = inst.version
    inst.version = target_version
    inst.previous_version = old_version
    inst.tree_sha256 = actual_tree
    inst.status = "installed"
    inst.permissions = list(meta.get("permissions") or [])
    inst.files_manifest = manifest_entries
    inst.store_path = str(target_dir)
    db.commit()
    sync_result = sync_profiles(db)
    restarts = restart_running_instances(db)
    _audit(
        db,
        "plugin.rollback",
        admin,
        inst.id,
        {"name": name, "version": target_version, "from_version": old_version},
    )
    db.commit()
    return {
        "name": inst.name,
        "version": inst.version,
        "previous_version": inst.previous_version,
        "status": inst.status,
        "tree_sha256": inst.tree_sha256,
        "sync": sync_result,
        "restarts": restarts,
    }
