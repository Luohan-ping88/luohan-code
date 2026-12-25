#!/usr/bin/env bash
# 一键复现：只读仓库 → 应用补丁 → 跑测试 → 跑校准 → 生成图表。
# 不推送远端、不启动日循环、不写 data/ models/。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
SRC_REPO="${SRC_REPO:-/workspace/luohan-code-ifum8dli}"
WORK="${PL5_REPO:-/tmp/pl5-gate-redesign-verify}"
PY="${PY:-/home/trae/venv-pl5/bin/python}"

echo "== 1/5 建立只读副本 $WORK =="
rm -rf "$WORK" && mkdir -p "$WORK"
( cd "$SRC_REPO" && tar --exclude=.git --exclude=__pycache__ -cf - . ) | ( cd "$WORK" && tar xf - )

echo "== 2/5 应用补丁 =="
( cd "$WORK" && git init -q . && git apply -p1 "$ROOT/patches/0001-feat-gate-v2-tiered-acceptance.patch" )

echo "== 3/5 跑 gate_v2 测试 =="
( cd "$WORK" && "$PY" -m pytest tests/unit/test_gate_v2_*.py -q -p no:cacheprovider )

echo "== 4/5 跑既有门控测试（回归） =="
( cd "$WORK" && "$PY" -m pytest tests/unit/test_proper_scoring_gate.py \
    tests/unit/test_strategy_evaluator.py tests/unit/test_optimization_gate.py \
    tests/unit/test_skill_identifiability.py tests/unit/test_draw_process_monitor.py \
    tests/unit/test_coverage_guard.py -q -p no:cacheprovider )

echo "== 5/5 跑校准 =="
cd "$HERE/scripts"
PL5_REPO="$WORK" "$PY" 01_audit_incumbent.py
PL5_REPO="$WORK" "$PY" 02_synthetic_power.py
PL5_REPO="$WORK" "$PY" 03_replay_candidates.py
"$PY" 04_assets.py
"$PY" make_patch.py

echo "完成：结果在 $ROOT/results，图表在 $ROOT/figures，表格在 $ROOT/tables"
