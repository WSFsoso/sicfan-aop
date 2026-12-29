#!/usr/bin/env bash
set -euo pipefail

DB="/var/lib/aop/aop.db"
DEST="/var/backups/aop"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
TMP="$DEST/.aop-$STAMP.db"
OUT="$DEST/aop-$STAMP.db"

install -d -m 0700 "$DEST"
/opt/aop/venv/bin/python - "$DB" "$TMP" <<'PY'
import sqlite3
import sys

source, target = sys.argv[1], sys.argv[2]
with sqlite3.connect(source) as src, sqlite3.connect(target) as dst:
    src.backup(dst)
    result = dst.execute("PRAGMA integrity_check").fetchone()[0]
    if result != "ok":
        raise SystemExit(f"backup integrity check failed: {result}")
PY
chmod 600 "$TMP"
mv "$TMP" "$OUT"
find "$DEST" -type f -name 'aop-*.db' -mtime +7 -delete
echo "backup: $OUT"
