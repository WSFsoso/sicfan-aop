#!/usr/bin/env python3
"""Build, verify and atomically deploy the host source tree to a remote Ubuntu server.

Develop and build on the host; do not edit the server tree directly.

Usage:
  python scripts/ubuntu_release.py deploy [--skip-backup]
  python scripts/ubuntu_release.py check

`deploy` first installs and runs `deploy/aop-pre-release-backup.sh` on the host
(encrypted full backup + plaintext SQLite snapshot + snapshot verification) and
aborts before changing the release or database if the backup fails. If a later
step (pip install, alembic upgrade, symlink switch, restart, /readyz) fails
after the backup succeeded, it automatically restores the database snapshot,
reinstalls the previous editable package, repoints `current`, restarts the
services and checks `/readyz` (`ROLLBACK_OK` / `ROLLBACK_INCOMPLETE`). Use
`--skip-backup` only for emergencies (then a failed deploy cannot restore the
database and reports `ROLLBACK_INCOMPLETE`).

Required environment:
  AOP_VM_HOST, AOP_VM_USER, AOP_VM_PASSWORD (or AOP_VM_KEY)
Optional:
  AOP_VM_PORT=22, AOP_VM_ROOT=/opt/aop, AOP_HEALTH=http://127.0.0.1:8787/readyz
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import tarfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".runtime" / "releases"
SOURCE_PATHS = [
    "server/hub",
    "server/web",
    "server/alembic",
    "server/alembic.ini",
    "server/pyproject.toml",
    "server/tests",
    "plugins/aop-terminal",
    "compat",
]
EXCLUDES = {".venv", "__pycache__", ".pytest_cache", "node_modules", ".git"}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def source_files() -> list[Path]:
    files: list[Path] = []
    for raw in SOURCE_PATHS:
        path = ROOT / raw
        if not path.exists():
            continue
        if path.is_file():
            files.append(path)
            continue
        for entry in path.rglob("*"):
            if entry.is_file() and not any(part in EXCLUDES for part in entry.parts):
                files.append(entry)
    return sorted(set(files))


def build() -> tuple[Path, dict[str, str], str]:
    files = source_files()
    manifest = {
        str(path.relative_to(ROOT)).replace("\\", "/"): sha256_bytes(path.read_bytes())
        for path in files
    }
    build_digest = sha256_bytes(
        "\n".join(f"{digest}  {name}" for name, digest in sorted(manifest.items())).encode()
    )
    release = f"{time.strftime('%Y%m%d-%H%M%S')}-{build_digest[:8]}"
    RUNTIME.mkdir(parents=True, exist_ok=True)
    archive = RUNTIME / f"aop-{release}.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for path in files:
            tar.add(path, arcname=str(path.relative_to(ROOT)))
    manifest_text = "\n".join(f"{digest}  {name}" for name, digest in sorted(manifest.items())) + "\n"
    (RUNTIME / "manifest.txt").write_text(manifest_text, encoding="utf-8")
    (RUNTIME / "release.json").write_text(
        json.dumps({"release": release, "source_sha256": build_digest, "files": len(files)}, indent=2),
        encoding="utf-8",
    )
    return archive, manifest, build_digest


def connect():
    import paramiko  # optional dev dependency

    host = os.environ.get("AOP_VM_HOST")
    user = os.environ.get("AOP_VM_USER", "aop")
    password = os.environ.get("AOP_VM_PASSWORD")
    key = os.environ.get("AOP_VM_KEY")
    if not host:
        raise SystemExit("AOP_VM_HOST is required")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    kwargs = {
        "hostname": host,
        "username": user,
        "port": int(os.environ.get("AOP_VM_PORT", "22")),
        "timeout": 20,
    }
    if key:
        kwargs["key_filename"] = key
    else:
        kwargs["password"] = password or ""
    client.connect(**kwargs)
    return client


def run(ssh, command: str, timeout: int = 300) -> str:
    stdin, stdout, stderr = ssh.exec_command(command, timeout=timeout, get_pty=True)
    output = (stdout.read() + stderr.read()).decode(errors="replace")
    code = stdout.channel.recv_exit_status()
    if code:
        raise RuntimeError(f"command failed ({code}): {command[:120]}\n{output[-2000:]}")
    return output


PRE_RELEASE_MARKER = "PRE_RELEASE_BACKUP_OK"
REMOTE_DB_PATH = "/var/lib/aop/hub.db"


def parse_backup_summary(output: str) -> dict[str, str]:
    for line in output.splitlines():
        line = line.strip()
        if line.startswith(PRE_RELEASE_MARKER + " "):
            fields: dict[str, str] = {}
            for part in line.split()[1:]:
                if "=" in part:
                    key, value = part.split("=", 1)
                    fields[key] = value
            if not fields.get("snapshot"):
                raise RuntimeError(f"pre-release backup summary missing snapshot: {line}")
            return fields
    raise RuntimeError("pre-release backup did not report PRE_RELEASE_BACKUP_OK")


def pre_release_backup(ssh, digest: str) -> dict[str, str]:
    """Install and run the host-side pre-release backup helper.

    Uploads `deploy/aop-pre-release-backup.sh` to the host, installs it as
    `/usr/local/bin/aop-pre-release-backup`, runs it as root and parses the
    `PRE_RELEASE_BACKUP_OK snapshot=... archive=... alembic=... users=...` line.
    """
    sftp = ssh.open_sftp()
    remote = f"/tmp/aop-pre-release-backup-{digest[:12]}.sh"
    try:
        sftp.put(str(ROOT / "deploy" / "aop-pre-release-backup.sh"), remote)
    finally:
        sftp.close()
    run(ssh, f"sudo install -m 0755 {remote} /usr/local/bin/aop-pre-release-backup && rm -f {remote}")
    output = run(ssh, "sudo /usr/local/bin/aop-pre-release-backup", timeout=600)
    print(output.strip())
    return parse_backup_summary(output)


def _verify_restored_database(ssh, expected_alembic: str | None, expected_users: str | None) -> None:
    command = (
        "cd /var/lib/aop && sudo -u aop /opt/aop/venv/bin/python -c "
        "\"import sqlite3; c=sqlite3.connect('/var/lib/aop/hub.db'); "
        "print(c.execute('select version_num from alembic_version').fetchone()[0], "
        "c.execute('pragma integrity_check').fetchone()[0], "
        "c.execute('select count(*) from users').fetchone()[0]); c.close()\""
    )
    output = run(ssh, command, timeout=120).strip()
    parts = output.split()
    if len(parts) < 3:
        raise RuntimeError(f"unexpected database verification output: {output!r}")
    revision, integrity, users = parts[0], parts[1], parts[2]
    if integrity != "ok":
        raise RuntimeError(f"restored database integrity_check={integrity}")
    if expected_alembic and expected_alembic != "none" and revision != expected_alembic:
        raise RuntimeError(f"restored database alembic={revision}, expected {expected_alembic}")
    if expected_users and users != expected_users:
        raise RuntimeError(f"restored database users={users}, expected {expected_users}")


def rollback(
    ssh,
    *,
    root: str,
    previous: str,
    backup: dict[str, str] | None,
    state: dict[str, bool],
) -> list[str]:
    """Best-effort automatic rollback after a post-backup deploy failure.

    Restores the database snapshot when migrations were attempted, reinstalls the
    previous editable package, points `current` back at the previous release,
    restarts the services when needed and verifies health. Returns human-readable
    problems; an empty list means rollback and verification succeeded.
    """
    errors: list[str] = []
    snapshot = (backup or {}).get("snapshot")
    expected_alembic = (backup or {}).get("alembic")
    expected_users = (backup or {}).get("users")
    if expected_users in (None, "", "-1"):
        expected_users = None

    def attempt(label: str, action) -> None:
        try:
            action()
        except Exception as exc:  # keep rolling back the remaining parts
            errors.append(f"{label}: {exc}")

    if state.get("migrate"):
        attempt(
            "stop services before database restore",
            lambda: run(ssh, "sudo systemctl stop aop aop-connector", timeout=120),
        )
        if snapshot:
            def restore_database() -> None:
                stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
                failed = f"{REMOTE_DB_PATH}.failed-{stamp}"
                run(
                    ssh,
                    f"sudo mv {REMOTE_DB_PATH} {failed} && "
                    f"( [ ! -e {REMOTE_DB_PATH}-wal ] || sudo mv {REMOTE_DB_PATH}-wal {failed}-wal ) && "
                    f"( [ ! -e {REMOTE_DB_PATH}-shm ] || sudo mv {REMOTE_DB_PATH}-shm {failed}-shm ) && "
                    f"sudo install -m 0644 -o aop -g aop {snapshot} {REMOTE_DB_PATH}",
                    timeout=120,
                )
                _verify_restored_database(ssh, expected_alembic, expected_users)

            attempt("restore database snapshot", restore_database)
        else:
            errors.append("restore database snapshot: no pre-release snapshot (deploy used --skip-backup)")

    if any(state.values()):
        if previous:
            attempt(
                "reinstall previous editable package",
                lambda: run(ssh, f"sudo /opt/aop/venv/bin/pip install -q --no-deps -e {previous}/server"),
            )
            attempt(
                "restore previous current symlink",
                lambda: run(ssh, f"sudo ln -sfn {previous} {root}/current"),
            )
        else:
            errors.append("restore previous release: no previous release recorded")

    if (state.get("services") or state.get("migrate")) and previous:
        attempt(
            "restart services",
            lambda: run(ssh, "sudo systemctl restart aop aop-connector", timeout=120),
        )
        time.sleep(3)

    health = os.environ.get("AOP_HEALTH", "http://127.0.0.1:8787/readyz")
    attempt("health check", lambda: run(ssh, f"curl -fsS --max-time 10 {health}", timeout=60))
    attempt("service status", lambda: run(ssh, "systemctl is-active aop aop-connector", timeout=60))
    return errors


def deploy(archive: Path, manifest: dict[str, str], digest: str, *, skip_backup: bool = False) -> None:
    ssh = connect()
    try:
        backup: dict[str, str] | None = None
        if skip_backup:
            print("pre-release backup skipped (--skip-backup)")
        else:
            backup = pre_release_backup(ssh, digest)
        root = os.environ.get("AOP_VM_ROOT", "/opt/aop")
        release_name = archive.name.removeprefix("aop-").removesuffix(".tar.gz")
        release = f"{root}/releases/{release_name}"
        previous = run(ssh, f"readlink -f {root}/current 2>/dev/null || true").strip()
        # Flags are set before each mutating step so a failed command still rolls back that step.
        state = {"pip": False, "migrate": False, "symlink": False, "services": False}
        try:
            sftp = ssh.open_sftp()
            remote_tar = f"/tmp/aop-{digest[:12]}.tar.gz"
            remote_manifest = f"/tmp/aop-{digest[:12]}.manifest"
            sftp.put(str(archive), remote_tar)
            sftp.put(str(RUNTIME / "manifest.txt"), remote_manifest)
            sftp.close()
            run(ssh, f"sudo mkdir -p {root}/releases && sudo rm -rf {release} && sudo mkdir -p {release}")
            run(ssh, f"sudo tar -xzf {remote_tar} -C {release}")
            run(ssh, f"sudo chown -R aop:aop {release}")
            run(ssh, f"cd {release} && sha256sum -c {remote_manifest}")
            state["pip"] = True
            run(ssh, f"sudo /opt/aop/venv/bin/pip install -q --no-deps -e {release}/server")
            state["migrate"] = True
            env = "$(sudo cat /etc/aop.env | grep -v '^#' | xargs)"
            run(
                ssh,
                f"cd {release}/server && sudo -u aop env {env} "
                f"/opt/aop/venv/bin/alembic -c alembic.ini upgrade head",
            )
            state["symlink"] = True
            run(ssh, f"sudo ln -sfn {release} {root}/current")
            state["services"] = True
            write_services(ssh, root)
            run(ssh, "sudo systemctl daemon-reload && sudo systemctl enable aop aop-connector >/dev/null && sudo systemctl restart aop aop-connector")
            health = os.environ.get("AOP_HEALTH", "http://127.0.0.1:8787/readyz")
            time.sleep(3)
            run(ssh, f"curl -fsS --max-time 10 {health}")
            run(ssh, "systemctl is-active aop aop-connector")
            print(f"deployed {release} ({digest[:12]})")
        except Exception as exc:
            if not any(state.values()):
                print("deploy failed before changing the release install or database; nothing to roll back")
                raise
            try:
                errors = rollback(ssh, root=root, previous=previous, backup=backup, state=state)
            except Exception as rollback_exc:  # defensive: never lose the original deploy error
                errors = [f"rollback crashed: {rollback_exc}"]
            if errors:
                raise RuntimeError(
                    f"deploy failed ({exc}); rollback incomplete: {'; '.join(errors)}"
                ) from exc
            restored = "db" if state.get("migrate") else "no-db-change"
            print(f"ROLLBACK_OK previous={previous or 'none'} restored={restored}")
            raise
    finally:
        ssh.close()


def write_services(ssh, root: str) -> None:
    aop = f"""sudo tee /etc/systemd/system/aop.service >/dev/null <<'EOF'
