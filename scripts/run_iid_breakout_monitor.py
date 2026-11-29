#!/usr/bin/env python3
"""
run_iid_breakout_monitor.py — 运行对抗式 i.i.d. 零假设监测器,
把结果落到 results/iid_breakout_monitor_<date>.json 并生成简短 md 摘要。

用法:
    venv/Scripts/python.exe scripts/run_iid_breakout_monitor.py
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.core.analysis.iid_breakout_monitor import run_monitor


def main() -> int:
    date_str = datetime.now().strftime("%Y%m%d")
    out = run_monitor()
    if not out.get("ok"):
        print("监测失败:", out.get("error", "未知错误"))
        return 1

    results_dir = Path("results")
    results_dir.mkdir(exist_ok=True)
    json_path = results_dir / f"iid_breakout_monitor_{date_str}.json"
    json_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    # md 摘要
    lines = []
    lines.append(f"# i.i.d. 零假设对抗监测 — {date_str}\n")
    lines.append(f"- 样本量: {out['n_samples']}")
    lines.append(f"- 随机基线 Top-8: {out['random_baseline_top8']}")
    lines.append(f"- **i.i.d. 假设仍成立**: {out['iid_assumption_holds']}")
    lines.append(f"- **突破告警 (breakout_alert)**: {out['breakout_alert']}")
    lines.append(f"- 检验总数: {out['n_tests_total']} | FDR 显著: {out['n_significant_fdr']}")
    lines.append(f"- 决定性 OOS 边缘: {out['oos_breakout']}")
    if out["independent_departure_lenses"]:
        lines.append(f"- 偏离透镜: {', '.join(out['independent_departure_lenses'])}")
    lines.append(f"\n## 结论\n{out['recommendation']}\n")
    if out["significant_tests"]:
        lines.append("\n## 显著检验 (FDR 校正后)\n")
        for s in out["significant_tests"][:20]:
            lines.append(f"- {s['lens']}/{s['tag']}: p={s['p_value']:.2e} adj_p={s['adj_p']:.2e}")
    md_path = results_dir / f"iid_breakout_monitor_{date_str}.md"
    md_path.write_text("\n".join(lines), encoding="utf-8")

    print(f"\n✓ JSON: {json_path}")
    print(f"✓ MD  : {md_path}")
    print("\n=== 摘要 ===\n" + "\n".join(lines[:8]))
    print(f"\n推荐: {out['recommendation']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
