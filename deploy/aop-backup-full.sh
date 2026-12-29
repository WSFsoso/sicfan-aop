#!/usr/bin/env bash
# Encrypted full backup for AOP single-node deployments.
#
# Runs `aop backup --full --encrypt` (SQLite snapshot + DSH_HOME + workspace +
# HUB_* environment snapshot) with HUB_BACKUP_ENCRYPTION_KEY from the service
# environment file, verifies the archive can be opened with inspect-backup,
# optionally copies it off-site (rsync/scp), and prunes local archives older
# than AOP_BACKUP_KEEP_DAYS.
#
# Install (example):
#   sudo install -m 0755 deploy/aop-backup-full.sh /usr/local/bin/aop-backup-full
#   sudo install -m 0644 deploy/aop-backup-full.service deploy/aop-backup-full.timer /etc/systemd/system/
#   sudo systemctl daemon-reload && sudo systemctl enable --now aop-backup-full.timer
#
# Environment overrides:
#   AOP_ENV_FILE=/etc/aop.env
#   AOP_BACKUP_DIR=/var/backups/aop
#   AOP_BACKUP_KEEP_DAYS=14
#   AOP_BACKUP_REMOTE=backup@host:/srv/aop-backups   # optional off-site copy (rsync over SSH)
#   AOP_BIN=/opt/aop/venv/bin/aop
set -euo pipefail

ENV_FILE="${AOP_ENV_FILE:-/etc/aop.env}"
DEST="${AOP_BACKUP_DIR:-/var/backups/aop}"
KEEP_DAYS="${AOP_BACKUP_KEEP_DAYS:-14}"
REMOTE="${AOP_BACKUP_REMOTE:-}"
AOP_BIN="${AOP_BIN:-/opt/aop/venv/bin/aop}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="$DEST/aop-full-$STAMP.tar.gz.enc"

if [[ ! -r "$ENV_FILE" ]]; then
  echo "environment file not readable: $ENV_FILE" >&2
  exit 2
fi
if ! /usr/bin/grep -q '^HUB_BACKUP_ENCRYPTION_KEY=' "$ENV_FILE"; then
  echo "HUB_BACKUP_ENCRYPTION_KEY is not set in $ENV_FILE" >&2
  exit 2
fi

install -d -m 0700 "$DEST"
umask 077

set -a
# shellcheck disable=SC1090
. "$ENV_FILE"
set +a

"$AOP_BIN" backup --full --encrypt --env-file "$ENV_FILE" --output "$OUT"
"$AOP_BIN" inspect-backup --encrypted --input "$OUT" >/dev/null
chmod 600 "$OUT"

if [[ -n "$REMOTE" ]]; then
  if command -v rsync >/dev/null 2>&1; then
    rsync -a --chmod=F600 "$OUT" "${REMOTE%/}/"
  else
    scp -q -p "$OUT" "${REMOTE%/}/"
  fi
  echo "offsite copy: ${REMOTE%/}/$(basename "$OUT")"
fi

find "$DEST" -type f -name 'aop-full-*.tar.gz.enc' -mtime +"$KEEP_DAYS" -delete
echo "full backup: $OUT"
