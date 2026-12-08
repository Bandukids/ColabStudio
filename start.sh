#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if command -v uv >/dev/null 2>&1; then
  echo "[ColabStudio] 使用 uv 同步 Python 依赖..."
  uv sync
elif [ ! -x "$ROOT/.venv/bin/python" ]; then
  echo "[ColabStudio] 创建 Python 虚拟环境..."
  python3 -m venv "$ROOT/.venv"
  "$ROOT/.venv/bin/pip" install -r "$ROOT/backend/requirements.txt"
fi

if [ ! -f "$ROOT/frontend/dist/index.html" ]; then
  echo "[ColabStudio] 构建前端静态资源..."
  pushd "$ROOT/frontend" > /dev/null
  [ -d node_modules ] || npm install
  npm run build
  popd > /dev/null
fi

echo "[ColabStudio] 启动工作台: http://127.0.0.1:8765"
export PYTHONPATH="$ROOT:$ROOT/backend"
exec "$ROOT/.venv/bin/python" -m uvicorn app.main:app --host 127.0.0.1 --port 8765
