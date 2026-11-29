# -*- coding: utf-8 -*-
"""回归锁：``src.core.ssl_pretrain.config`` 的开关解析与目录白名单契约。

覆盖：8 个 ``PL5_SSL_*`` 开关键的默认值与非法值、离线别名的保守收敛、
``report_dir`` 对 4 个生产根与路径穿越的拒绝、关闭态零激活。

⛔ O-8：本文件只读源码与配置对象，产物为 0；不使用任何生产根目录。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.ssl_pretrain.config import (  # noqa: E402
    DEFAULT_ENV,
    DISABLED_VALUES,
    OFFLINE_ONLY_KEYS,
    PROJECT_ROOT,
    SSLContractViolation,
    resolve_config,
)

EXPECTED_KEYS = frozenset(
    {
        "PL5_SSL_PRETRAIN",
        "PL5_SSL_OBJECTIVE",
        "PL5_SSL_DRIFT_LAMBDA",
        "PL5_SSL_PERTURB_PROFILE",
        "PL5_SSL_SEED",
        "PL5_SSL_AB_ARM",
        "PL5_SSL_REPORT_DIR",
        "PL5_SSL_OFFLINE_ONLY",
    }
)


class TestDefaultOff:
    """总开关默认关闭；8 个开关键均为保守默认值。"""

    def test_resolve_config_empty_env_is_inactive(self):
        # Arrange / Act
        cfg = resolve_config(env={})
        # Assert
        assert cfg.is_active() is False
        assert cfg.pretrain_enabled is False

    def test_default_env_contains_exactly_eight_switches(self):
        assert len(DEFAULT_ENV) == 8
        assert set(DEFAULT_ENV) == EXPECTED_KEYS

    def test_default_field_values_are_conservative(self):
        cfg = resolve_config(env={})
        assert cfg.objective == "f1_masked_denoise"
        assert cfg.drift_lambda == (0.0, 0.05, 0.10, 0.20)
        assert cfg.perturb_profile == "all"
        assert cfg.seed == 20261106
        assert cfg.ab_arm == "both"
        assert cfg.report_dir.startswith(".tmp")
        assert cfg.offline_only is True

    @pytest.mark.parametrize("value", list(DISABLED_VALUES) + ["FALSE", " Off "])
    def test_disabled_values_keep_the_stage_off(self, value):
        cfg = resolve_config(env={"PL5_SSL_PRETRAIN": value})
        assert cfg.is_active() is False

    def test_enabling_the_pretrain_switch_activates(self):
        cfg = resolve_config(env={"PL5_SSL_PRETRAIN": "1"})
        assert cfg.is_active() is True

    def test_to_dict_records_inactive_state_and_tmp_root(self):
        payload = resolve_config(env={}).to_dict()
        assert payload["is_active"] is False
        assert payload["report_root"].startswith(str(PROJECT_ROOT / ".tmp"))


class TestSwitchParsing:
    """开关启用时，8 个开关键的非法取值必须显式拒绝，不允许静默回落到默认值。"""

    @pytest.mark.parametrize(
        "key,value",
        [
            ("PL5_SSL_OBJECTIVE", "f2_unregistered"),
            ("PL5_SSL_DRIFT_LAMBDA", "0.0,0.05"),
            ("PL5_SSL_DRIFT_LAMBDA", "0.0,0.30,0.10,0.20"),
            ("PL5_SSL_DRIFT_LAMBDA", "x,0.05,0.10,0.20"),
            ("PL5_SSL_DRIFT_LAMBDA", "0.0,-0.1,0.10,0.20"),
            ("PL5_SSL_PERTURB_PROFILE", "unknown_profile"),
            ("PL5_SSL_SEED", "not-an-int"),
            ("PL5_SSL_AB_ARM", "arm_c"),
            ("PL5_SSL_REPORT_DIR", "logs/ssl_qa"),
        ],
    )
    def test_invalid_switch_value_raises_contract_violation(self, key, value):
        """本意是「开关启用时非法值必须抛」，故显式置 PL5_SSL_PRETRAIN=1。"""
        with pytest.raises(SSLContractViolation):
            resolve_config(env={"PL5_SSL_PRETRAIN": "1", key: value})

    @pytest.mark.parametrize(
        "key,value",
        [
            ("PL5_SSL_OBJECTIVE", ""),
            ("PL5_SSL_OBJECTIVE", "F2"),
            ("PL5_SSL_DRIFT_LAMBDA", "0"),
            ("PL5_SSL_PERTURB_PROFILE", ""),
            ("PL5_SSL_AB_ARM", ""),
        ],
    )
    def test_disabled_switch_ignores_enable_only_invalid_values(self, key, value):
        """回滚契约：总开关关闭时，启用态专属开关的取值不解释、不校验。

        否则 ``PL5_SSL_PRETRAIN=0`` 只要伴随任一非法值就仍抛
        ``SSLContractViolation``，「关掉这个新阶段」这条回滚路径形同虚设。
        """
        cfg = resolve_config(env={"PL5_SSL_PRETRAIN": "0", key: value})
        assert cfg.is_active() is False
        assert cfg.objective == "f1_masked_denoise"
        assert cfg.drift_lambda == (0.0, 0.05, 0.10, 0.20)
        assert cfg.perturb_profile == "all"
        assert cfg.ab_arm == "both"

    def test_lambda_ladder_is_exactly_four_non_decreasing_levels(self):
        cfg = resolve_config(
            env={"PL5_SSL_DRIFT_LAMBDA": "0.0,0.05,0.10,0.20"}
        )
        assert len(cfg.drift_lambda) == 4
        assert all(
            cfg.drift_lambda[i] <= cfg.drift_lambda[i + 1] for i in range(3)
        )


class TestOfflineOnlyAlias:
    """双键别名按「全部启用才算启用」保守收敛，并记录生效键。"""

    def test_both_keys_present_and_enabled_are_recorded(self):
        cfg = resolve_config(
            env={
                "PL5_SSL_OFFLINE_ONLY": "1",
                "PL5_SSL_PRETRAIN_OFFLINE_ONLY": "1",
            }
        )
        assert cfg.offline_only is True
        assert set(cfg.offline_only_aliases) == set(OFFLINE_ONLY_KEYS)

    @pytest.mark.parametrize(
        "values", [("1", "0"), ("0", "1"), ("0", "0"), ("", "1"), ("no", "1")]
    )
    def test_any_disabled_alias_converges_to_false(self, values):
        env = dict(zip(OFFLINE_ONLY_KEYS, values))
        cfg = resolve_config(env=env)
        assert cfg.offline_only is False

    def test_absent_aliases_fall_back_to_default_true(self):
        cfg = resolve_config(env={})
        assert cfg.offline_only is True
        assert cfg.offline_only_aliases == ()


class TestReportDirWhitelist:
    """产物目录必须落在 ``.tmp/`` 内；拒绝 4 个生产根与路径穿越。"""

    @pytest.mark.parametrize(
        "bad",
        [
            "logs/ssl_qa",
            "models/ssl_qa",
            "data/ssl_qa",
            "config/ssl_qa",
            ".tmp/logs/ssl_qa",
            ".tmp/models/ssl_qa",
            ".tmp/data/ssl_qa",
            ".tmp/config/ssl_qa",
            ".tmp/../models/ssl_qa",
            ".tmp/ssl_qa/../../models",
            "F:/PL5/.tmp/ssl_qa",
            "/absolute/ssl_qa",
            "",
        ],
    )
    def test_rejects_production_roots_and_traversal(self, bad):
        with pytest.raises(SSLContractViolation):
            resolve_config(env={"PL5_SSL_REPORT_DIR": bad})

    def test_accepts_tmp_dir_and_normalizes(self):
        cfg = resolve_config(env={"PL5_SSL_REPORT_DIR": ".tmp/ssl_qa_probe/"})
        assert cfg.report_dir == ".tmp/ssl_qa_probe"
        expected = (PROJECT_ROOT / ".tmp" / "ssl_qa_probe").resolve()
        assert cfg.report_root() == expected
        assert cfg.report_root().is_relative_to((PROJECT_ROOT / ".tmp").resolve())
