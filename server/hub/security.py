import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from pwdlib import PasswordHash

from hub.config import get_settings

password_hasher = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return password_hasher.verify(password, password_hash)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_access_token(user_id: str, token_version: int) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "type": "access",
        "ver": token_version,
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_minutes),
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm="HS256")


def decode_access_token(token: str) -> tuple[str, int]:
    settings = get_settings()
    payload = jwt.decode(token, settings.jwt_secret.get_secret_value(), algorithms=["HS256"])
    if (
        payload.get("type") != "access"
        or not payload.get("sub")
        or not isinstance(payload.get("ver"), int)
    ):
        raise jwt.InvalidTokenError("Invalid access token")
    return str(payload["sub"]), int(payload["ver"])


def create_device_access_token(
    device_id: str, scopes: list[str], credential_version: int = 1
) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": device_id,
        "type": "device_access",
        "scopes": scopes,
        "ver": credential_version,
        "iat": now,
        "exp": now + timedelta(minutes=settings.device_token_minutes),
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm="HS256")


def decode_device_access_token(token: str) -> tuple[str, list[str], int]:
    settings = get_settings()
    payload = jwt.decode(token, settings.jwt_secret.get_secret_value(), algorithms=["HS256"])
    scopes = payload.get("scopes")
    version = payload.get("ver")
    if (
        payload.get("type") != "device_access"
        or not payload.get("sub")
        or not isinstance(scopes, list)
        or any(not isinstance(scope, str) for scope in scopes)
        or not isinstance(version, int)
    ):
        raise jwt.InvalidTokenError("Invalid device access token")
    return str(payload["sub"]), scopes, version


def create_role_terminal_token(
    role_id: str,
    user_id: str,
    device_id: str,
    credential_version: int,
    scopes: list[str],
) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "type": "role_terminal",
        "role_id": role_id,
        "device_id": device_id,
        "ver": credential_version,
        "scopes": scopes,
        "iat": now,
        "exp": now + timedelta(minutes=settings.role_token_minutes),
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm="HS256")


def decode_role_terminal_token(token: str) -> tuple[str, str, str, list[str], int]:
    settings = get_settings()
    payload = jwt.decode(token, settings.jwt_secret.get_secret_value(), algorithms=["HS256"])
    scopes = payload.get("scopes")
    version = payload.get("ver")
    if (
        payload.get("type") != "role_terminal"
        or not payload.get("sub")
        or not payload.get("role_id")
        or not payload.get("device_id")
        or not isinstance(scopes, list)
        or any(not isinstance(scope, str) for scope in scopes)
        or not isinstance(version, int)
    ):
        raise jwt.InvalidTokenError("Invalid role terminal token")
    return (
        str(payload["role_id"]),
        str(payload["sub"]),
        str(payload["device_id"]),
        scopes,
        version,
    )


def create_opaque_token(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(32)}"


def create_refresh_token() -> str:
    return f"dsh_refresh_{secrets.token_urlsafe(48)}"


def create_device_key() -> str:
    return f"dsh_device_{secrets.token_urlsafe(48)}"


def is_expired(expires_at: datetime) -> bool:
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at <= datetime.now(timezone.utc)
