#!/usr/bin/env bash
# 一键复现（固定 seed=20261229）。运行环境：/home/trae/pl5-venv/bin/python
# 用法：bash run_all.sh            （全跑，约 6 分钟）
#      bash run_all.sh verify     （只跑命题核对）
set -euo pipefail
PY="${PY:-/home/trae/pl5-venv/bin/python}"
cd "$(dirname "$0")"

echo "== env =="
"$PY" -c "import numpy, pandas, sys; print(sys.version.split()[0], numpy.__version__, pandas.__version__)"

if [ "${1:-all}" = "verify" ]; then
  "$PY" verify_propositions.py
  exit 0
fi

echo "== W1 方向1：kneading 序 + 确定性系数（约 30 s） =="
"$PY" w1_kneading.py > /dev/null && echo "  results/w1_kneading.json"

echo "== W3 方向3：Z_10 可识别性（约 5 s） =="
"$PY" w3_identifiability.py > /dev/null && echo "  results/w3_identifiability.json"

echo "== W2 方向2：上下文混合压缩前沿（约 3 min） =="
"$PY" w2_context_mixing.py > /dev/null && echo "  results/w2_context_mixing.json"

echo "== W2 补测：登记口径 200 次置换（约 6 min） =="
"$PY" w2_permutation_deep.py > /dev/null && echo "  results/w2_permutation_deep.json"

echo "== 命题核对（约 1 min） =="
"$PY" verify_propositions.py > /dev/null && echo "  results/theory_checks_eve.json"

echo "== 汇总 =="
"$PY" - <<'PYEOF'
import json, pathlib
for p in sorted(pathlib.Path("results").glob("*.json")):
    d = json.loads(p.read_text())
    print(f"{p.name:28s} keys={len(d)}  verdicts={list(d.get('verdicts', {}).items())[:4]}")
PYEOF
