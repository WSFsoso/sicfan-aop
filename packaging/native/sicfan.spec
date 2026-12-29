# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the native SicFAN executable.

Set ``SICFAN_ONEFILE=1`` for a single-file executable; otherwise builds the
onedir layout (``SicFAN/`` directory with ``_internal/``).
"""

import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parents[1]
SERVER = ROOT / "server"

datas = [
    (str(SERVER / "web"), "server/web"),
    (str(SERVER / "alembic"), "server/alembic"),
    (str(SERVER / "alembic.ini"), "server"),
    (str(SERVER / ".env.example"), "server"),
    (str(ROOT / "compat" / "dsh-matrix.json"), "compat"),
]

hiddenimports = (
    collect_submodules("uvicorn")
    + collect_submodules("pwdlib")
    + [
        "hub.main",
        "hub.models",
        "hub.native",
        "hub.paths",
        "alembic.runtime.migration",
        "sqlalchemy.dialects.sqlite",
        "sqlalchemy.dialects.sqlite.pysqlite",
        "anyio._backends._asyncio",
        "email_validator",
        "jwt",
        "pypdf",
        "pypdf._crypt_providers",
        "pwdlib.hashers.argon2",
        "cryptography",
        "httpx",
        "yaml",
    ]
)

a = Analysis(
    [str(ROOT / "packaging" / "native" / "launcher.py")],
    pathex=[str(SERVER)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "pandas", "pytest", "IPython"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)
if os.environ.get("SICFAN_ONEFILE") == "1":
    # Single-file executable (Windows: SicFAN.exe).
    EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="SicFAN",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=True,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="SicFAN",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=True,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name="SicFAN",
    )
