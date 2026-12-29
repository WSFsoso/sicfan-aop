"""Runtime system settings: SMTP authorization, public link base URL and
link-base candidates for different network topologies.

Values set in the console live in ``system_settings`` (single row). SMTP
password is encrypted with a key derived from HUB_CREDENTIAL_ENCRYPTION_KEY
(or HUB_JWT_SECRET when that is unset). Environment SMTP variables remain a
fallback for deployments that have not stored console settings yet.
"""
from __future__ import annotations

import base64
import ipaddress
import re
import socket
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy.orm import Session

from hub.config import Settings, get_settings
from hub.email import SmtpConfig, env_smtp_config
from hub.models import SystemSettings, utcnow

PUBLIC_STATUS_PATH = "/api/v1/bootstrap/status"
_HOST_LABEL = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


class SystemSettingsError(ValueError):
    pass


def _fernet(settings: Settings) -> Fernet:
    configured = settings.credential_encryption_key
    secret = (
        configured.get_secret_value()
        if configured is not None
        else settings.jwt_secret.get_secret_value()
    )
    derived = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"sicfan/system-settings/v1",
        info=b"fernet",
    ).derive(secret.encode("utf-8"))
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt_secret(settings: Settings, value: str) -> str:
    return _fernet(settings).encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(settings: Settings, value: str) -> str:
    try:
        return _fernet(settings).decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError) as exc:
        raise SystemSettingsError(
            "已保存的 SMTP 授权码无法用当前服务器密钥解密，请重新填写并验证"
        ) from exc


def get_system_settings(db: Session) -> SystemSettings | None:
    return db.get(SystemSettings, "default")


def ensure_system_settings(db: Session) -> SystemSettings:
    row = get_system_settings(db)
    if row is None:
        row = SystemSettings(id="default")
        db.add(row)
        db.flush()
    return row


def resolve_smtp_config(db: Session | None) -> SmtpConfig | None:
    settings = get_settings()
    if db is not None:
        row = get_system_settings(db)
        if row is not None and row.smtp_host and row.smtp_from:
            password = (
                decrypt_secret(settings, row.smtp_password_encrypted)
                if row.smtp_password_encrypted
                else ""
            )
            return SmtpConfig(
                host=row.smtp_host,
                port=row.smtp_port,
                username=row.smtp_username,
                password=password,
                from_addr=row.smtp_from,
                starttls=row.smtp_starttls,
                ssl_mode=row.smtp_ssl,
            )
    return env_smtp_config(settings)


def set_smtp_config(
    db: Session,
    config: SmtpConfig,
    *,
    updated_by: str | None = None,
    verified_at: datetime | None = None,
) -> SystemSettings:
    settings = get_settings()
    row = ensure_system_settings(db)
    row.smtp_host = config.host.strip()
    row.smtp_port = config.port
    row.smtp_username = config.username.strip()
    row.smtp_password_encrypted = encrypt_secret(settings, config.password)
    row.smtp_from = config.from_addr.strip()
    row.smtp_starttls = config.starttls
    row.smtp_ssl = config.ssl_mode
    row.smtp_verified_at = verified_at or utcnow()
    row.updated_by = updated_by
    row.updated_at = utcnow()
    return row


def smtp_info(db: Session) -> dict[str, Any]:
    row = get_system_settings(db)
    if row is not None and row.smtp_host and row.smtp_from:
        return {
            "configured": True,
            "source": "database",
            "host": row.smtp_host,
            "port": row.smtp_port,
            "username": row.smtp_username,
            "from_addr": row.smtp_from,
            "starttls": bool(row.smtp_starttls),
            "ssl": bool(row.smtp_ssl),
            "password_configured": bool(row.smtp_password_encrypted),
            "verified_at": row.smtp_verified_at,
        }
    env = env_smtp_config(get_settings())
    if env is not None:
        return {
            "configured": True,
            "source": "environment",
            "host": env.host,
            "port": env.port,
            "username": env.username,
            "from_addr": env.from_addr,
            "starttls": env.starttls,
            "ssl": env.ssl_mode,
            "password_configured": bool(env.password),
            "verified_at": None,
        }
    return {
        "configured": False,
        "source": "none",
        "host": "",
        "port": 587,
        "username": "",
        "from_addr": "",
        "starttls": True,
        "ssl": False,
        "password_configured": False,
        "verified_at": None,
    }


def stored_public_base_url(db: Session | None) -> str:
    if db is None:
        return ""
    row = get_system_settings(db)
    if row is None or not row.public_base_url:
        return ""
    return row.public_base_url.strip().rstrip("/")


