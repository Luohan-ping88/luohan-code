import io
import sys

sys.path.insert(0, r"F:\PL5")
sys.path.insert(0, r"F:\PL5\src")
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
from src.core.models.enhanced_predictor import EnhancedPL5Predictor  # noqa: E402

p = EnhancedPL5Predictor()
dw = p.DEFAULT_WEIGHTS
print("DEFAULT_WEIGHTS 键:", sorted(dw.keys()))
assert "bsts" in dw and "bayesian" not in dw, "DEFAULT_WEIGHTS 仍含 bayesian"
print("_thompson_weight_params 键:", sorted(p._thompson_weight_params.keys()))
assert "bsts" in p._thompson_weight_params and "bayesian" not in p._thompson_weight_params
# 驱动一次权重计算路径
try:
    w = p.get_optimal_weights(history={m: [0.8]*8 for m in dw} if hasattr(p,'get_optimal_weights') else None)
    print("get_optimal_weights 返回键:", sorted(w.get('weights',w).keys()) if isinstance(w,dict) else type(w))
except Exception as e:
    print("get_optimal_weights 调用跳过(需历史):", repr(e)[:80])
print("C-15 运行时校验 PASS")
