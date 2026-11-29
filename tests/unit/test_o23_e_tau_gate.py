# -*- coding: utf-8 -*-
"""O-23 E 方案：copula τ 显著性门控（默认关闭，fail-open）的定向测试。

门控语义（生产 _o23_apply_tau_gate，直接 import 调用生产实现，非复刻）：
  enabled 且 tau_sig 有效且 n_significant_pairs == 0 -> p_copula 回退均匀（弃权）；
  其余一切情况 -> 保持原 p_copula（fail-open：sig 缺失/None/异常/有显著对/开关关）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.core.models.enhanced_predictor import (  # noqa: E402
    _O23_E_GATE_ENABLED,
    _o23_apply_tau_gate,
)

RAMP = np.linspace(0.19, 0.01, 10)  # 单调斜坡形态
UNIFORM = np.ones(10) / 10.0
SIG_CLEAN = {"n_significant_pairs": 0, "mean_abs_tau": 0.0102, "max_abs_tau": 0.0188, "max_tau_p": 0.62}
SIG_DIRTY = {"n_significant_pairs": 2, "mean_abs_tau": 0.05, "max_abs_tau": 0.09, "max_tau_p": 0.01}


def test_gate_off_never_changes_anything():
    """开关关闭（当前生产默认）：无论 sig 如何，绝不改动 p_copula。"""
    assert _O23_E_GATE_ENABLED is False, "E 门控默认必须关闭（切生产须走 A/B 门流程）"
    out, gated = _o23_apply_tau_gate(RAMP, SIG_CLEAN, "wan", enabled=False)
    assert gated is False
    assert np.array_equal(out, RAMP)
    out, gated = _o23_apply_tau_gate(RAMP, None, "wan", enabled=False)
    assert gated is False and np.array_equal(out, RAMP)


def test_gate_on_clean_sig_falls_back_to_uniform():
    out, gated = _o23_apply_tau_gate(RAMP, SIG_CLEAN, "wan", enabled=True)
    assert gated is True
    assert np.allclose(out, UNIFORM)


def test_gate_on_significant_pairs_keeps_original():
    """存在显著依赖对 -> copula 可能携带真实信号，不降级。"""
    out, gated = _o23_apply_tau_gate(RAMP, SIG_DIRTY, "wan", enabled=True)
    assert gated is False
    assert np.array_equal(out, RAMP)


@pytest.mark.parametrize(
    "bad_sig",
    [None, {}, {"n_significant_pairs": -1}, {"n_significant_pairs": "oops"}],
)
def test_gate_fail_open_on_missing_or_corrupt_sig(bad_sig):
    out, gated = _o23_apply_tau_gate(RAMP, bad_sig, "wan", enabled=True)
    assert gated is False
    assert np.array_equal(out, RAMP)


def test_gate_never_raises_on_hostile_input():
    class Boom:
        def get(self, *a, **k):
            raise RuntimeError("boom")

        def __bool__(self):
            raise RuntimeError("boom")

    out, gated = _o23_apply_tau_gate(RAMP, Boom(), "wan", enabled=True)
    assert gated is False
    assert np.array_equal(out, RAMP)


def test_uniform_output_is_valid_distribution():
    out, gated = _o23_apply_tau_gate(RAMP, SIG_CLEAN, "wan", enabled=True)
    assert gated is True
    assert abs(out.sum() - 1.0) < 1e-12
    assert out.min() > 0
