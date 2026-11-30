#!/usr/bin/env python
"""自学习模块审查结论修复 · 端到端验证脚本 (2026-08-30)。

覆盖审查结论中的确定性修复：
  F1 feedback_learning 报告目标值 0.50/0.70/0.95 -> 0.30/0.50/0.80
  F2 _generate_data_and_model_suggestions 旧口径阈值 0.10/0.18/0.35 -> Top-8 口径
  F3 _estimate_optimization_effect 同上 scale
  F4 compute_comprehensive_score 旧 *2.0 饱和 -> 归一化(已先于本轮落地 S3)
  F5 config.py 自学习默认阈值 -> 0.77/0.74
  F6 SuperLearningCoordinator 调用点传空 dict 上下文 + 训练覆盖受 auto_apply_allowed 闸门

⚠️ 运行前请确保有足够内存(>2GB 空闲)。本脚本会 import 项目栈(pandas/sklearn)。
   在日循环占用内存较高(>85%)时请勿运行，避免影响生产周期。建议 22:00 新周期加载后运行。

用法:
  F:/PL5/venv/Scripts/python.exe scripts/validate_self_learning_fixes.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

RESULTS = []


def check(name: str, ok: bool, detail: str = ""):
    RESULTS.append((name, ok, detail))
    tag = "PASS" if ok else "FAIL"
    print(f"[{tag}] {name}" + (f" -- {detail}" if detail else ""))


def make_history(n: int, base: float, noise: float = 0.02, seed: int = 7):
    rng = np.random.default_rng(seed)
    accs = np.clip(rng.normal(base, noise, n), 0.4, 0.99)
    return [
        {
            "timestamp": f"2026-08-{i:02d}T00:00:00",
            "accuracy": float(a),
            "top8_accuracy": float(a),
        }
        for i, a in enumerate(accs)
    ]


def main():
    from src.core.self_learning import SelfLearningSystem

    # ---- F4/F2: 稳态(acc≈0.80) 综合分不应饱和, 且不产生"微调高性能"噪声建议 ----
    sl = SelfLearningSystem()
    sl.learning_history = make_history(40, 0.80, 0.02)
    comp = sl.compute_comprehensive_score()["comprehensive_score"]
    check(
        "F4 稳态综合分未饱和(0.55~0.85)",
        0.55 <= comp <= 0.85,
        f"comprehensive_score={comp}",
    )
    sugs = sl.generate_structured_suggestions()
    cats = [s.category for s in sugs]
    check(
        "F2 稳态不产生 performance_fine_tuning 噪声建议",
        "performance_fine_tuning" not in cats,
        f"categories={sorted(set(cats))}",
    )

    # ---- F2: 退化(acc≈0.70 < urgent 0.74) 应触发诊断/特征增强(可能带 exploratory_ 前缀),
    #          且不矛盾地"微调高性能" ----
    sl2 = SelfLearningSystem()
    sl2.learning_history = make_history(40, 0.70, 0.02, seed=11)
    sugs2 = sl2.generate_structured_suggestions()
    cats2 = [s.category for s in sugs2]
    plain_cats2 = set(c.replace("exploratory_", "", 1) for c in cats2)
    check(
        "F2 退化时触发 model_diagnosis/feature_enhancement",
        ("model_diagnosis" in cats2 or "model_diagnosis" in plain_cats2)
        or ("feature_enhancement" in cats2 or "feature_enhancement" in plain_cats2),
        f"categories={sorted(set(cats2))}",
    )
    check(
        "F2 退化时不产生矛盾 performance_fine_tuning",
        "performance_fine_tuning" not in cats2 and "performance_fine_tuning" not in plain_cats2,
        f"categories={sorted(set(cats2))}",
    )

    # ---- F3: _estimate_optimization_effect scale 方向正确(越低 acc -> 越大预期增益) ----
    eff_low = sl2._estimate_optimization_effect("ensemble_expansion", 0.60)
    eff_high = sl2._estimate_optimization_effect("ensemble_expansion", 0.85)
    check(
        "F3 scale 方向正确(低acc预期增益>高acc)",
        eff_low[1] > eff_high[1],
        f"mid(acc=0.60)={eff_low[1]} > mid(acc=0.85)={eff_high[1]}",
    )

    # ---- F1: feedback_learning 报告目标值 ----
    fbl_path = ROOT / "src" / "core" / "feedback_learning.py"
    src = fbl_path.read_text(encoding="utf-8")
    has_new = all(t in src for t in ["(目标: 0.30)", "(目标: 0.50)", "(目标: 0.80)"])
    all(t not in src for t in ['(目标: 0.95)', '(目标: 0.70)', '(目标: 0.50)'])
    # 注意: 0.50 既是新 Top-5 目标也是旧残留, 需确认 0.50 仅作为 Top-5(非 Top-3)出现
    check("F1 报告目标值已改为 0.30/0.50/0.80", has_new, "")
    check(
        "F1 旧目标值 0.95/0.70 已清除",
        "(目标: 0.95)" not in src and "(目标: 0.70)" not in src,
        "",
    )

    # ---- F5: config.py 默认阈值 ----
    cfg_path = ROOT / "src" / "core" / "config.py"
    cfg_src = cfg_path.read_text(encoding="utf-8")
    check(
        "F5 config.py 自学习默认阈值=0.77/0.74",
        '"warning_accuracy": 0.77' in cfg_src and '"urgent_accuracy": 0.74' in cfg_src,
        "",
    )

    # ---- F6: auto_scheduler 调用点传真实上下文（而非空 dict）且覆盖受闸门 ----
    sched_path = ROOT / "src" / "app" / "auto_scheduler_v8.py"
    sched_src = sched_path.read_text(encoding="utf-8")
    check(
        "F6 调用点传递真实 drift_report/strategy_report/lr_recommendation",
        "drift_report=_drift" in sched_src
        and "strategy_report=_strategy" in sched_src
        and "lr_recommendation=_lr" in sched_src,
        "调用点应从落盘信号构建上下文，而非空 dict（空 dict 使 context 门恒 False）",
    )
    check(
        "F6 训练覆盖受 auto_apply_allowed 闸门",
        "coordinated_action in" in sched_src
        and 'super_learning.get(\n                "auto_apply_allowed", False\n            )' in sched_src,
        "",
    )

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    total = len(RESULTS)
    print(f"\n=== 结果: {passed}/{total} 通过 ===")
    if passed != total:
        sys.exit(1)
    print("ALL SELF-LEARNING FIXES VALIDATED")


if __name__ == "__main__":
    main()
