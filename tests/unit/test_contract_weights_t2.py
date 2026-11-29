"""T-2 回归测试：EnhancedPL5Predictor._coerce_contract_weights。

背景（2026-09-20）：config/model_config.yaml 曾误用键名 `bayesian` 指代 6 模型融合契约的
`bsts`（融合键、DEFAULT_WEIGHTS、_thompson_weight_params 均用 bsts）。导致 pkl `weights` 带
非契约键 bayesian 且未归一化，融合中 bsts 回退默认 0.25、bayesian 的 0.2 被静默丢弃。
_coerce_contract_weights 负责把任意权重 dict 归一到 6 键契约（别名并入、补齐、归一化），
并在 __init__ 与 load 加载路径调用，使存量 pkl 自愈。
"""
import sys
import os

# 项目根（含 src 包）；enhanced_predictor 内部使用绝对导入 src.core...
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from src.core.models.enhanced_predictor import EnhancedPL5Predictor


def test_pkl_real_value_self_heals():
    # 存量 pkl 真实值：含 bayesian 非契约键且未归一化
    raw = {"stacking": 0.4, "hmm": 0.15, "copula": 0.25, "bayesian": 0.2, "mamba": 0.2, "itransformer": 0.2}
    out = EnhancedPL5Predictor._coerce_contract_weights(raw)
    assert set(out.keys()) == set(EnhancedPL5Predictor._CONTRACT_6), out.keys()
    assert "bayesian" not in out and "bsts" in out
    # bayesian 的 0.2 应并入 bsts
    assert abs(out["bsts"] - 0.2 / 1.4) < 1e-9
    # 归一化到和为 1
    assert abs(sum(out.values()) - 1.0) < 1e-9


def test_config_value_clean():
    raw = {"stacking": 0.4, "hmm": 0.15, "copula": 0.25, "bsts": 0.2}
    out = EnhancedPL5Predictor._coerce_contract_weights(raw)
    assert set(out.keys()) == set(EnhancedPL5Predictor._CONTRACT_6)
    assert "bayesian" not in out
    assert abs(sum(out.values()) - 1.0) < 1e-9


def test_missing_keys_filled_from_default():
    raw = {"stacking": 0.5, "hmm": 0.5}  # 缺 copula/bsts/mamba/itransformer
    out = EnhancedPL5Predictor._coerce_contract_weights(raw)
    assert set(out.keys()) == set(EnhancedPL5Predictor._CONTRACT_6)
    # 缺失键用 DEFAULT_WEIGHTS 补齐后归一化
    assert out["bsts"] > 0 and out["mamba"] > 0 and out["itransformer"] > 0
    assert abs(sum(out.values()) - 1.0) < 1e-9


def test_extra_keys_dropped():
    raw = {"stacking": 0.3, "hmm": 0.2, "copula": 0.2, "bsts": 0.15, "mamba": 0.08, "itransformer": 0.07, "junk": 0.99}
    out = EnhancedPL5Predictor._coerce_contract_weights(raw)
    assert "junk" not in out
    assert set(out.keys()) == set(EnhancedPL5Predictor._CONTRACT_6)


def test_empty_and_non_dict_fallback():
    assert EnhancedPL5Predictor._coerce_contract_weights({}) == EnhancedPL5Predictor.DEFAULT_WEIGHTS
    assert EnhancedPL5Predictor._coerce_contract_weights(None) == EnhancedPL5Predictor.DEFAULT_WEIGHTS
    assert EnhancedPL5Predictor._coerce_contract_weights("x") == EnhancedPL5Predictor.DEFAULT_WEIGHTS


def test_non_numeric_values_ignored():
    raw = {"stacking": 0.5, "hmm": "bad", "copula": 0.2, "bsts": 0.15, "mamba": 0.08, "itransformer": 0.07}
    out = EnhancedPL5Predictor._coerce_contract_weights(raw)
    assert set(out.keys()) == set(EnhancedPL5Predictor._CONTRACT_6)
    assert abs(sum(out.values()) - 1.0) < 1e-9


def test_idempotent():
    import math
    raw = {"stacking": 0.4, "hmm": 0.15, "copula": 0.25, "bayesian": 0.2, "mamba": 0.2, "itransformer": 0.2}
    once = EnhancedPL5Predictor._coerce_contract_weights(raw)
    twice = EnhancedPL5Predictor._coerce_contract_weights(once)
    # 幂等到浮点精度（再归一化仅引入 ~1e-16 漂移）
    assert set(once.keys()) == set(twice.keys())
    assert all(math.isclose(once[k], twice[k], rel_tol=1e-9) for k in once)


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print("PASS", t.__name__)
        except AssertionError as e:
            failed += 1
            print("FAIL", t.__name__, "->", e)
    print(f"\n{failed} failed / {len(tests)} total")
    sys.exit(1 if failed else 0)
