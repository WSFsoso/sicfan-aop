#!/usr/bin/env python3
"""Build portable SicFAN installation packages for Windows, Linux and macOS.

The packages are self-contained source installers: they contain the hub,
web console, Alembic migrations, first-party DSH plugin, deployment examples
and install/start scripts. Target machines still need Python 3.12+ and (for
DSH workspaces) Node.js 24+; the installer can optionally download Node 24
and DSH 0.2.2-rc.3 into `.runtime/`.

Usage:
  python scripts/build_portable_packages.py [--output dist] [--platforms windows,linux,macos]
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "dist"

EXCLUDED_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "node_modules", ".git", ".venv"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo"}
EXCLUDED_NAMES = {".DS_Store", "Thumbs.db"}

INCLUDE_PATTERNS = [
    "README.md",
    "LICENSE",
    "server/hub",
    "server/web",
    "server/alembic",
    "server/alembic.ini",
    "server/pyproject.toml",
    "server/.env.example",
    "plugins/aop-terminal",
    "plugins/plugin-lock.json",
    "scripts/plugin_sign.py",
    "scripts/plugin_lock.py",
    "compat/dsh-matrix.json",
    "deploy",
    "simulation/setup_dsh_runtime.py",
    "docs/dsh-compat.md",
    "docs/local-simulation.md",
    "docs/plugin-management.md",
    "docs/ubuntu-server.md",
]

PLATFORMS = {
    "windows": {
        "archive": "zip",
        "label": "Windows x64",
        "name": "windows-x64",
    },
    "linux": {
        "archive": "tar.gz",
        "label": "Linux x64",
        "name": "linux-x64",
    },
    "macos": {
        "archive": "tar.gz",
        "label": "macOS (Apple Silicon / Intel)",
        "name": "macos-universal",
    },
}


def project_version() -> str:
    data = tomllib.loads((ROOT / "server" / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def git_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except Exception:
        return "unknown"


def collect_source_files() -> list[tuple[Path, str]]:
    items: list[tuple[Path, str]] = []
    for pattern in INCLUDE_PATTERNS:
        target = ROOT / pattern
        if not target.exists():
            raise SystemExit(f"missing packaging input: {pattern}")
        if target.is_file():
            items.append((target, pattern))
            continue
        for path in sorted(target.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(ROOT)
            if any(part in EXCLUDED_DIRS for part in rel.parts):
                continue
            if path.suffix in EXCLUDED_SUFFIXES or path.name in EXCLUDED_NAMES:
                continue
            items.append((path, rel.as_posix()))
    # de-duplicate while preserving order
    seen: set[str] = set()
    unique: list[tuple[Path, str]] = []
    for path, rel in items:
        if rel in seen:
            continue
        seen.add(rel)
        unique.append((path, rel))
    return unique


def write_text(path: Path, text: str, *, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding=encoding, newline="\n")


def stage_bundle(platform: str, version: str, stage_root: Path) -> Path:
    spec = PLATFORMS[platform]
    bundle_dir = stage_root / f"SicFAN-{version}"
    if bundle_dir.exists():
        shutil.rmtree(bundle_dir)
    bundle_dir.mkdir(parents=True, exist_ok=True)

    for source, rel in collect_source_files():
        target = bundle_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)

    write_text(
        bundle_dir / "VERSION.txt",
        "\n".join(
            [
                f"SicFAN {version}",
                f"platform: {spec['label']}",
                f"build_date: {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}",
                f"git_commit: {git_commit()}",
                "requires: Python 3.12+, Node.js 24.9+ (DSH 0.2.2-rc.3) for workspaces",
                "",
            ]
        ),
    )

    # Installer helper shared by all platforms.
    (bundle_dir / "tools").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(
        ROOT / "packaging" / "tools" / "generate_env.py", bundle_dir / "tools" / "generate_env.py"
    )

    readme = (ROOT / "packaging" / "README-INSTALL.md").read_text(encoding="utf-8")
    readme = (
        readme.replace("{{VERSION}}", version)
        .replace("{{PLATFORM}}", spec["label"])
        .replace("{{DATE}}", time.strftime("%Y-%m-%d", time.gmtime()))
    )
    write_text(bundle_dir / "README-INSTALL.md", readme)

    if platform == "windows":
        # PowerShell 5.1 on Windows needs a BOM to reliably decode UTF-8 scripts.
        for name in ("install.ps1", "start.ps1"):
            text = (ROOT / "packaging" / "windows" / name).read_text(encoding="utf-8")
            write_text(bundle_dir / name, text, encoding="utf-8-sig")
        for name in ("install.bat", "start.bat"):
            text = (ROOT / "packaging" / "windows" / name).read_text(encoding="utf-8")
            write_text(bundle_dir / name, text, encoding="ascii")
    else:
        for name in ("install.sh", "start.sh"):
            text = (ROOT / "packaging" / "unix" / name).read_text(encoding="utf-8")
            write_text(bundle_dir / name, text)
            (bundle_dir / name).chmod(0o755)
        (bundle_dir / "tools" / "generate_env.py").chmod(0o755)
    return bundle_dir


def pack_zip(bundle_dir: Path, archive: Path) -> None:
    parent = bundle_dir.parent
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in sorted(bundle_dir.rglob("*")):
            if path.is_dir():
                continue
            arcname = path.relative_to(parent).as_posix()
            info = zipfile.ZipInfo.from_file(path, arcname)
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, path.read_bytes())


def pack_tar_gz(bundle_dir: Path, archive: Path) -> None:
    parent = bundle_dir.parent
    with tarfile.open(archive, "w:gz") as tf:
        for path in sorted(bundle_dir.rglob("*")):
            if path.is_dir():
                continue
            arcname = path.relative_to(parent).as_posix()
            info = tf.gettarinfo(str(path), arcname=arcname)
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            if path.suffix == ".sh":
                info.mode = 0o755
            else:
                info.mode = 0o644
            with path.open("rb") as handle:
                tf.addfile(info, handle)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build(platforms: list[str], output_dir: Path, version: str) -> list[dict]:
    output_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="sicfan-pkg-") as tmp:
        stage_root = Path(tmp)
        for platform in platforms:
            spec = PLATFORMS[platform]
            bundle_dir = stage_bundle(platform, version, stage_root)
            filename = f"SicFAN-{version}-{spec['name']}.{spec['archive']}"
            archive = output_dir / filename
            if archive.exists():
                archive.unlink()
            if spec["archive"] == "zip":
                pack_zip(bundle_dir, archive)
            else:
                pack_tar_gz(bundle_dir, archive)
            results.append(
                {
                    "platform": platform,
                    "label": spec["label"],
                    "file": filename,
                    "path": str(archive),
                    "bytes": archive.stat().st_size,
                    "sha256": sha256_file(archive),
                }
            )
            shutil.rmtree(bundle_dir, ignore_errors=True)
    sums_path = output_dir / "SHA256SUMS.txt"
    sums_path.write_text(
        "\n".join(f"{item['sha256']}  {item['file']}" for item in results) + "\n",
        encoding="utf-8",
    )
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Build SicFAN portable installers")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="output directory (default: ./dist)")
    parser.add_argument(
        "--platforms",
        default="windows,linux,macos",
        help="comma separated: windows,linux,macos (default: all)",
    )
    parser.add_argument("--version", default=None, help="override version (default: server/pyproject.toml)")
    args = parser.parse_args()

    platforms = [item.strip() for item in args.platforms.split(",") if item.strip()]
    unknown = [item for item in platforms if item not in PLATFORMS]
    if unknown:
        raise SystemExit(f"unknown platforms: {', '.join(unknown)}")
    version = args.version or project_version()
    output_dir = Path(args.output).resolve()
    results = build(platforms, output_dir, version)
    print(json.dumps({"version": version, "output": str(output_dir), "artifacts": results}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
