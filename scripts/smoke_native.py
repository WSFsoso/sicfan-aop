#!/usr/bin/env python3
"""Smoke-test a built native SicFAN artifact on the current platform.

Locates the native artifact in ``dist/native`` (or ``--artifact``), extracts it
to a temporary directory, starts the executable on a free port with a separate
working directory, and verifies:

* first-run ``.env`` generation (fresh secrets) and data directories
* Alembic migrations reached the latest revision
* ``/healthz``, ``/readyz``, ``/web/``, ``/web/app.js`` and bootstrap status

Usage:
  python scripts/smoke_native.py [--artifact path] [--output dist/native]
"""
from __future__ import annotations

import argparse
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "dist" / "native"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def fetch(url: str, timeout: float = 5.0) -> tuple[int, str, dict]:
    try:
        with OPENER.open(url, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            return response.status, body, dict(response.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace"), dict(exc.headers)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def expected_head() -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config(str(ROOT / "server" / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "server" / "alembic"))
    heads = ScriptDirectory.from_config(config).get_heads()
    if len(heads) != 1:
        raise SystemExit(f"expected exactly one alembic head, got {heads}")
    return heads[0]


def platform_name() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def locate_artifact(output_dir: Path, explicit: str | None) -> Path:
    if explicit:
        path = Path(explicit).resolve()
        if not path.is_file():
            raise SystemExit(f"artifact not found: {path}")
        return path
    name = platform_name()
    if name == "windows":
        candidates = sorted(output_dir.glob("SicFAN-*-windows-*.exe"))
    else:
        candidates = sorted(output_dir.glob("SicFAN-*-native.tar.gz"))
    candidates = [item for item in candidates if item.is_file()]
    if not candidates:
        raise SystemExit(f"no native artifact for {name} in {output_dir}")
    return candidates[-1]


def prepare_executable(artifact: Path, work_root: Path) -> tuple[Path, Path]:
    """Return (executable path, app home directory) in the temp workspace."""
    if artifact.suffix == ".exe":
        app_dir = work_root / "app"
        app_dir.mkdir(parents=True, exist_ok=True)
        target = app_dir / artifact.name
        shutil.copyfile(artifact, target)
        return target, app_dir
    extract_dir = work_root / "extract"
    extract_dir.mkdir(parents=True, exist_ok=True)
    if artifact.suffix == ".zip":
        with zipfile.ZipFile(artifact) as archive:
            archive.extractall(extract_dir)
    else:
        with tarfile.open(artifact, "r:gz") as archive:
            archive.extractall(extract_dir, filter="data")
    tops = sorted(path for path in extract_dir.iterdir() if path.is_dir())
    if not tops:
        raise SystemExit(f"no top-level directory in {artifact}")
    top = tops[0]
    exe = top / ("SicFAN.exe" if os.name == "nt" else "SicFAN")
    if not exe.is_file():
        raise SystemExit(f"executable not found in {artifact}: {exe}")
    if os.name != "nt":
        exe.chmod(exe.stat().st_mode | 0o755)
    return exe, top


def wait_port_closed(port: int, timeout: float = 20.0) -> None:
    """Wait until nothing is listening on the loopback port anymore."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.5)
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                return
        time.sleep(0.25)


def stop_process(proc: subprocess.Popen, port: int | None = None) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True,
            timeout=30,
        )
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)
    if port is not None:
        wait_port_closed(port)
    # PyInstaller onefile bootloaders hold the executable/database handles for
    # a moment after process termination on Windows; let teardown settle.
    time.sleep(0.5)


def read_database_state(db_path: Path, timeout: float = 20.0) -> tuple[str | None, set[str]]:
    """Read Alembic revision and table names, retrying transient SQLite locks."""
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            connection = sqlite3.connect(db_path, timeout=10)
            try:
                row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
                tables = {
                    item[0]
                    for item in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
                }
            finally:
                connection.close()
            return (row[0] if row else None), tables
        except sqlite3.OperationalError as exc:
            last_error = exc
            time.sleep(0.5)
    raise SystemExit(f"unable to read database {db_path}: {last_error}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke-test a native SicFAN artifact")
    parser.add_argument("--artifact", default=None)
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    args = parser.parse_args()

    artifact = locate_artifact(Path(args.output).resolve(), args.artifact)
    head = expected_head()
    port = free_port()
    print(f"Smoke-testing {artifact.name} on port {port} (expected revision {head})", flush=True)

    with tempfile.TemporaryDirectory(prefix="sicfan-smoke-", ignore_cleanup_errors=True) as tmp:
        tmp_path = Path(tmp)
        exe, home = prepare_executable(artifact, tmp_path)
        version = subprocess.run(
            [str(exe), "--version"], capture_output=True, text=True, timeout=180
        )
        if version.returncode != 0 or "SicFAN" not in version.stdout:
            raise SystemExit(
                f"--version failed: rc={version.returncode} out={version.stdout!r} err={version.stderr!r}"
            )
        print("version:", version.stdout.strip(), flush=True)

        log_path = tmp_path / "server.log"
        env = os.environ.copy()
        for key in list(env):
            if key.startswith("HUB_") or key == "SICFAN_HOME":
                env.pop(key, None)
        env["SICFAN_NO_BROWSER"] = "1"
        cwd = tmp_path / "cwd"
        cwd.mkdir()
        with log_path.open("wb") as log_handle:
            proc = subprocess.Popen(
                [str(exe), "--port", str(port), "--no-browser"],
                cwd=str(cwd),
                env=env,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                start_new_session=(os.name != "nt"),
            )
            try:
                ready = False
                deadline = time.monotonic() + 180
                last_error = ""
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        break
                    try:
                        status, body, _ = fetch(f"http://127.0.0.1:{port}/readyz", timeout=2)
                        if status == 200 and "ready" in body:
                            ready = True
                            break
                    except Exception as exc:  # noqa: BLE001
                        last_error = repr(exc)
                    time.sleep(0.5)
                if not ready:
                    print(log_path.read_text(encoding="utf-8", errors="replace")[-4000:])
                    raise SystemExit(
                        f"server did not become ready: rc={proc.poll()} err={last_error}"
                    )

                status, body, _ = fetch(f"http://127.0.0.1:{port}/healthz")
                assert status == 200 and '"ok"' in body, (status, body)
                status, html, headers = fetch(f"http://127.0.0.1:{port}/web/")
                lowered = {key.lower() for key in headers}
                assert status == 200 and "SicFAN" in html, (status, len(html))
                assert "content-security-policy" in lowered
                status, js, _ = fetch(f"http://127.0.0.1:{port}/web/app.js")
                assert status == 200 and len(js) > 50_000, (status, len(js))
                status, boot, _ = fetch(f"http://127.0.0.1:{port}/api/v1/bootstrap/status")
                assert status == 200 and '"bootstrap_token_configured":true' in boot, (status, boot)
                status, _, _ = fetch(f"http://127.0.0.1:{port}/api/v1/auth/me")
                assert status == 503, f"expected setup_required 503, got {status}"
                print(
                    "http checks ok:",
                    f"web={len(html)}b app.js={len(js)}b bootstrap=configured",
                    flush=True,
                )
            finally:
                stop_process(proc, port)

        env_file = home / ".env"
        if not env_file.is_file():
            raise SystemExit(f"first run did not create {env_file}")
        if (cwd / ".env").exists():
            raise SystemExit(".env must be created in the app home, not the working directory")
        env_text = env_file.read_text(encoding="utf-8")
        for key, expected_len in (
            ("HUB_JWT_SECRET", 64),
            ("HUB_BOOTSTRAP_TOKEN", 48),
            ("HUB_CREDENTIAL_ENCRYPTION_KEY", 64),
            ("HUB_BACKUP_ENCRYPTION_KEY", 64),
        ):
            line = next((item for item in env_text.splitlines() if item.startswith(key + "=")), "")
            value = line.split("=", 1)[1] if "=" in line else ""
            if len(value) != expected_len:
                raise SystemExit(f"{key} not generated with expected length: {line!r}")
        db_path = home / "data" / "hub.db"
        if not db_path.is_file():
            raise SystemExit(f"database not created: {db_path}")
        revision, tables = read_database_state(db_path)
        if revision != head:
            raise SystemExit(f"alembic revision mismatch: {revision!r} != {head!r}")
        missing = {"users", "plugin_installations", "workspace_instances"} - tables
        if missing:
            raise SystemExit(f"missing tables after migrations: {sorted(missing)}")
        for relative in ("data/dsh-home", "data/workspaces", "data/logs"):
            if not (home / relative).is_dir():
                raise SystemExit(f"missing runtime directory: {relative}")
        print(f"state checks ok: env generated, revision {revision}, {len(tables)} tables", flush=True)
    print("NATIVE_SMOKE_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
