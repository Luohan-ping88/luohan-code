"""
端到端冒烟验证：V11.0 自适应学习与持续进化子系统

用合成数据训练一个真实的(小型) EnhancedPL5Predictor，
然后运行 SelfEvolutionEngine 全流程（漂移/学习率闭环/策略自适应/解释器），
并渲染 HTML 解释报告。用于证明升级在生产数据结构下真正可用、且不阻断既有流程。
"""

import sys
import time
import traceback
from pathlib import Path

import numpy as np
import pandas as pd

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"


def build_synthetic(n: int = 500, n_feat: int = 30, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    cols = [f"f{i}" for i in range(n_feat)]
    data = rng.random((n, n_feat))
    # 注入一点与标签相关的结构，便于解释器有内容可解释
    df = pd.DataFrame(data, columns=cols)
    for pos in ["wan", "qian", "bai", "shi", "ge"]:
        df[pos] = rng.integers(0, 10, n)
    # 让 ge 与 f0..f2 弱相关
    df["ge"] = (df["f0"] * 3 + df["f1"] * 3 + df["f2"] * 4).round().astype(int) % 10
    df["period"] = range(2000, 2000 + n)
    return df


def main():
    t0 = time.time()
    print("=" * 70)
    print("V11.0 自进化子系统 端到端冒烟验证")
    print("=" * 70)

    from src.core.adaptive import SelfEvolutionEngine
    from src.core.config import get_model_config
    from src.core.models.enhanced_predictor import EnhancedPL5Predictor

    mc = get_model_config()
    # 内存安全：单线程
    import os

    for v in (
        "LOKY_MAX_CPU_COUNT",
        "OMP_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
    ):
        os.environ[v] = "1"

    df = build_synthetic()
    feature_cols = [c for c in df.columns if c not in ("wan", "qian", "bai", "shi", "ge", "period")]
    print(f"[data] rows={len(df)} features={len(feature_cols)}")

    print("[train] 训练小型 EnhancedPL5Predictor (parallel=False) ...")
    pred = EnhancedPL5Predictor(model_config=mc)
    pred.fit(df, feature_cols, parallel=False, incremental=False)
    print(
        f"[train] is_trained={pred.is_trained} "
        f"meta_scores={ {k: round(v,4) for k,v in pred.stacking['ge'].meta_scores.items()} if 'ge' in pred.stacking else {} }"
    )

    print("[engine] 运行 SelfEvolutionEngine 全流程 ...")
    engine = SelfEvolutionEngine(enable_interpreter=True)
    html_path = RESULTS / "smoke_self_interpret.html"
    report = engine.run(pred, df, feature_cols, cycle="smoke", html_path=html_path)

    print(f"[engine] status={report['status']}")
    print(
        f"[engine] drift_level={report['drift']['level']} drift_score={report['drift'].get('drift_score')}"
    )
    print(f"[engine] learning_mode={report['learning_mode']['mode']}")
    print(
        f"[engine] strategy={report['strategy']['strategy']} weights={report['strategy']['weights']}"
    )
    print(f"[engine] lr_recommendation={report['adaptive_lr']['recommendation']}")
    print(f"[engine] module_status={report['modules']}")

    # 断言解释器产出
    ge = report["positions"].get("ge", {})
    assert ge.get("available"), "解释器未产出 ge 位置结果"
    assert (
        "decision_path" in ge and ge["decision_path"].get("top_class") is not None
    ), "决策路径缺失"
    assert ge["decision_path"].get("narrative"), "决策路径叙事缺失"
    print(f"[interpreter] ge 决策路径: {ge['decision_path']['narrative'][:120]}...")
    print(f"[interpreter] ge top_features: {ge.get('top_features', [])[:3]}")
    print(f"[interpreter] ge group_importance: {ge.get('group_importance', {})}")
    assert html_path.exists(), "HTML 报告未生成"

    # 持久化检查
    for f in (
        "adaptive_lr_state.json",
        "drift_baseline.json",
        "drift_history.json",
        "strategy_adaptor_state.json",
        "strategy_combo_weights.json",
        "self_evolution_log.json",
    ):
        p = ROOT / "models" / f
        print(f"[persist] {f}: {'OK' if p.exists() else 'MISSING'}")

    dt = time.time() - t0
    print("=" * 70)
    print(f"冒烟验证通过 ✅ 总耗时 {dt:.1f}s ; HTML报告: {html_path}")
    print("=" * 70)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
