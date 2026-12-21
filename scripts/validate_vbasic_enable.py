"""V-basic(pl5_basic_patterns) 直启用 + 自学习可观测性 验证脚本。

覆盖:
  V1 配置确为启用（实际加载的 src/models/feature_config_v9.json）
  V2 特征生成：137 列、最后一行【有真实值】(修复前全 NaN)
  V3 因果性：截断数据末行 == 全量对应行（证明无前视泄漏）
  V4 训练侧对齐未被破坏：build_basic_feature_frame 仍返回 n-1 行 X/Y
  V5 自学习可观测：启用特征组标签能进入 merit_ledger 的 by_feature_group
      （用临时回放库模拟 record_prediction + record_outcome 的 JOIN 闭环）
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(f"{name} {detail}")
    print(f"  [{'PASS' if cond else 'FAIL'}] {name} {detail}")


import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

CFG = ROOT / "src" / "models" / "feature_config_v9.json"

print("== V1 配置启用状态 ==")
cfg = json.loads(CFG.read_text(encoding="utf-8"))
check("pl5_basic_patterns 存在", "pl5_basic_patterns" in cfg)
check("pl5_basic_patterns.enabled", bool(cfg.get("pl5_basic_patterns", {}).get("enabled")))
check("配置组数=22", len(cfg) == 22, f"实际 {len(cfg)}")
# 仅允许 pl5_morphology（候选组，须过三门）保持关闭；其余组必须启用。
check("无禁用组(除 pl5_morphology)",
      not [k for k, v in cfg.items()
           if isinstance(v, dict) and not v.get("enabled", True) and k != "pl5_morphology"])

print("== V2 特征生成（全量历史）==")
from src.core.adaptive.pl5_basic_features import add_pl5_basic_pattern_features  # noqa: E402

df = pd.read_csv(ROOT / "data" / "processed" / "pl5_processed.csv")
out = add_pl5_basic_pattern_features(df)
new = [c for c in out.columns if c not in df.columns]
check("新增列数 137", len(new) == 137, f"实际 {len(new)}")
last_nan = int(out[new].tail(1).isna().sum().sum())
check("最后一行无 NaN（预测唯一使用的行）", last_nan == 0, f"NaN={last_nan}（修复前=137）")
check("尾部100行无 NaN", int(out[new].tail(100).isna().sum().sum()) == 0)
check("末行有真实取值", bool(np.isfinite(out["wan_odd_r30"].iloc[-1])), f"wan_odd_r30={out['wan_odd_r30'].iloc[-1]:.4f}")

print("== V3 因果性（无前视）==")
k = 5000
trunc = df.iloc[:k].reset_index(drop=True)
otr = add_pl5_basic_pattern_features(trunc)
diffs = [c for c in new
         if not (abs(float(otr[c].iloc[-1]) - float(out[c].iloc[k - 1])) < 1e-12)]
check(f"截断{k}行末行 == 全量第{k-1}行", len(diffs) == 0, f"不一致列数={len(diffs)}")

print("== V4 训练侧对齐未破坏 ==")
from src.core.adaptive.pl5_basic_features import build_basic_feature_frame  # noqa: E402

POS = ["wan", "qian", "bai", "shi", "ge"]
n0 = 3000
hist = {i: {p: int(df.iloc[i][p]) for p in POS} for i in range(n0)}
X, Y = build_basic_feature_frame(hist)
check("X 行数 = n-1", len(X) == n0 - 1, f"{len(X)}")
check("Y 行数 = n-1", len(Y) == n0 - 1, f"{len(Y)}")
check("Y 为下一期数字 (Y[0]==D[1])", all(int(Y[f"y_{p}"].iloc[0]) == int(df.iloc[1][p]) for p in POS))

print("== V5 自学习可观测（by_feature_group 归因）==")
from src.core.features.engineer import FeatureConfig  # noqa: E402

enabled = FeatureConfig().get_enabled_features()
check("FeatureConfig 读到启用组", len(enabled) > 0, f"{len(enabled)} 组")
check("含 pl5_basic_patterns", "pl5_basic_patterns" in enabled)

# 用临时回放库验证标签能进入 merit_ledger（重定向存储目录，绝不污染生产）
tmp = Path(tempfile.mkdtemp(prefix="pl5_vbasic_verify_"))
try:
    import src.core.learning.experience_replay as er
    orig_dir = er._REPLAY_DIR
    er._REPLAY_DIR = tmp
    er._PREDICTION_FILE = tmp / "prediction_records.jsonl"
    er._TRAINING_FILE = tmp / "training_records.jsonl"
    er._OUTCOME_FILE = tmp / "outcome_records.jsonl"

    fgs = [f"fg:{g}" for g in enabled if g] + ["rfe", "top150"]
    for t in range(12):  # 12 期模拟
        er.record_prediction(
            run_id=f"pred-{t}", cycle="2026-08-30", target_period=2026000 + t,
            used_features={"select_top": 150},
            per_strategy_topk={"ensemble": {p: list(range(8)) for p in POS}},
            per_model_topk={"stacking": {p: list(range(8)) for p in POS}},
            feature_groups=fgs,
        )
        er.record_prediction_outcome(
            target_period=2026000 + t,
            actual_outcome=[t % 10] * 5,
            hit_results={p: {"top8_hit": True} for p in POS},
        )
    ledger = er.merit_ledger(min_deployments=1, k=8)
    by_fg = ledger.get("by_feature_group", {})
    check("by_feature_group 已生成", len(by_fg) > 0, f"{len(by_fg)} 组")
    # 标签带 fg: 前缀，避免与 _fgs 中无前缀的选择方法(rfe)/策略名混淆
    check("pl5_basic_patterns 进入归因表", "fg:pl5_basic_patterns" in by_fg,
          f"keys样例={list(by_fg.keys())[:4]}")
    if "fg:pl5_basic_patterns" in by_fg:
        st = by_fg["fg:pl5_basic_patterns"]
        check("含 wilson 下界与部署数",
              "wilson_lower" in st and "deployments" in st,
              f"n={st.get('deployments')} rate={st.get('oos_hit_rate')}")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print()
print(f"===== {len(PASS)} PASS / {len(FAIL)} FAIL =====")
if FAIL:
    for f in FAIL:
        print("  -", f)
sys.exit(1 if FAIL else 0)
