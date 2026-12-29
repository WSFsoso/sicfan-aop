#!/usr/bin/env bash
# SicFAN portable installer for Linux / macOS (also works under Git Bash on Windows).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

WITH_DSH=0
for arg in "$@"; do
  case "$arg" in
    --with-dsh) WITH_DSH=1 ;;
    -h|--help)
      echo "用法: ./install.sh [--with-dsh]"
      echo "  --with-dsh  额外下载 Node 24 + DeepSeek Harness (DSH) 到 .runtime/（需要网络）"
      exit 0
      ;;
    *) echo "未知参数: $arg (可用: --with-dsh, --help)" >&2; exit 2 ;;
  esac
done

find_python() {
  if [ -n "${SICFAN_PYTHON:-}" ]; then
    echo "$SICFAN_PYTHON"
    return 0
  fi
  for candidate in python3.13 python3.12 python3 python; do
    if command -v "$candidate" >/dev/null 2>&1; then
      if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' >/dev/null 2>&1; then
        command -v "$candidate"
        return 0
      fi
    fi
  done
  return 1
}

PYTHON_BIN="$(find_python || true)"
if [ -z "$PYTHON_BIN" ]; then
  echo "错误: 需要 Python 3.12 或更高版本（未在 PATH 中找到）。" >&2
  exit 1
fi
echo "[1/4] 使用 Python: $("$PYTHON_BIN" --version 2>&1) ($PYTHON_BIN)"

if [ ! -d "$ROOT/.venv" ]; then
  "$PYTHON_BIN" -m venv "$ROOT/.venv"
fi
if [ -x "$ROOT/.venv/bin/python" ]; then
  PY="$ROOT/.venv/bin/python"
elif [ -x "$ROOT/.venv/Scripts/python.exe" ]; then
  PY="$ROOT/.venv/Scripts/python.exe"
else
  echo "错误: 虚拟环境创建失败: $ROOT/.venv" >&2
  exit 1
fi

echo "[2/4] 安装 SicFAN 中枢与依赖（首次需要网络，约 1-3 分钟）..."
"$PY" -m pip install --disable-pip-version-check -e "$ROOT/server"

echo "[3/4] 生成 .env、数据目录..."
mkdir -p "$ROOT/data/dsh-home" "$ROOT/data/workspaces" "$ROOT/data/logs"
"$PY" "$ROOT/tools/generate_env.py" "$ROOT/.env" "$ROOT/server/.env.example"

if [ "$WITH_DSH" = "1" ]; then
  echo "[可选] 下载并安装 Node 24 + DSH 运行时到 .runtime/ ..."
  "$PY" "$ROOT/simulation/setup_dsh_runtime.py"
fi

echo "[4/4] 初始化数据库..."
"$PY" -m alembic -c "$ROOT/server/alembic.ini" upgrade head

echo ""
echo "SicFAN 安装完成。"
echo "  - 配置文件: $ROOT/.env（包含随机生成的密钥，请妥善保管）"
echo "  - 首次初始化令牌: 查看 .env 中的 HUB_BOOTSTRAP_TOKEN"
echo "  - 启动服务: cd \"$ROOT\" && ./start.sh"
echo "  - 控制台地址: http://127.0.0.1:8787/web/"
echo "  - 可选: 运行 ./install.sh --with-dsh 下载 Node 24 + DSH 运行时"
