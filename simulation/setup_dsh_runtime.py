from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

RUNTIME_DIR = Path(__file__).resolve().parent.parent / ".runtime"


def _matrix_versions() -> tuple[str, str]:
    """Read the verified Node / pinned DSH versions from compat/dsh-matrix.json."""
    matrix = Path(__file__).resolve().parent.parent / "compat" / "dsh-matrix.json"
    try:
        data = json.loads(matrix.read_text(encoding="utf-8"))
        return str(data["node"]["verified"]), str(data["dsh"]["pinned"])
    except (OSError, ValueError, KeyError, TypeError):
        return "24.22.3", "0.2.2-rc.3"


NODE_VERSION, DSH_VERSION = _matrix_versions()
NODE_MIRROR = "https://cdn.npmmirror.com/binaries/node"
NPM_REGISTRY = "https://registry.npmmirror.com"


def platform_archive() -> tuple[str, str]:
    system = platform.system()
    machine = platform.machine().lower()
    if system == "Windows" and machine in {"amd64", "x86_64"}:
        return f"node-v{NODE_VERSION}-win-x64.zip", "zip"
    if system == "Linux" and machine in {"x86_64", "amd64"}:
        return f"node-v{NODE_VERSION}-linux-x64.tar.xz", "tar"
    if system == "Darwin" and machine in {"arm64", "aarch64"}:
        return f"node-v{NODE_VERSION}-darwin-arm64.tar.gz", "tar"
    if system == "Darwin" and machine in {"x86_64", "amd64"}:
        return f"node-v{NODE_VERSION}-darwin-x64.tar.gz", "tar"
    raise SystemExit(f"Unsupported platform for the local DSH runtime: {system} {machine}")


def node_dir() -> Path:
    archive, _kind = platform_archive()
    stem = archive.rsplit(".", 2)[0] if archive.endswith(".tar.xz") or archive.endswith(".tar.gz") else archive[:-4]
    return RUNTIME_DIR / stem


def download(url: str, destination: Path) -> None:
    print(f"下载 {url}", flush=True)
    with urllib.request.urlopen(url, timeout=60) as response, destination.open("wb") as target:
        total = int(response.headers.get("Content-Length", "0"))
        downloaded = 0
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            target.write(chunk)
            downloaded += len(chunk)
            if total:
                print(f"\r  {downloaded / 1024 / 1024:.1f} / {total / 1024 / 1024:.1f} MiB", end="", flush=True)
    print("", flush=True)


def extract(archive: Path, kind: str) -> None:
    print(f"解压到 {RUNTIME_DIR}", flush=True)
    if kind == "zip":
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(RUNTIME_DIR)
    else:
        with tarfile.open(archive) as bundle:
            bundle.extractall(RUNTIME_DIR, filter="data")


def ensure_node() -> Path:
    target = node_dir()
    if target.is_dir():
        exe = target / ("node.exe" if os.name == "nt" else "bin/node")
        if exe.is_file():
            print(f"Node 已存在: {exe}", flush=True)
            return target
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    archive_name, kind = platform_archive()
    archive = RUNTIME_DIR / archive_name
    if not archive.is_file():
        download(f"{NODE_MIRROR}/v{NODE_VERSION}/{archive_name}", archive)
    extract(archive, kind)
    archive.unlink(missing_ok=True)
    exe = target / ("node.exe" if os.name == "nt" else "bin/node")
    if not exe.is_file():
        raise SystemExit(f"Node extraction failed; expected {exe}")
    return target


def verify_dsh(node_dir_path: Path) -> bool:
    entry = RUNTIME_DIR / "dsh" / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
    if not entry.is_file():
        return False
    node = node_dir_path / ("node.exe" if os.name == "nt" else "bin/node")
    env = os.environ.copy()
    env.pop("NODE_OPTIONS", None)
    result = subprocess.run(
        [str(node), str(entry), "--version"],
        cwd=str(RUNTIME_DIR),
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode == 0:
        print(f"DSH 已存在: {result.stdout.strip()}", flush=True)
        return True
    return False


def install_dsh(node_dir_path: Path, force: bool) -> None:
    if not force and verify_dsh(node_dir_path):
        return
    prefix = RUNTIME_DIR / "dsh"
    if force and prefix.exists():
        print(f"删除旧 DSH 运行时: {prefix}", flush=True)
        shutil.rmtree(prefix)
    node = node_dir_path / ("node.exe" if os.name == "nt" else "bin/node")
    npm_cli = node_dir_path / "node_modules" / "npm" / "bin" / "npm-cli.js"
    env = os.environ.copy()
    env.pop("NODE_OPTIONS", None)
    env["PATH"] = f"{node.parent}{os.pathsep}{env.get('PATH', '')}"
    env["npm_config_cache"] = str(RUNTIME_DIR / "npm-cache")
    command = [
        str(node),
        str(npm_cli),
        "install",
        "--global",
        "--prefix",
        str(prefix),
        f"@deepseek-ai/dsh@{DSH_VERSION}",
        f"--registry={NPM_REGISTRY}",
        "--no-audit",
        "--no-fund",
    ]
    print("安装 DSH 运行时（约数百 MB，首次会较慢）…", flush=True)
    result = subprocess.run(command, env=env)
    if result.returncode != 0 and not verify_dsh(node_dir_path):
        raise SystemExit("DSH installation failed; review the npm output above")
    if result.returncode != 0:
        print("npm 返回非零退出码，但 DSH 已验证可运行，继续。", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Install a local Node.js 24 + DSH runtime")
    parser.add_argument("--force", action="store_true", help="Reinstall DSH")
    args = parser.parse_args()
    target = ensure_node()
    install_dsh(target, args.force)
    print("\n本地 DSH 运行时已就绪。", flush=True)
    print(f"  Node: {target}", flush=True)
    print(f"  DSH:  {RUNTIME_DIR / 'dsh'}", flush=True)


if __name__ == "__main__":
    main()
