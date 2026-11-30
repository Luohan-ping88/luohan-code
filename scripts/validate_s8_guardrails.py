#!/usr/bin/env python
"""S8 优化 · 全局配置直写护栏 验证脚本 (2026-08-30)。

验证 self_learning.SelfLearningSystem._param_guard 的三道护栏：
  1) 绝对边界 _PARAM_BOUNDS
  2) 单步限幅 _MAX_STEP_CHANGE_RATIO
  3) 累计漂移熔断 _MAX_CUM_DRIFT_RATIO
并校验只增审计台账确实落盘。

安全性：把 _PARAM_BASELINE_PATH / _PARAM_CHANGE_LOG_PATH 重定向到系统临时目录，
        绝不污染生产 models/self_learning_param_baseline.json 与
        logs/self_learning_param_changes.jsonl。

⚠️ 需 import 项目栈，内存紧张(>85%)时勿运行，建议 22:00 新周期加载后执行。

用法:
  F:/PL5/venv/Scripts/python.exe scripts/validate_s8_guardrails.py
"""
from __future__ import annotations

import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.core import self_learning as sl_mod  # noqa: E402
from src.core.self_learning import SelfLearningSystem  # noqa: E402

# 重定向，保护生产文件
_TMP = pathlib.Path(tempfile.gettempdir()) / "s8_guard_test"
_TMP.mkdir(parents=True, exist_ok=True)
sl_mod._PARAM_BASELINE_PATH = _TMP / "param_baseline.json"
sl_mod._PARAM_CHANGE_LOG_PATH = _TMP / "param_changes.jsonl"
for p in (sl_mod._PARAM_BASELINE_PATH, sl_mod._PARAM_CHANGE_LOG_PATH):
    if p.exists():
        p.unlink()

RESULTS = []


def check(name: str, ok: bool, detail: str = ""):
    RESULTS.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))


def main():
    sls = SelfLearningSystem()
    LR = "stacking.base_config.learning_rate"
    MD = "stacking.base_config.max_depth"

    # 1) 正常小幅建议应原样放行（不干扰正常调参）
    ok, val, why = sls._param_guard(LR, 0.1, 0.11)
    check("正常小幅建议原样放行", ok and abs(val - 0.11) < 1e-9, f"final={val} why={why}")

    # 2) 越界应夹回安全域
    ok, val, why = sls._param_guard(MD, 4, 999)
    check("越界值夹回安全域(<=16)", ok and val <= 16.0, f"final={val}")

    # 3) 单步限幅：0.1 -> 0.5 应被限到 0.12 (+20%)
    ok, val, why = sls._param_guard(LR, 0.1, 0.5)
    check("单步限幅 0.1->0.5 限到 0.12", ok and abs(val - 0.12) < 1e-9, f"final={val}")

    # 4) 累计漂移熔断：相对基线漂移 >60% 必须拦截
    sls._save_param_baseline(
        {LR: {"value": 0.1, "captured_at": "2026-08-30T00:00:00", "source": "test"}}
    )
    blocked = False
    cur = 0.1
    for _ in range(6):
        ok, val, why = sls._param_guard(LR, cur, 0.6)
        if not ok:
            blocked = True
            break
        cur = val
    check("累计漂移超限熔断拦截", blocked, f"why={why}")

    # 5) 审计台账落盘
    sls._append_param_change_log({"action": "test", "param_key": LR})
    log_lines = (
        len([ln for ln in sl_mod._PARAM_CHANGE_LOG_PATH.open(encoding="utf-8") if ln.strip()])
        if sl_mod._PARAM_CHANGE_LOG_PATH.exists()
        else 0
    )
    check("只增审计台账落盘", log_lines >= 1, f"lines={log_lines}")

    # 6) 基线快照文件已生成（首次自动调参捕获）
    check(
        "基线快照文件落盘",
        sl_mod._PARAM_BASELINE_PATH.exists(),
        f"path={sl_mod._PARAM_BASELINE_PATH.name}",
    )

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    total = len(RESULTS)
    print(f"\n=== 结果: {passed}/{total} 通过 ===")
    if passed != total:
        sys.exit(1)
    print("ALL S8 GUARDRAILS VALIDATED")


if __name__ == "__main__":
    main()
