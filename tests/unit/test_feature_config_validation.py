"""特征策略配置结构校验回归测试（tests/unit/test_feature_config_validation.py）。

覆盖 scripts/validate_feature_config.py 与
scripts/pre_cycle_deep_audit.py 的契约基准解析。全部用例只读 / 只写 tmp_path，
不触碰生产模型与配置。

背景（2026-11-14）：``models/feature_config_v9.json`` 曾被巡检当作「N 天未刷新」
的可疑项，实为人工确认的冻结锚点——对它谈新鲜度没有判定意义，能判定的是结构
不变量（键集一致 / enabled 显式 / TF 组关闭 / 窗口列表合法）。本测试固化这些判据，
防止「校验器悄悄放行」。

运行: venv/Scripts/python.exe -m pytest tests/unit/test_feature_config_validation.py -q
"""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import pre_cycle_deep_audit as audit  # noqa: E402
import validate_feature_config as vfc  # noqa: E402


def _cfg(**overrides):
    """构造一份最小合法配置（2 组，键集由测试显式控制）。"""
    base = {
        "entropy": {"enabled": True, "windows": [10, 20], "description": "熵值特征"},
        "markov": {"enabled": False, "order": 2, "description": "马尔可夫特征"},
    }
    base.update(overrides)
    return base


class TestValidateData:

    def test_clean_config_passes(self):
        errors, warnings, infos = vfc.validate_feature_config_data(
            _cfg(), default_keys=["entropy", "markov"])
        assert errors == []
        assert warnings == []
        assert any("启用 1 / 共 2 组" in i for i in infos)

    def test_unknown_key_is_error(self):
        """幻影组：会被 get_enabled_features 当启用特征传给 builder。"""
        cfg = _cfg(_meta={"verified_at": "2026-11-14"})
        errors, _, _ = vfc.validate_feature_config_data(
            cfg, default_keys=["entropy", "markov"])
        assert any("幻影组" in e and "_meta" in e for e in errors)

    def test_missing_default_key_is_error(self):
        """少键：配置缺失回退时该族特征静默消失（171 列契约无声跌破）。"""
        errors, _, _ = vfc.validate_feature_config_data(
            _cfg(), default_keys=["entropy", "markov", "time_series"])
        assert any("time_series" in e for e in errors)

    def test_missing_enabled_is_error(self):
        """缺 enabled 时 get_enabled_features 隐式默认=启用，必须拦。"""
        cfg = _cfg(markov={"order": 2, "description": "无 enabled"})
        errors, _, _ = vfc.validate_feature_config_data(
            cfg, default_keys=["entropy", "markov"])
        assert any("缺 enabled" in e for e in errors)

    def test_non_bool_enabled_is_error(self):
        cfg = _cfg(markov={"enabled": "yes", "description": "字符串"})
        errors, _, _ = vfc.validate_feature_config_data(
            cfg, default_keys=["entropy", "markov"])
        assert any("不是布尔值" in e for e in errors)

    def test_zero_enabled_is_error(self):
        cfg = _cfg(entropy={"enabled": False, "windows": [10], "description": "d"},
                   markov={"enabled": False, "description": "d"})
        errors, _, _ = vfc.validate_feature_config_data(
            cfg, default_keys=["entropy", "markov"])
        assert any("启用组数为 0" in e for e in errors)

    def test_deep_learning_enabled_is_error(self):
        """numpy 2.4.4 与 TF 不兼容：置 true 必须直接判不合格。"""
        cfg = _cfg(deep_learning={"enabled": True, "description": "LSTM"})
        errors, _, _ = vfc.validate_feature_config_data(
            cfg, default_keys=["entropy", "markov", "deep_learning"])
        assert any("deep_learning" in e and "必须保持关闭" in e for e in errors)

    def test_bad_window_list_is_warning_not_error(self):
        cfg = _cfg(entropy={"enabled": True, "windows": [], "description": "d"})
        errors, warnings, _ = vfc.validate_feature_config_data(
            cfg, default_keys=["entropy", "markov"])
        assert errors == []
        assert any("entropy.windows" in w for w in warnings)

    def test_non_dict_root_is_error(self):
        errors, _, _ = vfc.validate_feature_config_data(["not", "a", "dict"])
        assert errors

    def test_non_dict_value_is_error(self):
        cfg = _cfg(markov=3)
        errors, _, _ = vfc.validate_feature_config_data(
            cfg, default_keys=["entropy", "markov"])
        assert any("AttributeError" in e for e in errors)


