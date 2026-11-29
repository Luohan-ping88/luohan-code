"""跨窗口稳健选择功能验证：直接调用真实方法 _select_strategy_cross_window。

场景设计（暴露旧 cherry-pick-max 的缺陷）：
  A) 一致胜出：策略 S_consistent 在多数窗口稳健领先 → 应选它（robust=True）
  B) 噪声尖峰：策略 S_spike 仅 1 窗口异常高分(0.95)，其余窗口垫底；
     旧逻辑会选 S_spike，新逻辑应按「胜出次数优先」选真正一致者
  C) 全无效：所有窗口评估失败 → 退回首窗口 best_strategy（防御）
"""

import sys

sys.path.insert(0, ".")
from src.app.auto_scheduler_v8 import AutoSchedulerV8  # 真实类


def mk_window(window, scores):
    # scores: {name: top8}；success/overall 结构同 evaluate_all_strategies 返回
    strategies = {
        nm: {"success": True, "overall": {"top8_accuracy": s, "top3_accuracy": s}}
        for nm, s in scores.items()
    }
    return {"window": window, "result": {"strategies": strategies, "best_strategy": None}}


WIN = [15, 20, 25, 30, 35]


def run(name, all_results, expect_robust, expect_winner=None):
    sel = AutoSchedulerV8._select_strategy_cross_window(None, all_results, WIN)
    ok = sel["robust"] == expect_robust
    if expect_winner is not None:
        ok = ok and (sel["best_strategy_name"] == expect_winner)
    print(
        f"[{'PASS' if ok else 'FAIL'}] {name}: winner={sel['best_strategy_name']} "
        f"mean={sel['best_score']:.4f} wins={sel['wins']} robust={sel['robust']} "
        f"margin_robust={sel['margin_robust']} basis={sel['selection_basis']}"
    )
    return ok


# A) 一致胜出：S_consistent 在 4/5 窗口最高
A = [
    mk_window(15, {"S_consistent": 0.80, "S_other": 0.78}),
    mk_window(20, {"S_consistent": 0.81, "S_other": 0.77}),
    mk_window(25, {"S_consistent": 0.79, "S_other": 0.76}),
    mk_window(30, {"S_consistent": 0.82, "S_other": 0.75}),
    mk_window(35, {"S_consistent": 0.80, "S_other": 0.83}),  # S_other 仅此窗口赢
]
rA = run("A 一致胜出", A, expect_robust=True, expect_winner="S_consistent")

# B) 噪声尖峰：S_spike 仅窗口15 异常 0.95，其余垫底
B = [
    mk_window(15, {"S_spike": 0.95, "S_steady": 0.80}),  # 仅此窗口 S_spike 赢
    mk_window(20, {"S_spike": 0.70, "S_steady": 0.81}),
    mk_window(25, {"S_spike": 0.69, "S_steady": 0.80}),
    mk_window(30, {"S_spike": 0.71, "S_steady": 0.82}),
    mk_window(35, {"S_spike": 0.72, "S_steady": 0.79}),
]
rB = run("B 噪声尖峰(旧逻辑会错选S_spike)", B, expect_robust=True, expect_winner="S_steady")

# C) 全无效：strategies 全空
C = [
    {
        "window": w,
        "result": {"strategies": {}, "best_strategy": {"name": "S_fallback", "score": 0.5}},
    }
    for w in WIN
]
rC = run("C 全无效防御", C, expect_robust=False, expect_winner="S_fallback")

print("ALL_PASS" if (rA and rB and rC) else "SOME_FAIL")
