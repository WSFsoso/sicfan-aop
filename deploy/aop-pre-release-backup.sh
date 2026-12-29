#!/usr/bin/env bash
# Pre-release backup for AOP single-node deployments.
#
# Run as root (sudo) before a release deploy. It:
#   1. triggers the encrypted full backup unit (aop-backup-full.service) and
#      confirms a fresh archive was produced under AOP_BACKUP_DIR;
#   2. takes a consistent plaintext SQLite snapshot through
#      `aop backup --output`, executed as the service user so no root-owned
#      hub.db-wal / hub.db-shm files are created;
#   3. verifies the snapshot (integrity_check=ok) and prints the paths for the
#      release record.
#
# Exits non-zero on any failure, so `ubuntu_release.py deploy` aborts before it
# changes the release, the editable install or the database.
#
# Environment overrides:
#   AOP_ENV_FILE=/etc/aop.env
#   AOP_BACKUP_DIR=/var/backups/aop
#   AOP_BIN=/opt/aop/venv/bin/aop
#   AOP_PYTHON=/opt/aop/venv/bin/python
#   AOP_PRE_RELEASE_FULL_UNIT=aop-backup-full.service
#   AOP_PRE_RELEASE_SERVICE_USER=aop
#   AOP_PRE_RELEASE_KEEP=10          # keep the newest N hub-pre-alembic-*.db snapshots
#   AOP_PRE_RELEASE_SKIP_FULL=1      # skip the encrypted full backup (emergency only)
set -euo pipefail

ENV_FILE="${AOP_ENV_FILE:-/etc/aop.env}"
DEST="${AOP_BACKUP_DIR:-/var/backups/aop}"
AOP_BIN="${AOP_BIN:-/opt/aop/venv/bin/aop}"
PYTHON_BIN="${AOP_PYTHON:-/opt/aop/venv/bin/python}"
FULL_UNIT="${AOP_PRE_RELEASE_FULL_UNIT:-aop-backup-full.service}"
SERVICE_USER="${AOP_PRE_RELEASE_SERVICE_USER:-aop}"
KEEP="${AOP_PRE_RELEASE_KEEP:-10}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "aop-pre-release-backup: must run as root (use sudo)" >&2
  exit 2
fi
if [[ ! -r "$ENV_FILE" ]]; then
  echo "aop-pre-release-backup: environment file not readable: $ENV_FILE" >&2
  exit 2
fi
if ! command -v runuser >/dev/null 2>&1; then
  echo "aop-pre-release-backup: runuser not found" >&2
  exit 2
fi
if ! SERVICE_HOME="$(getent passwd "$SERVICE_USER" | cut -d: -f6)" || [[ -z "$SERVICE_HOME" ]]; then
  echo "aop-pre-release-backup: service user not found: $SERVICE_USER" >&2
  exit 2
fi

install -d -m 0700 "$DEST"
umask 077

# 1) Encrypted full backup (SQLite + DSH_HOME + workspace + env snapshot).
ARCHIVE=""
if [[ "${AOP_PRE_RELEASE_SKIP_FULL:-0}" != "1" ]]; then
  if ! systemctl cat "$FULL_UNIT" >/dev/null 2>&1; then
    echo "aop-pre-release-backup: unit not installed: $FULL_UNIT (set AOP_PRE_RELEASE_SKIP_FULL=1 to skip)" >&2
    exit 3
  fi
  BEFORE="$(ls -1t "$DEST"/aop-full-*.tar.gz.enc 2>/dev/null | head -n 1 || true)"
  systemctl start "$FULL_UNIT"
  RESULT="$(systemctl show -p Result --value "$FULL_UNIT" 2>/dev/null || true)"
  if [[ "$RESULT" != "success" ]]; then
    echo "aop-pre-release-backup: full backup failed: Result=${RESULT:-unknown}" >&2
    exit 4
  fi
  ARCHIVE="$(ls -1t "$DEST"/aop-full-*.tar.gz.enc 2>/dev/null | head -n 1 || true)"
  if [[ -z "$ARCHIVE" || "$ARCHIVE" == "$BEFORE" || ! -s "$ARCHIVE" ]]; then
    echo "aop-pre-release-backup: full backup archive missing or not refreshed under $DEST" >&2
    exit 4
  fi
  chmod 600 "$ARCHIVE"
fi

# 2) Plaintext single-database snapshot as the service user.
SNAP="$DEST/hub-pre-alembic-$STAMP.db"
if [[ -e "$SNAP" ]]; then
  echo "aop-pre-release-backup: snapshot already exists: $SNAP" >&2
  exit 5
fi

TMP="$(mktemp -d "${TMPDIR:-/tmp}/aop-pre-release.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
chmod 0700 "$TMP"
chown "$SERVICE_USER:$SERVICE_USER" "$TMP"

set -a
# shellcheck disable=SC1090
. "$ENV_FILE"
set +a

# Run from the temporary directory (owned by the service user) so pydantic's
# relative ".env" lookup does not try to stat files in root-only directories
# such as /root.
(
  cd "$TMP"
  runuser -u "$SERVICE_USER" --preserve-environment -- \
    env HOME="$SERVICE_HOME" USER="$SERVICE_USER" LOGNAME="$SERVICE_USER" \
    "$AOP_BIN" backup --output "$TMP/hub-pre-alembic-$STAMP.db" >/dev/null
)

install -m 0600 -o root -g root "$TMP/hub-pre-alembic-$STAMP.db" "$SNAP"

# 3) Verify the snapshot without touching it (read-only immutable open).
VERIFY="$("$PYTHON_BIN" - "$SNAP" <<'PY'
import sqlite3
import sys

connection = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro&immutable=1", uri=True)
try:
    integrity = connection.execute("pragma integrity_check").fetchone()[0]
    try:
        revision = connection.execute("select version_num from alembic_version").fetchone()
    except sqlite3.OperationalError:
        revision = None
    try:
        users = connection.execute("select count(*) from users").fetchone()[0]
    except sqlite3.OperationalError:
        users = -1
finally:
    connection.close()
print(revision[0] if revision else "none", integrity, users)
PY
)"
read -r REVISION INTEGRITY USERS <<<"$VERIFY"
if [[ "$INTEGRITY" != "ok" ]]; then
  echo "aop-pre-release-backup: snapshot verification failed: integrity=$INTEGRITY" >&2
  exit 6
fi

# Keep only the newest KEEP snapshots (full archives rotate via aop-backup-full).
if [[ "$KEEP" =~ ^[0-9]+$ ]] && (( KEEP > 0 )); then
  mapfile -t SNAPSHOTS < <(ls -1t "$DEST"/hub-pre-alembic-*.db 2>/dev/null || true)
  if (( ${#SNAPSHOTS[@]} > KEEP )); then
    for OLD in "${SNAPSHOTS[@]:KEEP}"; do
      rm -f -- "$OLD"
    done
  fi
fi

echo "PRE_RELEASE_BACKUP_OK snapshot=$SNAP archive=${ARCHIVE:-skipped} alembic=$REVISION integrity=$INTEGRITY users=$USERS"
