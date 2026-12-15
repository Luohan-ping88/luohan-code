#!/usr/bin/env bash
# 方案 A：云主机一次性初始化（Ubuntu 22.04/24.04、Debian 12）。
#
# 做什么：装系统依赖 -> 建独立 venv -> 装锁定依赖 -> 建运行目录 -> 自检。
# 不做什么：不改仓库代码、不动 systemd（那一步在 install.sh）。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"

echo "[bootstrap] repo=$ROOT"

if command -v apt-get >/dev/null 2>&1; then
  SUDO=""
  if [ "$(id -u)" -ne 0 ]; then SUDO="sudo"; fi
  $SUDO apt-get update -y
  $SUDO apt-get install -y python3 python3-venv python3-pip git curl
else
  echo "[bootstrap] 未检测到 apt-get，请手动确保 python3(>=3.10)、venv、git 可用"
fi

if [ ! -x "$ROOT/.venv-cloud/bin/python" ]; then
  python3 -m venv "$ROOT/.venv-cloud"
fi

"$ROOT/.venv-cloud/bin/pip" install --upgrade pip
if [ -f "$ROOT/requirements-lock.txt" ]; then
  "$ROOT/.venv-cloud/bin/pip" install -r "$ROOT/requirements-lock.txt"
else
  "$ROOT/.venv-cloud/bin/pip" install -r "$ROOT/requirements.txt"
fi

mkdir -p "$ROOT/logs" "$ROOT/data" "$ROOT/models"

"$ROOT/.venv-cloud/bin/python" - <<'PY'
import pandas  # noqa: F401
import numpy  # noqa: F401

print("[bootstrap] 依赖自检通过: pandas/numpy 可导入")
PY

echo "[bootstrap] 完成。下一步：bash scripts/deploy/cloud/install.sh"
