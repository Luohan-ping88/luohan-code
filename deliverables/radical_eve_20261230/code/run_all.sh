#!/usr/bin/env bash
# 2026-12-30 夜间轮 · 全量复现（串行；总耗时约 26 分钟，5 vCPU）
# 用法：cd deliverables/radical_eve_20261230/code && bash run_all.sh
# 解释器：/home/trae/pl5-venv/bin/python（numpy 2.3.3 / scipy 1.16.2）
set -u
PY=${PY:-/home/trae/pl5-venv/bin/python}
cd "$(dirname "$0")" || exit 1
mkdir -p ../results

echo "[1/6] 命题机检（1 s）"
$PY -u verify_propositions.py | tee ../results/verify_run.log

echo "[2/6] 结构审计（3 s）"
$PY -u audit_structure.py | tee ../results/audit_run.log

echo "[3/6] D 因果态判据（20 s）"
$PY -u w4_causal_states.py | tee ../results/w4_run.log

echo "[4/6] E 前向闭环（1 s）"
$PY -u w5_forward_test.py | tee ../results/w5_run.log

echo "[5/6] C 对抗验证（131 s）"
$PY -u w3_adversarial.py | tee ../results/w3_run.log

echo "[6/6] A M 支序判据（547 s）· B ge 分段复现（860 s）"
$PY -u w2_multibranch.py | tee ../results/w2_run.log
$PY -u w1_ge_segment.py | tee ../results/w1_run.log

echo "全部完成：results/*.json"
