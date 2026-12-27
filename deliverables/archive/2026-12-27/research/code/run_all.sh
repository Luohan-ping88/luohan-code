#!/usr/bin/env bash
# 一键复现 2026-12-27 五个探索工作流（只读本交付目录数据；不写 data/、models/）。
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
PY="${PY:-/home/trae/venv-pl5/bin/python}"
"$PY" prep_data.py
"$PY" w1_ctw.py
"$PY" w2_padic_hensel.py
"$PY" w3_weak_signal.py
"$PY" w4_mdl_adversarial.py
"$PY" w5_coverage_oos.py
"$PY" verify_propositions.py
echo "done: results/ 下 6 个 JSON"
