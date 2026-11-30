"""滚动窗口监测功能验证（不触碰主日循环）。"""

import json
import sys

sys.path.insert(0, ".")

import numpy as np

from src.research.rolling_window_monitor import (
    RollingWindowMonitor,
    WindowConfig,
    analyze_window,
)

print("=== 1) 默认窗口(10期) 独立运行 ===")
cfg = WindowConfig.from_dict({"enabled": True})
mon = RollingWindowMonitor(cfg=cfg)
rep = mon.run()
assert rep.get("ok"), "default run failed"
lw = rep["latest_window"]
print(
    "  end_period:",
    lw["end_period"],
    " window_len:",
    lw["n"],
    " total_warnings:",
    lw["total_warnings"],
)
print("  composite_alert:", lw["composite_alert"], " signals:", lw["signals"])
print("  wan:", json.dumps(lw["positions"]["wan"], ensure_ascii=False))
print(
    "  history windows:",
    rep["summary"]["total_windows"],
    " alert_windows:",
    rep["summary"]["alert_windows"],
)
assert lw["n"] == 10, "default window_len must be 10"

print("=== 2) 可配置窗口长度(20期) ===")
cfg20 = WindowConfig.from_dict({"window_len": 20})
rep20 = RollingWindowMonitor(cfg=cfg20).run()
assert rep20["latest_window"]["n"] == 20, "window_len not configurable"
print("  window_len ok =", rep20["latest_window"]["n"])

print("=== 3) 边界：窗口长度 > 数据期数时优雅降级 ===")
rep_bad = RollingWindowMonitor(cfg=WindowConfig.from_dict({"window_len": 999999})).run()
print("  ok=", rep_bad.get("ok"), " reason=", rep_bad.get("reason"))
assert rep_bad.get("ok") is False  # 不应崩溃

print("=== 4) analyze_window 单位置指标完整性 ===")
vals = np.array([1, 5, 9, 2, 8, 0, 4, 6, 3, 7])
r = analyze_window(vals, cfg)
for k in (
    "mean",
    "std",
    "mean_z",
    "trend_slope",
    "chi2",
    "chi2_p",
    "max_digit",
    "max_count",
    "max_digit_p",
    "warnings",
):
    assert k in r, f"missing {k}"
print("  sample:", json.dumps(r, ensure_ascii=False))

print("=== 5) 集成：continuous_review.run_once() 含 rolling_window 步骤 ===")
from src.research.continuous_review import run_once  # noqa: E402

cr = run_once({"rolling_window": {"enabled": True, "window_len": 10}})
rw = cr["steps"].get("rolling_window")
assert rw is not None, "rolling_window step missing in orchestrate"
print("  rolling_window step:", json.dumps(rw, ensure_ascii=False)[:300])
assert rw.get("ok") is True

print("ALL_TESTS_PASS")
