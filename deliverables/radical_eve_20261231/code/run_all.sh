#!/usr/bin/env bash
# 2026-12-31 夜间轮：全量复现（约 25–35 分钟，单核为主）
# 用法：bash run_all.sh
set -u
PY=${PY:-/home/trae/venv-pl5-312/bin/python}
cd "$(dirname "$0")"
mkdir -p ../results

echo "== 1/6 结构审计 =="
$PY audit_structure.py | tail -3 | tee ../results/audit_tail.log

echo "== 2/6 方向 A：联合序判据（范式挑战） =="
$PY w1_joint_microstate.py 2>&1 | tee ../results/w1_run.log

echo "== 3/6 方向 B：E 判据功效曲线 =="
$PY w2_epower.py 2>&1 | tee ../results/w2_run.log

echo "== 4/6 方向 C：故障比例下界 =="
$PY w3_fault_bound.py 2>&1 | tee ../results/w3_run.log

echo "== 5/6 方向 D：确定性规则重构（高风险） =="
$PY w4_det_reconstruct.py 2>&1 | tee ../results/w4_run.log

echo "== 6/6 命题机检 =="
$PY verify_propositions.py 2>&1 | tee ../results/verify_run.log

echo "前向登记（需日循环产出的 prediction 文件）："
echo "  $PY w5_forward_registry.py --prediction <repo>/results/prediction_2026349.json --based-on 2026348"
