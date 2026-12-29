from __future__ import annotations

import base64
import os
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy.orm import Session

from hub.config import Settings
from hub.models import ModelDefault, utcnow


class ModelDefaultError(RuntimeError):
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
        salt=b"assistant-orchestration-plane/model-default/v1",
        info=b"fernet",
    ).derive(secret.encode("utf-8"))
    return Fernet(base64.urlsafe_b64encode(derived))


def _encrypt(settings: Settings, value: str) -> str:
    return _fernet(settings).encrypt(value.encode("utf-8")).decode("ascii")


def _decrypt(settings: Settings, value: str) -> str:
    try:
        return _fernet(settings).decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError) as exc:
        raise ModelDefaultError(
            "Stored default model key cannot be decrypted with the current server key"
        ) from exc


def _row(db: Session) -> ModelDefault | None:
    return db.get(ModelDefault, "default")


def _environment_key() -> str:
    return os.environ.get("DEEPSEEK_API_KEY", "").strip()


def effective(db: Session, settings: Settings) -> dict[str, Any]:
    row = _row(db)
    database_key = _decrypt(settings, row.api_key_encrypted) if row and row.api_key_encrypted else ""
    environment_key = _environment_key()
    api_key = database_key or environment_key
    source = "database" if database_key else "environment" if environment_key else "none"
    base_url = (
        (row.base_url if row and row.base_url else "")
        or os.environ.get("DEEPSEEK_BASE_URL", "").strip()
        or settings.deepseek_base_url
    )
    return {"api_key": api_key, "base_url": base_url, "source": source}


def info(db: Session, settings: Settings) -> dict[str, Any]:
    row = _row(db)
    effective_value = effective(db, settings)
    return {
        "key_configured": bool(effective_value["api_key"]),
        "source": effective_value["source"],
        "base_url": effective_value["base_url"],
        "updated_at": row.updated_at if row else None,
    }


def update(
    db: Session,
    settings: Settings,
    *,
    api_key: str | None,
    base_url: str,
    clear_key: bool,
    updated_by: str,
) -> dict[str, Any]:
    if api_key and clear_key:
        raise ModelDefaultError("Cannot set and clear the default model key at the same time")
    row = _row(db)
    if row is None:
        row = ModelDefault(id="default", base_url=base_url)
        db.add(row)
    row.base_url = base_url
    if clear_key:
        row.api_key_encrypted = None
    elif api_key:
        row.api_key_encrypted = _encrypt(settings, api_key.strip())
    row.updated_by = updated_by
    row.version = int(row.version or 0) + 1
    row.updated_at = utcnow()
    db.commit()
    db.refresh(row)
    return info(db, settings)
