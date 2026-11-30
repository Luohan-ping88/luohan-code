import json
import shutil
import sys
import tempfile

sys.path.insert(0, "F:/PL5")
from pathlib import Path

# ============ 1) apply_strategy_weights 三维设置 ============
from src.core.models.enhanced_predictor import EnhancedPL5Predictor


class FakePred:
    def __init__(self):
        self.weights = {
            "stacking": 0.2,
            "hmm": 0.2,
            "copula": 0.2,
            "bsts": 0.2,
            "mamba": 0.2,
            "itransformer": 0.2,
        }
        self._strategy_weights = None
        self.ensemble_method = "weighted_average"
        self.feature_selection_method = None


p = FakePred()
# 老策略只含 4 模型 -> mamba/itransformer 应置 0（不偷加默认份额）
EnhancedPL5Predictor.apply_strategy_weights(
    p,
    {"stacking": 0.7, "hmm": 0.1, "copula": 0.1, "bsts": 0.1},
    ensemble_method="voting",
    feature_selection="all",
)
assert p._strategy_weights is not None and p._strategy_weights.shape == (6,)
assert abs(p._strategy_weights.sum() - 1.0) < 1e-9
assert p._strategy_weights[4] == 0.0 and p._strategy_weights[5] == 0.0, p._strategy_weights
assert p.ensemble_method == "voting", p.ensemble_method
assert p.feature_selection_method == "all", p.feature_selection_method
print("[OK] 三维+缺失置0: weights(6维, mamba/itrans=0) + ensemble=voting + feature=all")

# 仅切集成模式（无权重）
p2 = FakePred()
EnhancedPL5Predictor.apply_strategy_weights(
    p2, None, ensemble_method="weighted_average", feature_selection="rfe"
)
assert p2._strategy_weights is None
assert p2.ensemble_method == "weighted_average"
assert p2.feature_selection_method == "rfe"
print("[OK] 仅集成/特征: weights=None(回退动态) + ensemble=weighted_average + feature=rfe")

# 非法值忽略
p3 = FakePred()
EnhancedPL5Predictor.apply_strategy_weights(
    p3, None, ensemble_method="bogus", feature_selection="x"
)
assert p3.ensemble_method == "weighted_average" and p3.feature_selection_method is None
print("[OK] 非法 ensemble/feature 被忽略(保持默认)")

# ============ 2) 调度器 _resolve_selected_strategy_config 完整解析 ============
import types  # noqa: E402

import src.app.auto_scheduler_v8 as A  # noqa: E402

tmp = Path(tempfile.mkdtemp(prefix="pl5_strat_test_"))
A.LOGS_DIR = tmp  # 隔离：不触碰真实 logs 目录


class Mini:
    pass


m = Mini()
m._selected_strategy_name = None
m._selected_strategy_config = None
resolve = types.MethodType(A.AutoSchedulerV8._resolve_selected_strategy_config, m)

# fixture A: 投票集成策略
(tmp / "deep_strategy_optimization.json").write_text(
    json.dumps({"best_strategy": "voting_ensemble"}), encoding="utf-8"
)
cfg = resolve()
assert cfg and cfg["name"] == "voting_ensemble", cfg
assert cfg["ensemble_method"] == "voting" and cfg["feature_selection"] == "all", cfg
assert "model_weights" in cfg
print("[OK] resolve voting_ensemble -> ensemble=voting, feature=all")

# fixture B: RFE 特征策略
(tmp / "deep_strategy_optimization.json").write_text(
    json.dumps({"best_strategy": "rfe_features"}), encoding="utf-8"
)
cfg2 = resolve()
assert cfg2["feature_selection"] == "rfe", cfg2
assert cfg2["ensemble_method"] == "weighted_average", cfg2
print("[OK] resolve rfe_features -> feature=rfe, ensemble=weighted_average")

# fixture C: 未知策略 -> None（防御式回退默认动态权重）
(tmp / "deep_strategy_optimization.json").write_text(
    json.dumps({"best_strategy": "does_not_exist"}), encoding="utf-8"
)
assert resolve() is None
print("[OK] resolve 未知策略 -> None(回退默认)")

# fixture D: 文件缺失 -> None（防御式）
(tmp / "deep_strategy_optimization.json").unlink()
assert resolve() is None
print("[OK] resolve 文件缺失 -> None(回退默认)")

# 清理
shutil.rmtree(tmp, ignore_errors=True)
A.LOGS_DIR = Path("F:/PL5/logs")

print("\nALL TESTS PASSED")
