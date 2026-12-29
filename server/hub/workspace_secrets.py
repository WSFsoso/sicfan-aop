from __future__ import annotations

import base64

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from hub.config import Settings


class WorkspaceSecretError(RuntimeError):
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
        salt=b"assistant-orchestration-plane/workspace-secret/v1",
        info=b"fernet",
    ).derive(secret.encode("utf-8"))
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt_secret(settings: Settings, value: str) -> str:
    return _fernet(settings).encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(settings: Settings, value: str) -> str:
    try:
        return _fernet(settings).decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError) as exc:
        raise WorkspaceSecretError(
            "Stored workspace secret cannot be decrypted with the current server key"
        ) from exc
