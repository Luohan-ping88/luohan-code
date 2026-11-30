"""优化复检冒烟测试（不触碰主日循环，仅验证新接线运行时无异常）。"""

import sys
import time

sys.path.insert(0, ".")
sys.path.insert(0, "src")

ok = []

from src.app.auto_scheduler_v8 import AutoSchedulerV8  # noqa: E402

# ── 1) continuous_review.orchestrate 端到端（轻量，不加载模型）──
from src.research.continuous_review import ContinuousReviewEngine  # noqa: E402

t0 = time.time()
rep = ContinuousReviewEngine().orchestrate(cfg={}, run_logger=None)
dt = round(time.time() - t0, 1)
assert isinstance(rep, dict) and "steps" in rep
assert rep["steps"]["record"]["new_inferences"] >= 0
ok.append(
    ("continuous_review.orchestrate", "OK 用时%ss steps=%s" % (dt, list(rep["steps"].keys())))
)
print(
    "[1] continuous_review.orchestrate OK",
    rep["steps"]["kb"],
    "proposals=",
    rep["steps"]["propose"],
)

# ── 2) ResearchRecord 按 task_research_sweep 的真实 kwargs 构造（最高危静默失效点）──
# 2026-09-10 重命名：NO_EDGE → BELOW_GATE；旧值经 normalize_verdict 归一兼容。
from src.core.adaptive.signal_gate import (  # noqa: E402
    VERDICT_BELOW_GATE,
    normalize_verdict,
)
from src.research.experiment_runner import ResearchRecord  # noqa: E402

rec = ResearchRecord(
    hypothesis="复盘提案超参 {...} 是否显著优于 i.i.d.",
    logic="review_hyperparam:降学习率",
    feature_combo="review_proposal",
    k=8,
    oos_hit_rate={"wan": 0.79, "qian": 0.80, "bai": 0.78, "shi": 0.81, "ge": 0.79},
    pvals={"wan": 0.4, "qian": 0.5, "bai": 0.3, "shi": 0.2, "ge": 0.6},
    adj_pvals={"wan": 0.6, "qian": 0.7, "bai": 0.5, "shi": 0.4, "ge": 0.8},
    fdr_reject={"wan": False, "qian": False, "bai": False, "shi": False, "ge": False},
    n_obs={"wan": 30, "qian": 30, "bai": 30, "shi": 30, "ge": 30},
    p_perm=1.0,
    perm_passed=False,
    edge_detected=False,
    verdict=VERDICT_BELOW_GATE,
    notes="smoke",
    validated_hyperparams={},
)
d = rec.to_dict()
assert isinstance(d, dict) and normalize_verdict(d["verdict"]) == VERDICT_BELOW_GATE
ok.append(("ResearchRecord(validated_hyperparams=...)构造+to_dict", "OK"))
print("[2] ResearchRecord 构造 OK, keys=", sorted(d.keys())[:6], "...")


# ── 3) _select_strategy_cross_window 边界（含空矩阵 fallback / 单策略 / 噪声尖峰）──
def _mk(w, name, s):
    return {
        "window": w,
        "result": {
            "strategies": {
                name: {"success": True, "overall": {"top8_accuracy": s}},
                "other": {"success": True, "overall": {"top8_accuracy": 0.80}},
            }
        },
    }


# 3a 全窗口无效 → fallback
fb = AutoSchedulerV8._select_strategy_cross_window(
    None,
    [{"window": 15, "result": {"best_strategy": None, "strategies": {}}} for _ in range(5)],
    [15, 20, 25, 30, 35],
)
assert fb["selection_basis"] == "no_valid_eval_fallback"
ok.append(("_select fallback(全无效)", "OK best=%s" % fb["best_strategy_name"]))
print("[3a] fallback:", fb["best_strategy_name"])

# 3b 噪声尖峰（某策略仅 1 窗口 0.95）→ 应选一致胜出者
allr = [
    _mk(15, "spike", 0.95),
    _mk(20, "steady", 0.82),
    _mk(25, "steady", 0.82),
    _mk(30, "steady", 0.82),
    _mk(35, "steady", 0.82),
]
sel = AutoSchedulerV8._select_strategy_cross_window(None, allr, [15, 20, 25, 30, 35])
assert sel["best_strategy_name"] == "steady" and sel["robust"] is True, sel
ok.append(
    (
        "_select 噪声尖峰纠错",
        "OK 选%s wins=%s robust=%s" % (sel["best_strategy_name"], sel["wins"], sel["robust"]),
    )
)
print(
    "[3b] 噪声尖峰选:",
    sel["best_strategy_name"],
    "wins=",
    sel["wins"],
    "margin_robust=",
    sel["margin_robust"],
)

# 3c 单策略
allr2 = [
    _mk(15, "only", 0.81),
    _mk(20, "only", 0.81),
    _mk(25, "only", 0.81),
    _mk(30, "only", 0.81),
    _mk(35, "only", 0.81),
]
sel2 = AutoSchedulerV8._select_strategy_cross_window(None, allr2, [15, 20, 25, 30, 35])
assert sel2["best_strategy_name"] == "only"
ok.append(("_select 单策略", "OK %s wins=%s" % (sel2["best_strategy_name"], sel2["wins"])))
print("[3c] 单策略:", sel2["best_strategy_name"], "wins=", sel2["wins"])

# ── 4) 桥 + 总线 运行时 ──
from src.research.review_to_research_bridge import export_review_hypotheses  # noqa: E402

ex = export_review_hypotheses(run_logger=None)
ok.append(("review_to_research_bridge.export", "OK exported=%s" % ex["exported"]))
print("[4] export_review_hypotheses:", ex)

from src.research.research_to_training_bridge import (  # noqa: E402
    emit_training_manifests,
    load_research_lock,
)

em = emit_training_manifests(enabled=True, run_logger=None)
lk = load_research_lock(run_logger=None)
ok.append(
    ("research_to_training_bridge", "OK emit=%s lock_keys=%s" % (em["note"][:40], list(lk.keys())))
)
print("[5] emit_training_manifests:", em["note"])

print("\n=== ALL SMOKE CHECKS PASSED ===")
for n, r in ok:
    print("  OK", n, "->", r)
