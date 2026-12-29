from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from jwt import InvalidTokenError
from sqlalchemy import select
from sqlalchemy.orm import Session

from hub.capabilities import KNOWN_CAPABILITIES
from hub.database import get_db
from hub.models import Device, Role, User
from hub.security import (
    decode_access_token,
    decode_device_access_token,
    decode_role_terminal_token,
    hash_token,
)

bearer_scheme = HTTPBearer(auto_error=False)
device_key_scheme = APIKeyHeader(name="X-Device-Key", auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing bearer token")
    try:
        user_id, token_version = decode_access_token(credentials.credentials)
    except InvalidTokenError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token") from exc
    user = db.get(User, user_id)
    if user is None or not user.is_active or token_version != user.token_version:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User is unavailable")
    return user


def get_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administrator role required")
    return user


def get_active_user(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin" and user.account_state != "active":
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Account is frozen pending data export, takeover, or deletion",
        )
    return user


def get_current_device(
    request: Request,
    device_key: str | None = Depends(device_key_scheme),
    db: Session = Depends(get_db),
) -> Device:
    authorization = request.headers.get("authorization", "")
    device = None
    scopes: list[str] = []
    token_version: int | None = None
    if authorization.lower().startswith("device "):
        try:
            device_id, scopes, token_version = decode_device_access_token(
                authorization[7:].strip()
            )
        except InvalidTokenError as exc:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired device token") from exc
        device = db.get(Device, device_id)
    elif device_key:
        device = db.scalar(select(Device).where(Device.key_hash == hash_token(device_key)))
        scopes = list(device.capabilities) if device is not None else []
    else:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing device credentials")
    if device is None or device.revoked_at is not None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or revoked device credentials")
    if token_version is not None and token_version != device.credential_version:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Device credentials were rotated")
    if not set(scopes).issubset(set(device.capabilities)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Device token scope changed")
    if not any(scope in KNOWN_CAPABILITIES for scope in scopes):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Device token has no usable task scope"
        )
    owner = db.get(User, device.owner_id)
    if owner is None or (owner.role != "admin" and owner.account_state != "active"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Device owner account is frozen")
    return device


@dataclass(frozen=True)
class RoleContext:
    role: Role
    user: User
    device: Device
    scopes: list[str]


def get_role_context(
    request: Request, db: Session = Depends(get_db)
) -> RoleContext:
    authorization = request.headers.get("authorization", "")
    if not authorization.lower().startswith("role "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing role terminal token")
    try:
        role_id, user_id, device_id, scopes, credential_version = (
            decode_role_terminal_token(authorization[5:].strip())
        )
    except InvalidTokenError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired role token") from exc
    if "dsh.run" not in scopes:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Role token lacks dsh.run scope")
    role = db.get(Role, role_id)
    user = db.get(User, user_id)
    device = db.get(Device, device_id)
    if role is None or role.owner_id != user_id or not role.active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Role is not active")
    if user is None or not user.is_active or user.account_state != "active":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Role owner is unavailable")
    if (
        device is None
        or device.owner_id != user_id
        or device.revoked_at is not None
        or device.credential_version != credential_version
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Role terminal device is invalid")
    return RoleContext(role=role, user=user, device=device, scopes=scopes)
