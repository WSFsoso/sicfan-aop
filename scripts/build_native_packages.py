#!/usr/bin/env python3
"""Build native SicFAN executables (PyInstaller) for the current platform.

Outputs (in ``dist/native`` by default):

* Windows: ``SicFAN-<ver>-windows-x64-native.zip`` (onedir bundle) and a
  single-file ``SicFAN-<ver>-windows-x64.exe`` (double-click, no unzip)
* Linux: ``SicFAN-<ver>-linux-x64-native.tar.gz`` and, when ``dpkg-deb`` is
  available, ``sicfan_<ver>_amd64.deb``
* macOS: ``SicFAN-<ver>-macos-<arch>-native.tar.gz`` and, when ``hdiutil`` is
  available, ``SicFAN-<ver>-macos-<arch>.dmg``

Build on each target OS (PyInstaller does not cross-compile). The native
bundle embeds the Python runtime, hub code, web console, Alembic migrations,
compat matrix and first-party plugin tooling; it creates ``.env`` and runs
migrations on first start. Node.js / DSH runtimes are still external.

Usage:
  python scripts/build_native_packages.py [--output dist/native] [--version 0.1.0]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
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
SPEC = ROOT / "packaging" / "native" / "sicfan.spec"
DEFAULT_OUTPUT = ROOT / "dist" / "native"

EXTRA_FILES = [
    "LICENSE",
    "compat/dsh-matrix.json",
    "plugins/plugin-lock.json",
    "scripts/plugin_sign.py",
    "scripts/plugin_lock.py",
    "simulation/setup_dsh_runtime.py",
    "docs/dsh-compat.md",
    "docs/local-simulation.md",
    "docs/plugin-management.md",
    "docs/ubuntu-server.md",
]
EXTRA_DIRS = [
    "plugins/aop-terminal",
]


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


def current_platform() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("linux"):
        return "linux"
    raise SystemExit(f"unsupported build platform: {sys.platform}")


def arch_name() -> str:
    machine = platform.machine().lower()
    if machine in {"amd64", "x86_64", "x64"}:
        return "x64"
    if machine in {"arm64", "aarch64"}:
        return "arm64"
    return machine or "unknown"


def target_slug(platform_name: str) -> str:
    if platform_name == "windows":
        return "windows-x64"
    if platform_name == "linux":
        return f"linux-{'arm64' if arch_name() == 'arm64' else 'x64'}"
    return f"macos-{arch_name()}"


def platform_label(platform_name: str) -> str:
    if platform_name == "windows":
        return f"Windows {arch_name()} (native executable)"
    if platform_name == "linux":
        return f"Linux {arch_name()} (native executable)"
    return f"macOS {arch_name()} (native executable)"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_pyinstaller(work_root: Path, *, onefile: bool = False) -> Path:
    tag = "onefile" if onefile else "onedir"
    dist_dir = work_root / f"dist-{tag}"
    build_dir = work_root / f"build-{tag}"
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(build_dir),
        str(SPEC),
    ]
    env = os.environ.copy()
    if onefile:
        env["SICFAN_ONEFILE"] = "1"
    else:
        env.pop("SICFAN_ONEFILE", None)
    print("Running:", " ".join(command), flush=True)
    subprocess.run(command, check=True, cwd=str(ROOT), env=env)
    if onefile:
        produced = dist_dir / ("SicFAN.exe" if sys.platform.startswith("win") else "SicFAN")
        if not produced.is_file():
            raise SystemExit(f"PyInstaller did not produce {produced}")
        return produced
    produced = dist_dir / "SicFAN"
    if not produced.is_dir():
        raise SystemExit(f"PyInstaller did not produce {produced}")
    return produced


def write_text(path: Path, text: str, *, encoding: str = "utf-8", newline: str = "\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding=encoding, newline=newline)


def stage_app(pyinstaller_dir: Path, stage_root: Path, version: str, platform_name: str) -> Path:
    stage_dir = stage_root / f"SicFAN-{version}"
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_root.mkdir(parents=True, exist_ok=True)
    shutil.copytree(pyinstaller_dir, stage_dir, symlinks=True)

    for relative in EXTRA_FILES:
        source = ROOT / relative
        target = stage_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    for relative in EXTRA_DIRS:
        source = ROOT / relative
        target = stage_dir / relative
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(
            source,
            target,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"),
        )

    readme = (ROOT / "packaging" / "native" / "README-NATIVE.md").read_text(encoding="utf-8")
    readme = (
        readme.replace("{{VERSION}}", version)
        .replace("{{PLATFORM}}", platform_label(platform_name))
        .replace("{{DATE}}", time.strftime("%Y-%m-%d", time.gmtime()))
    )
    write_text(stage_dir / "README.md", readme)
    write_text(
        stage_dir / "VERSION.txt",
        "\n".join(
            [
                f"SicFAN {version}",
                f"platform: {platform_label(platform_name)}",
                f"build_date: {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}",
                f"git_commit: {git_commit()}",
                "bundled: Python runtime, hub, web console, Alembic migrations",
                "requires: Node.js 24.9+ and DSH 0.2.2-rc.3 for per-user workspaces (optional)",
                "",
            ]
        ),
    )

    if platform_name == "windows":
        launcher = (
            "@echo off\r\n"
            "cd /d \"%~dp0\"\r\n"
            "if not exist \"SicFAN.exe\" (\r\n"
            "  echo SicFAN.exe not found\r\n"
            "  pause\r\n"
            "  exit /b 1\r\n"
            ")\r\n"
            "start \"\" \"SicFAN.exe\" %*\r\n"
        )
        write_text(stage_dir / "Start SicFAN.bat", launcher, encoding="ascii", newline="")
    else:
        executable = stage_dir / "SicFAN"
        if executable.is_file():
            executable.chmod(executable.stat().st_mode | 0o755)
        mac_launcher = (
            "#!/bin/bash\n"
            "cd \"$(dirname \"$0\")\" || exit 1\n"
            "exec ./SicFAN \"$@\"\n"
        )
        if platform_name == "macos":
            launcher_path = stage_dir / "Start SicFAN.command"
            write_text(launcher_path, mac_launcher)
            launcher_path.chmod(0o755)
    return stage_dir


def pack_zip_dir(directory: Path, archive: Path) -> None:
    parent = directory.parent
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(directory.rglob("*")):
            arcname = path.relative_to(parent).as_posix()
            if path.is_dir():
                info = zipfile.ZipInfo(arcname + "/")
                info.external_attr = (0o40755 << 16) | 0x10
                zf.writestr(info, b"")
                continue
            info = zipfile.ZipInfo.from_file(path, arcname)
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, path.read_bytes())


def _normalize_tar(info: tarfile.TarInfo) -> tarfile.TarInfo:
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    return info


def pack_tar_gz_dir(directory: Path, archive: Path) -> None:
    with tarfile.open(archive, "w:gz") as tf:
        tf.add(directory, arcname=directory.name, filter=_normalize_tar)


def build_deb(stage_dir: Path, output_dir: Path, version: str) -> Path | None:
    dpkg_deb = shutil.which("dpkg-deb")
    if not dpkg_deb:
        print("dpkg-deb not found; skipping .deb package", flush=True)
        return None
    if arch_name() != "x64":
        print("only x64 .deb packaging is supported; skipping", flush=True)
        return None
    deb_root = Path(tempfile.mkdtemp(prefix="sicfan-deb-"))
    try:
        opt_dir = deb_root / "opt" / "sicfan"
        shutil.copytree(stage_dir, opt_dir, symlinks=True)
        bin_dir = deb_root / "usr" / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        wrapper = bin_dir / "sicfan"
        write_text(
            wrapper,
            "#!/bin/sh\n"
            "# Launcher installed by the SicFAN .deb package.\n"
            "# Per-user state (.env, data/, .runtime/) lives under ~/.sicfan by default.\n"
            "export SICFAN_HOME=\"${SICFAN_HOME:-$HOME/.sicfan}\"\n"
            "exec /opt/sicfan/SicFAN \"$@\"\n",
        )
        wrapper.chmod(0o755)
        doc_dir = deb_root / "usr" / "share" / "doc" / "sicfan"
        doc_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(stage_dir / "README.md", doc_dir / "README.md")
        shutil.copyfile(stage_dir / "LICENSE", doc_dir / "copyright")

        control_dir = deb_root / "DEBIAN"
        control_dir.mkdir(parents=True, exist_ok=True)
        installed_kb = sum(
            path.stat().st_size for path in deb_root.rglob("*") if path.is_file()
        ) // 1024
        control = (
            f"Package: sicfan\n"
            f"Version: {version}\n"
            f"Section: web\n"
            f"Priority: optional\n"
            f"Architecture: amd64\n"
            f"Installed-Size: {installed_kb}\n"
            f"Maintainer: SicFAN <sicfan@example.com>\n"
            f"Description: SicFAN self-hosted control plane for DeepSeek Harness\n"
            f" Native executable bundle with embedded Python runtime, FastAPI hub,\n"
            f" web console and Alembic migrations. Per-user state lives in ~/.sicfan.\n"
        )
        write_text(control_dir / "control", control)
        archive = output_dir / f"sicfan_{version}_amd64.deb"
        subprocess.run(
            [dpkg_deb, "--build", "--root-owner-group", str(deb_root), str(archive)],
            check=True,
        )
        return archive
    finally:
        shutil.rmtree(deb_root, ignore_errors=True)


def build_dmg(stage_dir: Path, output_dir: Path, version: str) -> Path | None:
    hdiutil = shutil.which("hdiutil")
    if not hdiutil:
        print("hdiutil not found; skipping .dmg", flush=True)
        return None
    archive = output_dir / f"SicFAN-{version}-{target_slug('macos')}.dmg"
    with tempfile.TemporaryDirectory(prefix="sicfan-dmg-") as tmp:
        dmg_root = Path(tmp) / "root"
        dmg_root.mkdir()
        shutil.copytree(stage_dir, dmg_root / stage_dir.name, symlinks=True)
        subprocess.run(
            [
                hdiutil,
                "create",
                "-volname",
                f"SicFAN {version}",
                "-srcfolder",
                str(dmg_root),
                "-ov",
                "-format",
                "UDZO",
                str(archive),
            ],
            check=True,
        )
    return archive


def build(platform_name: str, output_dir: Path, version: str) -> list[dict]:
    output_dir.mkdir(parents=True, exist_ok=True)
    slug = target_slug(platform_name)
    artifacts: list[Path] = []
    with tempfile.TemporaryDirectory(prefix="sicfan-native-") as tmp:
        tmp_root = Path(tmp)
        app_dir = run_pyinstaller(tmp_root / "pyinstaller-onedir")
        stage_dir = stage_app(app_dir, tmp_root / "stage", version, platform_name)
        print(f"Staged application at {stage_dir}", flush=True)

        if platform_name == "windows":
            archive = output_dir / f"SicFAN-{version}-{slug}-native.zip"
            if archive.exists():
                archive.unlink()
            pack_zip_dir(stage_dir, archive)
            artifacts.append(archive)
            # Single-file executable: double-click SicFAN.exe without unzipping.
            onefile_exe = run_pyinstaller(tmp_root / "pyinstaller-onefile", onefile=True)
            single = output_dir / f"SicFAN-{version}-{slug}.exe"
            shutil.copyfile(onefile_exe, single)
            artifacts.append(single)
        else:
            archive = output_dir / f"SicFAN-{version}-{slug}-native.tar.gz"
            if archive.exists():
                archive.unlink()
            pack_tar_gz_dir(stage_dir, archive)
            artifacts.append(archive)
            if platform_name == "linux":
                deb = build_deb(stage_dir, output_dir, version)
                if deb:
                    artifacts.append(deb)
            if platform_name == "macos":
                dmg = build_dmg(stage_dir, output_dir, version)
                if dmg:
                    artifacts.append(dmg)

    results = [
        {
            "platform": platform_name,
            "target": slug,
            "file": path.name,
            "path": str(path),
            "bytes": path.stat().st_size,
            "sha256": sha256_file(path),
        }
        for path in artifacts
    ]
    sums_path = output_dir / f"SHA256SUMS-{platform_name}.txt"
    existing_lines = []
    if sums_path.is_file():
        built_names = {item["file"] for item in results}
        existing_lines = [
            line for line in sums_path.read_text(encoding="utf-8").splitlines()
            if line.strip() and line.split("  ", 1)[-1] not in built_names
        ]
    lines = existing_lines + [f"{item['sha256']}  {item['file']}" for item in results]
    sums_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Build native SicFAN executables")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="output directory (default: ./dist/native)")
    parser.add_argument("--version", default=None, help="override version (default: server/pyproject.toml)")
    parser.add_argument("--platform", choices=["windows", "linux", "macos"], default=None)
    args = parser.parse_args()

    platform_name = args.platform or current_platform()
    if args.platform and args.platform != current_platform():
        raise SystemExit(
            f"cannot build {args.platform} on {current_platform()}: PyInstaller does not cross-compile"
        )
    version = args.version or project_version()
    output_dir = Path(args.output).resolve()
    results = build(platform_name, output_dir, version)
    print(json.dumps({"version": version, "output": str(output_dir), "artifacts": results}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
