#!/usr/bin/env bash
# 激进探索轮（2026-12-25）一键复现。只读仓库数据，固定种子，不启动日循环。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../../.." && pwd)"
PY="${PL5_PYTHON:-/home/trae/venv-pl5/bin/python}"

if [ ! -x "$PY" ]; then
  PY="$(command -v python3)"
fi

echo "[radical-20261225] repo=$REPO python=$PY"
cd "$REPO"

for w in w2_microstate w3_coverage_design w1_compressibility w4_online_training; do
  echo "=== $w ==="
  "$PY" "deliverables/radical_20261225/code/$w.py"
done

echo "[radical-20261225] 完成，结果在 deliverables/radical_20261225/results/"
