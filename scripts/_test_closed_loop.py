"""闭环功能验证（不触碰主日循环，仅验证新接线）。"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # F:/PL5


import src.research.continuous_review as cr
import src.research.hyperparam_validator as hv
import src.research.research_to_training_bridge as rt
from src.platforms import artifact_bus as bus

print("=== 1) 复盘 orchestrate（关策略挖掘以加速，仍跑 超参提案+导出+KG消费）===")
rep = cr.ContinuousReviewEngine().orchestrate({"strategy_mining": {"enabled": False}})
print("  propose:", rep["steps"].get("propose"))
print("  kg_feedback:", rep["steps"].get("kg_feedback"))
print("  review_to_research:", rep["steps"].get("review_to_research"))

print("\n=== 2) review_hypotheses.json 三类产物 ===")
rh = bus.consume("review_hypotheses", default={})
print("  categories:", rh.get("categories"))
print("  total:", rh.get("count"))

print("\n=== 3) 科研四重门复核复盘超参提案（max_folds=8 加速）===")
prop_file = Path(bus.PLATFORM_ARTIFACTS["review_hyperparam_proposals"]["path"])
props = json.loads(prop_file.read_text(encoding="utf-8"))
all_items = props.get("proposals", []) + (
    [props["baseline_anchor"]] if props.get("baseline_anchor") else []
)
for item in all_items:
    if item.get("lockable"):
        res = hv.validate_hyperparam_proposal(item, max_folds=8)
        print(f"  提案 lockable={item.get('lockable')} reason={item.get('reason')[:30]!r}")
        print(
            f"    -> edge_detected={res['edge_detected']} verdict={res['verdict']} "
            f"p_perm={res.get('p_perm'):.3f} validated={res.get('validated_hyperparams')}"
        )
    else:
        print(f"  baseline_anchor lockable={item.get('lockable')} (仅锚点, 不锁)")

print("\n=== 4) 科研→训练 晋升（enabled=True）===")
emit = rt.emit_training_manifests(enabled=True)
print("  ", emit)

print("\n=== 5) 总线健康 ===")
for r in bus.health_check():
    print(f"  {r['artifact']:28s} status={r['status']:5s} exists={r['exists']} -> {r['consumer']}")
print("\nALL_OK")
