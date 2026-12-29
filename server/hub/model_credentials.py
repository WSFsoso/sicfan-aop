from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy.orm import Session

from hub.config import Settings
from hub.model_defaults import effective as effective_default
from hub.models import User

CREDENTIAL_KEY = "DEEPSEEK_API_KEY"
CREDENTIALS_FILENAME = ".credentials.yaml"


class ModelCredentialError(RuntimeError):
    pass


class ModelCredentialNotConfigured(ModelCredentialError):
    pass


class ModelCredentialFormatError(ModelCredentialError):
    pass


def dsh_home(settings: Settings, user: User) -> Path:
    root_value = settings.dsh_home_root.strip()
    if not root_value:
        raise ModelCredentialNotConfigured(
            "HUB_DSH_HOME_ROOT is not configured; the server cannot locate the user's DSH_HOME"
        )
    root = Path(root_value).expanduser().resolve()
    home = (root / user.username).resolve()
    if home.parent != root:
        raise ModelCredentialError("Invalid username for DSH_HOME")
    return home


def credential_path(settings: Settings, user: User) -> Path:
    return dsh_home(settings, user) / CREDENTIALS_FILENAME


def _load(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"version": 1, "refs": {}}
    if path.is_symlink() or not path.is_file():
        raise ModelCredentialFormatError("DSH credential path is not a regular file")
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ModelCredentialFormatError("Unable to read DSH credential file") from exc
    if document is None:
        document = {}
    if not isinstance(document, dict):
        raise ModelCredentialFormatError("DSH credential file must contain a mapping")
    version = document.get("version")
    if version not in (None, 1):
        raise ModelCredentialFormatError("Unsupported DSH credential file version")
    refs = document.get("refs")
    if refs is None:
        refs = {}
    if not isinstance(refs, dict):
        raise ModelCredentialFormatError("DSH credential refs must be a mapping")
    for name, value in refs.items():
        if not isinstance(name, str) or not isinstance(value, str) or not value:
            raise ModelCredentialFormatError("DSH credential refs must contain non-empty strings")
    document["version"] = 1
    document["refs"] = refs
    return document


def _write(path: Path, document: dict[str, Any]) -> None:
    home = path.parent
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(home, 0o700)
    except OSError:
        pass
    payload = yaml.safe_dump(document, allow_unicode=True, sort_keys=False)
    fd, temporary = tempfile.mkstemp(prefix=".credentials.", suffix=".tmp", dir=home)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def status(settings: Settings, user: User, db: Session) -> dict[str, Any]:
    path = credential_path(settings, user)
    document = _load(path)
    personal = bool(document["refs"].get(CREDENTIAL_KEY))
    platform = effective_default(db, settings)
    source = "personal" if personal else "platform" if platform["api_key"] else "none"
    return {
        "configured": personal or bool(platform["api_key"]),
        "source": source,
        "writable": True,
        "message": {
            "personal": "正在使用你的个人模型 Key",
            "platform": "正在使用管理员提供的默认模型方案",
            "none": "尚未配置模型 Key",
        }[source],
        "default_base_url": platform["base_url"],
    }


def set_personal_key(
    settings: Settings, user: User, api_key: str, db: Session
) -> dict[str, Any]:
    path = credential_path(settings, user)
    document = _load(path)
    document["refs"][CREDENTIAL_KEY] = api_key.strip()
    _write(path, document)
    return status(settings, user, db)


def clear_personal_key(settings: Settings, user: User, db: Session) -> dict[str, Any]:
    path = credential_path(settings, user)
    document = _load(path)
    refs = document["refs"]
    if CREDENTIAL_KEY in refs:
        refs.pop(CREDENTIAL_KEY)
        _write(path, document)
    return status(settings, user, db)


def personal_key(settings: Settings, user: User) -> str:
    """Return the user's personal provider key, or an empty string when unset/unreadable."""
    try:
        document = _load(credential_path(settings, user))
    except (ModelCredentialError, OSError):
        return ""
    return (document["refs"].get(CREDENTIAL_KEY) or "").strip()