def set_public_base_url(
    db: Session,
    *,
    base_url: str,
    verified_at: datetime | None,
    updated_by: str | None = None,
) -> SystemSettings:
    row = ensure_system_settings(db)
    cleaned = (base_url or "").strip().rstrip("/")
    row.public_base_url = cleaned or None
    row.public_base_url_verified_at = verified_at if cleaned else None
    row.updated_by = updated_by
    row.updated_at = utcnow()
    return row


def normalize_public_base_url(value: str | None) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = f"https://{raw}"
    parsed = urlsplit(raw)
    if parsed.scheme.lower() != "https":
        raise SystemSettingsError("公网域名必须使用 https://")
    if parsed.username is not None or parsed.password is not None:
        raise SystemSettingsError("公网域名不能包含账号或密码")
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise SystemSettingsError("公网域名只能包含主机名（可带端口），不能带路径或参数")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise SystemSettingsError("公网域名格式无效")
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        raise SystemSettingsError("公网域名不能使用本机或局域网保留名称")
    try:
        port = parsed.port
    except ValueError as exc:
        raise SystemSettingsError("公网域名端口无效") from exc
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None:
        if not address.is_global:
            raise SystemSettingsError("公网域名不能指向内网、回环或保留地址")
    else:
        labels = host.split(".")
        if len(labels) < 2 or any(not _HOST_LABEL.match(label) for label in labels):
            raise SystemSettingsError("公网域名格式无效，请填写完整域名，例如 hub.example.com")
    suffix = f":{port}" if port and port != 443 else ""
    return f"https://{host}{suffix}"


def _assert_public_host(host: str) -> None:
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise SystemSettingsError("公网域名无法解析，请检查 DNS 记录") from exc
    if not infos:
        raise SystemSettingsError("公网域名无法解析，请检查 DNS 记录")
    for info in infos:
        ip_text = str(info[4][0]).split("%", 1)[0]
        try:
            address = ipaddress.ip_address(ip_text)
        except ValueError:
            continue
        if not address.is_global:
            raise SystemSettingsError("公网域名解析到内网或保留地址，拒绝访问")


def verify_public_base_url(base_url: str, *, timeout: float = 8.0) -> None:
    """Verify the reverse proxy serves this system over https on the domain."""
    parsed = urlsplit(base_url)
    host = parsed.hostname
    if not host:
        raise SystemSettingsError("公网域名格式无效")
    _assert_public_host(host)
    target = f"{base_url}{PUBLIC_STATUS_PATH}"
    try:
        with httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
            headers={
                "Accept": "application/json",
                "User-Agent": "SicFAN-domain-check/1",
            },
        ) as client:
            response = client.get(target)
    except httpx.HTTPError as exc:
        raise SystemSettingsError(
            "无法通过 https 访问该域名，请检查 DNS、TLS 证书与反向代理"
        ) from exc
    if response.status_code != 200:
        raise SystemSettingsError(
            f"域名回源检测失败：{PUBLIC_STATUS_PATH} 返回 HTTP {response.status_code}"
        )
    try:
        data = response.json()
    except ValueError as exc:
        raise SystemSettingsError("域名回源响应不是 JSON，目标可能不是本系统") from exc
    expected = {
        "initialized",
        "admin_exists",
        "bootstrap_token_required",
        "bootstrap_token_configured",
        "state",
        "user_access_allowed",
    }
    if not isinstance(data, dict) or not expected.issubset(data.keys()):
        raise SystemSettingsError("域名回源响应不符合本系统特征，已拒绝该域名")


def _detect_lan_ips() -> list[str]:
    candidates: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.2)
            sock.connect(("8.8.8.8", 80))
            candidates.append(sock.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            candidates.append(str(info[4][0]))
    except OSError:
        pass
    result: list[str] = []
    for value in candidates:
        try:
            address = ipaddress.ip_address(value)
        except ValueError:
            continue
        if address.is_loopback or address.is_link_local or address.is_unspecified:
            continue
        if value not in result:
            result.append(value)
    return result


def link_candidates(db: Session | None, request=None) -> list[dict[str, str]]:
    """Base URLs that can be selected when generating copyable links."""
    candidates: list[dict[str, str]] = []

    def add(kind: str, label: str, url: str) -> None:
        cleaned = (url or "").strip().rstrip("/")
        if not cleaned or any(item["url"] == cleaned for item in candidates):
            return
        candidates.append({"kind": kind, "label": label, "url": cleaned})

    public = stored_public_base_url(db)
    if public:
        add("public", "公网域名（已回源验证）", public)
    if request is not None:
        add("request", "当前访问地址", str(request.base_url))
        scheme = request.url.scheme
        port = request.url.port or (443 if scheme == "https" else 80)
        add("loopback", "本机回环地址（仅服务器本机可访问）", f"http://127.0.0.1:{port}")
        lan_port = request.url.port or 80
        for ip in _detect_lan_ips():
            add("lan", f"局域网地址 {ip}", f"http://{ip}:{lan_port}")
    return candidates
