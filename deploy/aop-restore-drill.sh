#!/usr/bin/env bash
# Restore drill for AOP encrypted full backups.
#
# Restores the newest encrypted full backup from AOP_BACKUP_DIR into a
# throwaway directory, verifies the restored SQLite database (integrity_check,
# users table) and DSH_HOME files, prints one RESTORE_DRILL_OK line, then
# deletes the throwaway copy. Live data is never touched.
#
# Install (example):
#   sudo install -m 0755 deploy/aop-restore-drill.sh /usr/local/bin/aop-restore-drill
#   sudo install -m 0644 deploy/aop-restore-drill.service deploy/aop-restore-drill.timer /etc/systemd/system/
#   sudo systemctl daemon-reload && sudo systemctl enable --now aop-restore-drill.timer
#
# Exit codes: 0 drill passed, 1 drill failed, 2 preconditions not met.
set -euo pipefail

ENV_FILE="${AOP_ENV_FILE:-/etc/aop.env}"
DEST="${AOP_BACKUP_DIR:-/var/backups/aop}"
AOP_BIN="${AOP_BIN:-/opt/aop/venv/bin/aop}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

log() { echo "restore-drill[$STAMP]: $*"; }
fail() { echo "restore-drill[$STAMP]: FAILED: $*" >&2; exit 1; }

command -v python3 >/dev/null 2>&1 || { echo "python3 is required" >&2; exit 2; }
[[ -r "$ENV_FILE" ]] || { echo "environment file not readable: $ENV_FILE" >&2; exit 2; }
[[ -x "$AOP_BIN" ]] || { echo "aop binary not executable: $AOP_BIN" >&2; exit 2; }

LATEST="$(find "$DEST" -maxdepth 1 -type f -name 'aop-full-*.tar.gz.enc' -printf '%T@ %p\n' 2>/dev/null | sort -n | tail -1 | cut -d' ' -f2-)"
[[ -n "$LATEST" && -r "$LATEST" ]] || fail "no encrypted full backup found in $DEST"

TMP="$(mktemp -d /var/tmp/aop-restore-drill.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

set -a
# shellcheck disable=SC1090
. "$ENV_FILE"
set +a

"$AOP_BIN" inspect-backup --encrypted --input "$LATEST" > "$TMP/manifest.json" \
  || fail "inspect-backup failed for $LATEST"
"$AOP_BIN" restore-backup --encrypted --input "$LATEST" --target-dir "$TMP/restore" > "$TMP/restore.json" \
  || fail "restore-backup failed for $LATEST"

DB="$TMP/restore/db/hub.db"
[[ -f "$DB" ]] || fail "restored database missing: db/hub.db"

VERIFY="$(python3 - "$DB" "$TMP/restore" <<'PY'
import json
import sqlite3
import sys
from pathlib import Path

db_path, root = sys.argv[1], Path(sys.argv[2])
with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok":
        raise SystemExit(f"integrity_check failed: {integrity}")
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "users" not in tables:
        raise SystemExit("users table missing")
    users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if users < 1:
        raise SystemExit("restored database has no users")
    alembic = None
    if "alembic_version" in tables:
        row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        alembic = row[0] if row else None
homes = root / "dsh_home"
home_files = sum(1 for p in homes.rglob("*") if p.is_file()) if homes.is_dir() else 0
print(json.dumps({"integrity": integrity, "users": users, "alembic": alembic, "dsh_home_files": home_files}))
PY
)" || fail "verification failed for $LATEST"

log "RESTORE_DRILL_OK archive=$(basename "$LATEST") $VERIFY"
