import json
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from hub.capabilities import (
    KNOWN_CAPABILITIES,
    CapabilityError,
    normalize_capabilities,
    usable_scopes,
)
from hub.config import get_settings
from hub.connections import device_connections
from hub.database import SessionLocal, get_db
from hub.dependencies import get_active_user, get_current_device, get_current_user
from hub.models import Device, DevicePairingCode, Task, User, utcnow
from hub.schemas import (
    DeviceCreate,
    DeviceEnrolled,
    DeviceOut,
    DevicePairRequest,
    DeviceTokenOut,
    PairingCodeOut,
    TaskOut,
)
from hub.security import (
    create_device_access_token,
    create_device_key,
    decode_device_access_token,
    hash_token,
)

router = APIRouter(prefix="/api/v1", tags=["devices"])
PAIRING_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_pairing_code() -> str:
    return "".join(secrets.choice(PAIRING_ALPHABET) for _ in range(8))


@router.post("/devices/pairing-code", response_model=PairingCodeOut)
def create_pairing_code(
    user: User = Depends(get_active_user), db: Session = Depends(get_db)
) -> PairingCodeOut:
    code = generate_pairing_code()
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)
    db.add(
        DevicePairingCode(
            user_id=user.id,
            code_hash=hash_token(code),
            expires_at=expires_at,
        )
    )
    db.commit()
    return PairingCodeOut(code=code, expires_at=expires_at)


@router.post("/devices/pair", response_model=DeviceEnrolled, status_code=status.HTTP_201_CREATED)
def pair_device(request: DevicePairRequest, db: Session = Depends(get_db)) -> DeviceEnrolled:
    try:
        capabilities = normalize_capabilities(request.capabilities or ["dsh.run"])
    except CapabilityError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)
        ) from exc
    if not capabilities:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "At least one capability is required",
        )
    code = request.code.strip().upper()
    now = datetime.now(timezone.utc)
    pairing = db.scalar(
        select(DevicePairingCode).where(
            DevicePairingCode.code_hash == hash_token(code),
            DevicePairingCode.used_at.is_(None),
            DevicePairingCode.expires_at > now,
        )
    )
    if pairing is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Pairing code is invalid or expired")
    owner = db.get(User, pairing.user_id)
    if owner is None or not owner.is_active or owner.account_state != "active":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Pairing owner is unavailable")
    device_key = create_device_key()
    device = Device(
        owner_id=owner.id,
        name=request.name,
        platform=request.platform,
        capabilities=capabilities,
        shared=False,
        key_hash=hash_token(device_key),
    )
    db.add(device)
    db.flush()
    consumed = db.execute(
        update(DevicePairingCode)
        .where(DevicePairingCode.id == pairing.id, DevicePairingCode.used_at.is_(None))
        .values(used_at=now, used_by_device=device.id)
    )
    if consumed.rowcount != 1:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Pairing code was already used")
    db.commit()
    db.refresh(device)
    return DeviceEnrolled(**DeviceOut.model_validate(device).model_dump(), device_key=device_key)


@router.post("/devices", response_model=DeviceEnrolled, status_code=status.HTTP_201_CREATED)
def enroll_device(
    request: DeviceCreate,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> DeviceEnrolled:
    if request.shared and user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only administrators can enroll shared workers")
    try:
        capabilities = normalize_capabilities(request.capabilities)
    except CapabilityError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)
        ) from exc
    device_key = create_device_key()
    device = Device(
        owner_id=user.id,
        name=request.name,
        platform=request.platform,
        capabilities=capabilities,
        shared=request.shared,
        key_hash=hash_token(device_key),
    )
    db.add(device)
    db.commit()
    db.refresh(device)
    return DeviceEnrolled(
        **DeviceOut.model_validate(device).model_dump(), device_key=device_key
    )


@router.get("/devices", response_model=list[DeviceOut])
def list_devices(
    user: User = Depends(get_active_user), db: Session = Depends(get_db)
) -> list[Device]:
    return list(
        db.scalars(
            select(Device)
            .where(
                (Device.owner_id == user.id) | Device.shared.is_(True),
                Device.revoked_at.is_(None),
            )
            .order_by(Device.created_at)
        )
    )


@router.post("/devices/token", response_model=DeviceTokenOut)
def issue_device_token(device: Device = Depends(get_current_device)) -> DeviceTokenOut:
    scopes = usable_scopes(device.capabilities)
    if not scopes:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Device has no usable scopes")
    return DeviceTokenOut(
        access_token=create_device_access_token(
            device.id, scopes, device.credential_version
        ),
        expires_in=get_settings().device_token_minutes * 60,
        scopes=scopes,
    )


@router.post("/devices/rotate-key", response_model=DeviceEnrolled)
def rotate_device_key(
    device: Device = Depends(get_current_device), db: Session = Depends(get_db)
) -> DeviceEnrolled:
    device_key = create_device_key()
    device.key_hash = hash_token(device_key)
    device.credential_version += 1
    db.commit()
    db.refresh(device)
    return DeviceEnrolled(**DeviceOut.model_validate(device).model_dump(), device_key=device_key)


@router.post("/devices/{device_id}/revoke", status_code=status.HTTP_204_NO_CONTENT)
def revoke_device(
    device_id: str,
    user: User = Depends(get_active_user),
    db: Session = Depends(get_db),
) -> None:
    device = db.get(Device, device_id)
    if device is None or (device.owner_id != user.id and user.role != "admin"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Device not found")
    device.revoked_at = utcnow()
    db.commit()


@router.get("/devices/{device_id}/tasks", response_model=list[TaskOut])
def poll_device_tasks(
    device_id: str,
    device: Device = Depends(get_current_device),
    db: Session = Depends(get_db),
) -> list[Task]:
    if device.id != device_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Device mismatch")
    device.last_seen_at = utcnow()
    db.commit()
    return list(
        db.scalars(
            select(Task)
            .where(Task.device_id == device_id, Task.status.in_(["queued", "running"]))
            .order_by(Task.created_at)
            .limit(100)
        )
    )


@router.websocket("/ws/devices/{device_id}")
async def device_websocket(websocket: WebSocket, device_id: str) -> None:
    device_key = websocket.headers.get("x-device-key")
    authorization = websocket.headers.get("authorization", "")
    with SessionLocal() as db:
        device = None
        if authorization.lower().startswith("device "):
            try:
                token_device_id, scopes, token_version = decode_device_access_token(
                    authorization[7:].strip()
                )
                candidate = db.get(Device, token_device_id)
                if (
                    scopes
                    and all(scope in KNOWN_CAPABILITIES for scope in scopes)
                    and candidate is not None
                    and set(scopes).issubset(set(candidate.capabilities or []))
                    and token_version == candidate.credential_version
                ):
                    device = candidate
            except Exception:
                device = None
        elif device_key:
            device = db.scalar(select(Device).where(Device.key_hash == hash_token(device_key)))
        if device is None or device.id != device_id or device.revoked_at is not None:
            await websocket.close(code=4401, reason="Invalid device credentials")
            return
        device.last_seen_at = utcnow()
        db.commit()
    await websocket.accept()
    await device_connections.register(device_id, websocket)
    try:
        await websocket.send_json({"type": "sync.required"})
        while True:
            message = await websocket.receive_text()
            try:
                data = json.loads(message)
            except json.JSONDecodeError:
                continue
            if data.get("type") == "ping":
                with SessionLocal() as db:
                    device = db.get(Device, device_id)
                    if device is not None:
                        device.last_seen_at = utcnow()
                        db.commit()
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    finally:
        await device_connections.unregister(device_id, websocket)
