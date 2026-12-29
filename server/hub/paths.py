"""Path resolution shared by source checkouts and frozen (PyInstaller) builds.

Source layout (unchanged):

* repo root holds ``compat/`` and ``.runtime/``
* ``server/`` holds ``web/`` and the Alembic migrations

Frozen layout (PyInstaller onedir):

* read-only resources are bundled under the extraction root (``sys._MEIPASS``)
  mirroring ``server/...`` and ``compat/...``
* mutable state (``.env``, ``data/``, ``.runtime/``) lives in a writable
  application home: ``SICFAN_HOME`` when set, otherwise the directory that
  contains the executable
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def project_root() -> Path:
    """Repo root in source mode; executable directory when frozen."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent.parent


def app_home() -> Path:
    """Writable state directory (``SICFAN_HOME`` or the default project root)."""
    override = os.environ.get("SICFAN_HOME", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return project_root()


def bundle_root() -> Path:
    """Read-only resource root: PyInstaller ``_MEIPASS`` or ``server/`` in source."""
    if is_frozen():
        base = getattr(sys, "_MEIPASS", None)
        if base:
            return Path(base).resolve()
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def server_root() -> Path:
    """Directory containing ``web/`` and ``alembic/`` resources."""
    if is_frozen():
        return bundle_root() / "server"
    return bundle_root()


def compat_matrix_path() -> Path:
    """Default ``compat/dsh-matrix.json`` path (``HUB_DSH_MATRIX_PATH`` overrides)."""
    relative = Path("compat") / "dsh-matrix.json"
    if not is_frozen():
        return project_root() / relative
    candidates = (app_home() / relative, project_root() / relative, bundle_root() / relative)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


def runtime_root() -> Path:
    """Root directory for downloaded Node/DSH runtimes (``.runtime``)."""
    if is_frozen():
        return app_home() / ".runtime"
    return project_root() / ".runtime"
