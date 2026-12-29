#!/usr/bin/env bash
set -euo pipefail

BACKUP="${1:-$(ls -1t /var/backups/aop/aop-*.db 2>/dev/null | head -1)}"
DB="/var/lib/aop/aop.db"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
SAFETY="$DB.pre-restore-$STAMP"

if [[ -z "${BACKUP}" || ! -f "${BACKUP}" ]]; then
  echo "backup not found" >&2
  exit 2
fi

/opt/aop/venv/bin/python - "$BACKUP" <<'PY'
import sqlite3
import sys
path = sys.argv[1]
with sqlite3.connect(path) as db:
    result = db.execute("PRAGMA integrity_check").fetchone()[0]
    if result != "ok":
        raise SystemExit(f"backup integrity failed: {result}")
PY

cp -a "$DB" "$SAFETY"
systemctl stop aop-connector aop
rm -f "$DB-wal" "$DB-shm"
cp "$BACKUP" "$DB"
chown aop:aop "$DB"
chmod 600 "$DB"
systemctl start aop
READY=0
for _ in $(seq 1 30); do
  if curl -fsS --max-time 2 http://127.0.0.1:8787/readyz >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 1
done
if [[ "$READY" != "1" ]]; then
  systemctl stop aop || true
  cp "$SAFETY" "$DB"
  chown aop:aop "$DB"
  systemctl start aop || true
  systemctl start aop-connector || true
  echo "restore failed; rolled back to $SAFETY" >&2
  exit 1
fi
systemctl start aop-connector
echo "restored: $BACKUP"
echo "safety: $SAFETY"
