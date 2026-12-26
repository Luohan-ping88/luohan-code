#!/usr/bin/env bash
# 一键复现本轮五个工作流（只读本交付目录数据；不写 data/、models/；不启动日循环）。
# 耗时：W1≈124s、W2≈77s、W3≈1s、W4≈31s、W5≈1s（单核，本环境实测）。
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
PY="${PY:-/home/trae/venv-pl5/bin/python}"
"$PY" prep_data.py
"$PY" w1_lz_bm_full.py
"$PY" w2_higher_order_evalue.py
"$PY" w3_padic_carry.py
"$PY" w4_expert_aggregation.py
"$PY" w5_coverage_cvar.py
echo "done: results/ 下 5 个 JSON"