[Unit]
Description=SicFAN
After=network.target

[Service]
Type=simple
User=aop
Group=aop
WorkingDirectory={root}/current/server
EnvironmentFile=/etc/aop.env
ExecStart={root}/venv/bin/uvicorn hub.main:app --host 127.0.0.1 --port 8787
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
"""
    connector = f"""sudo tee /etc/systemd/system/aop-connector.service >/dev/null <<'EOF'
[Unit]
Description=SicFAN DSH terminal connector
After=network.target aop.service

[Service]
Type=simple
User=aop
Group=aop
WorkingDirectory={root}/current/plugins/aop-terminal/connector
EnvironmentFile=/etc/aop-connector.env
ExecStartPre=/bin/sh -c 'for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30; do curl -fsS --max-time 1 http://127.0.0.1:8787/readyz >/dev/null 2>&1 && exit 0; sleep 1; done; exit 1'
ExecStart=/opt/aop/node/bin/node {root}/current/plugins/aop-terminal/connector/index.mjs
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
"""
    run(ssh, aop)
    run(ssh, connector)


def check(manifest: dict[str, str]) -> None:
    ssh = connect()
    root = os.environ.get("AOP_VM_ROOT", "/opt/aop")
    remote = f"/tmp/aop-check-{int(time.time())}.manifest"
    sftp = ssh.open_sftp()
    sftp.put(str(RUNTIME / "manifest.txt"), remote)
    sftp.close()
    try:
        output = run(ssh, f"cd {root}/current && sha256sum -c {remote}")
        print(output)
        print(f"consistent: {len(manifest)} files")
    finally:
        ssh.close()


def main() -> None:
    args = sys.argv[1:]
    flags = {arg for arg in args if arg.startswith("--")}
    positional = [arg for arg in args if not arg.startswith("--")]
    unknown = flags - {"--skip-backup"}
    if unknown or len(positional) > 1:
        raise SystemExit("usage: ubuntu_release.py [deploy [--skip-backup]|check]")
    mode = positional[0] if positional else "deploy"
    archive, manifest, digest = build()
    if mode == "check":
        check(manifest)
    elif mode == "deploy":
        deploy(archive, manifest, digest, skip_backup="--skip-backup" in flags)
    else:
        raise SystemExit("usage: ubuntu_release.py [deploy [--skip-backup]|check]")


if __name__ == "__main__":
    main()
