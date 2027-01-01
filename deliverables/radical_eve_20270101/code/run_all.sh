#!/usr/bin/env bash
# 2027-01-01 夜间轮：全量复现（单核约 8 分钟）
# 用法：bash run_all.sh
set -u
PY=${PY:-/home/trae/venv-pl5-312/bin/python}
cd "$(dirname "$0")"
mkdir -p ../results

echo "== 1/7 结构审计：继承实现缺陷（tent 轨道塌陷）+ 数据留痕 =="
$PY - <<'PYEOF' | tee ../results/audit_tail.log
import numpy as np, eve_common as C
print("n_periods", len(C.load_draws()), "sha", C.data_sha256()[:12])
print("legacy_tent_distinct", len(np.unique(np.round(C.tent_orbit_legacy(4000, 1.999, 0.3141), 12))))
print("fixed_tent_distinct", len(np.unique(np.round(C.tent_orbit(4000, 0.3141), 12))))
PYEOF

echo "== 2/7 B33：位置序全搜索（120 序） =="
$PY w1_order_search.py 2>&1 | tee ../results/w1_run.log

echo "== 3/7 B34：可比对下限 + 选择-验证分离 =="
$PY w2_comparable_floor.py 2>&1 | tee ../results/w2_run.log

echo "== 4/7 B35：e 过程多重性校正 =="
$PY w3_eproc_multiplicity.py 2>&1 | tee ../results/w3_run.log

echo "== 5/7 B37：不可压缩性判据 =="
$PY w4_incompressibility.py 2>&1 | tee ../results/w4_run.log

echo "== 6/7 B38：代数精确否证 =="
$PY w5_algebraic_refutation.py 2>&1 | tee ../results/w5_run.log

echo "== 7/7 B36：前向登记 + 命题机检 =="
$PY w6_forward_registry.py 2>&1 | tee ../results/w6_run.log
$PY verify_propositions.py 2>&1 | tee ../results/verify_run.log
