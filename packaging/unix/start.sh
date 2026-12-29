#!/usr/bin/env bash
# Start the SicFAN hub from a portable installation.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if [ -x "$ROOT/.venv/bin/python" ]; then
  PY="$ROOT/.venv/bin/python"
elif [ -x "$ROOT/.venv/Scripts/python.exe" ]; then
  PY="$ROOT/.venv/Scripts/python.exe"
else
  echo "错误: 尚未安装，请先运行 ./install.sh" >&2
  exit 1
fi
if [ ! -f "$ROOT/.env" ]; then
  echo "错误: 缺少 .env，请先运行 ./install.sh" >&2
  exit 1
fi

BIND_HOST="${SICFAN_HOST:-127.0.0.1}"
PORT="${SICFAN_PORT:-8787}"

"$PY" -m alembic -c "$ROOT/server/alembic.ini" upgrade head
echo "SicFAN 控制台: http://${BIND_HOST}:${PORT}/web/  (Ctrl+C 停止)"
exec "$PY" -m uvicorn hub.main:app --host "$BIND_HOST" --port "$PORT"
