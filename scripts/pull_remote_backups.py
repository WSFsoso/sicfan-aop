#!/usr/bin/env python3
"""Pull encrypted AOP full backups from a remote SFTP-only account to this machine.

Uses only the Python standard library and the system OpenSSH `sftp` client.
Designed for scheduled off-site pulls (e.g. Windows Task Scheduler with
StartWhenAvailable). Already-downloaded files (same name and non-zero size) are
skipped so repeated runs are idempotent.

Example:
  python scripts/pull_remote_backups.py \
      --host 203.0.113.10 --user aopbk --key /path/to/aop_backup_pull_ed25519 \
      --remote-dir / --dest /path/to/offsite-backups
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


def find_sftp() -> str:
    # Prefer native Windows OpenSSH over MSYS/Git sftp, which rewrites remote "/".
    if os.name == "nt":
        native = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "OpenSSH" / "sftp.exe"
        if native.is_file():
            return str(native)
    return "sftp"

BACKUP_RE = re.compile(r"^aop-full-\d{8}T\d{6}Z\.tar\.gz\.enc$")


def run_sftp_batch(host: str, port: int, user: str, key: Path, lines: list[str], cwd: Path | None = None) -> str:
    with tempfile.NamedTemporaryFile("w", suffix=".sftp", delete=False, encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
        batch_path = fh.name
    try:
        cmd = [
            find_sftp(),
            "-q",
            "-b",
            batch_path,
            "-i",
            str(key),
            "-P",
            str(port),
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=accept-new",
            f"{user}@{host}",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600, cwd=str(cwd) if cwd else None)
        if proc.returncode != 0:
            raise RuntimeError(f"sftp failed ({proc.returncode}): {proc.stderr.strip()}")
        return proc.stdout
    finally:
        Path(batch_path).unlink(missing_ok=True)


def list_remote_backups(host: str, port: int, user: str, key: Path, remote_dir: str) -> list[str]:
    # When remote_dir is "/" (chroot root), list cwd "." to avoid MSYS absolute-path quirks.
    target = "." if remote_dir in ("", ".", "/") else remote_dir
    out = run_sftp_batch(host, port, user, key, [f"ls -1 {target}"])
    names = []
    for raw in out.splitlines():
        name = raw.strip().split("/")[-1]
        if BACKUP_RE.match(name):
            names.append(name)
    return sorted(set(names))


def main() -> int:
    parser = argparse.ArgumentParser(description="Pull encrypted AOP backups over SFTP")
    parser.add_argument("--host", required=True)
    parser.add_argument("--user", default="aopbk")
    parser.add_argument("--port", type=int, default=22)
    parser.add_argument("--key", required=True, type=Path)
    parser.add_argument("--remote-dir", default=".", help="Remote directory relative to SFTP root (default: .)")
    parser.add_argument("--dest", required=True, type=Path)
    parser.add_argument("--keep-last", type=int, default=0, help="If >0, keep only newest N local archives")
    args = parser.parse_args()

    key = args.key.resolve()
    if not key.is_file():
        print(f"key not found: {key}", file=sys.stderr)
        return 2
    args.dest.mkdir(parents=True, exist_ok=True)

    remote = list_remote_backups(args.host, args.port, args.user, key, args.remote_dir)
    if not remote:
        print("no remote backup archives found", file=sys.stderr)
        return 1

    prefix = args.remote_dir.rstrip("/")
    fetched = 0
    for name in remote:
        dest_file = args.dest / name
        if dest_file.exists() and dest_file.stat().st_size > 0:
            continue
        tmp_file = args.dest / (name + ".partial")
        tmp_file.unlink(missing_ok=True)
        remote_path = f"{prefix}/{name}" if prefix else name
        run_sftp_batch(
            args.host, args.port, args.user, key,
            [f"get {remote_path} {tmp_file.name}"],
            cwd=args.dest,
        )
        if not tmp_file.exists() or tmp_file.stat().st_size == 0:
            print(f"downloaded file missing or empty: {name}", file=sys.stderr)
            return 1
        tmp_file.replace(dest_file)
        fetched += 1
        print(f"pulled {name} ({dest_file.stat().st_size} bytes)")

    if args.keep_last > 0:
        local = sorted(f for f in args.dest.glob("aop-full-*.tar.gz.enc") if BACKUP_RE.match(f.name))
        for old in local[: -args.keep_last]:
            old.unlink()
            print(f"pruned local {old.name}")

    print(f"OK remote={len(remote)} new={fetched} dest={args.dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