class TestDefaultKeysFromAst:

    def test_default_keys_extracted(self):
        """AST 提取不依赖 import engineer（避免拉 numpy/pandas/lightgbm）。"""
        keys, err = vfc.load_default_keys()
        assert err == ""
        assert keys, "DEFAULT_CONFIG 键集为空"
        assert "time_series" in keys and "deep_learning" in keys
        assert len(keys) == len(set(keys)), "键集有重复"

    def test_default_keys_match_production_config(self):
        """代码默认集与生产配置键集必须完全一致（缺组/幻影组都会造成静默失配）。"""
        keys, _ = vfc.load_default_keys()
        cfg_path = ROOT / "models" / "feature_config_v9.json"
        if not cfg_path.exists():
            pytest.skip("生产特征配置缺失，跳过键集一致性校验")
        cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        assert sorted(cfg) == sorted(keys)


class TestRealConfig:

    def test_production_config_is_valid(self):
        errors, warnings, infos = vfc.validate_file()
        assert errors == [], "生产特征配置结构校验未通过: %s" % errors
        assert warnings == [], "生产特征配置存在结构提示: %s" % warnings
        assert any("键集与 DEFAULT_CONFIG 完全一致" in i for i in infos)

    def test_bom_config_still_parses(self, tmp_path):
        """编码契约：带 BOM 的配置必须照常解析（裸 utf-8 会 JSONDecodeError）。"""
        p = tmp_path / "feature_config_v9.json"
        p.write_text(json.dumps(_cfg(), ensure_ascii=False, indent=2), encoding="utf-8-sig")
        errors, _, _ = vfc.validate_file(p, default_keys=["entropy", "markov"])
        assert errors == []

    def test_missing_file_is_error(self, tmp_path):
        errors, _, _ = vfc.validate_file(tmp_path / "nope.json")
        assert any("不存在" in e for e in errors)


class TestContractBaselineHook:
    """审计侧契约基准解析（与 TestContractExpected 互补：这里锁审计真实产物）。"""

    def test_live_baseline_is_determinable(self):
        exp, src = audit.resolve_contract_expected(audit.MODELS)
        assert exp == 171, "契约基准应为 171 列，实际 %r（源 %s）" % (exp, src)
        assert src.endswith("best_config.select_top")


class TestNoConfigEnableSet:
    """use_config=False 的启用集合必须与 2026-11-14 补全前逐项一致（16 组）。

    为什么需要单独锁：该路径（``FeatureEngineerV9(use_config=False)`` ⇒ ``self.config
    is None``）取的是 ``DEFAULT_CONFIG`` 的**全部键**，不看 ``enabled`` 标记。因此
    「补全 5 个 enabled=False 的组」在配置路径零影响，却会**真的启用**这 5 组。

    实证（2026-11-14 全量回归）：未排除时 ``test_extract_features_with_scaler`` 红在
    ``'DataFrame' object has no attribute 'dtype'`` —— 新组与既有组产出同名特征列，
    ``result[c]`` 从 Series 退化成 DataFrame。故用 ``NO_CONFIG_EXCLUDED`` 显式排除。
    """

    LEGACY_16 = {
        "centroid", "chaos", "cross_correlation", "cross_period_dynamic",
        "cross_period_state", "entropy", "extreme", "fourier", "garch", "granger",
        "markov", "momentum", "pattern", "pl5_basic_patterns", "pl5_specific",
        "volatility_range",
    }

    def test_default_config_group_count_matches_production(self):
        """代码默认集组数 = 生产配置组数 = 22（含候选组 pl5_morphology，默认关闭）。"""
        from src.core.features.engineer import FeatureConfig

        assert len(FeatureConfig.DEFAULT_CONFIG) == 22, (
            "DEFAULT_CONFIG 组数应等于 feature_config_v9.json 的 22 组（结构不变量）"
        )

    def test_no_config_path_equals_legacy_16(self):
        from src.core.features.engineer import FeatureConfig

        effective = set(FeatureConfig.DEFAULT_CONFIG) - set(FeatureConfig.NO_CONFIG_EXCLUDED)
        assert effective == self.LEGACY_16, (
            "无配置路径的启用集合变了：多出 %s，少了 %s。该集合被 use_config=False 的"
            "训练/测试直接消费，变动前须重跑全量回归（特征列数会变）"
            % (sorted(effective - self.LEGACY_16), sorted(self.LEGACY_16 - effective))
        )

    def test_excluded_groups_exist_in_default_config(self):
        from src.core.features.engineer import FeatureConfig

        missing = set(FeatureConfig.NO_CONFIG_EXCLUDED) - set(FeatureConfig.DEFAULT_CONFIG)
        assert not missing, f"NO_CONFIG_EXCLUDED 含未知组：{missing}（排除集已腐烂）"
