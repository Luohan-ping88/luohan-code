"""
T-03 Mamba SSM 预测器单元测试（SSM 核心纯数值逻辑）

覆盖 src/core/models/mamba_predictor.py 的 SelectiveSSMCore 纯数值方法
（不实例化完整 MambaBlock，避免 torch/随机参数初始化）：
  - _discretize（ZOH 离散化：A_bar = exp(Δ·A) 落入 (0,1)，B_bar=Δ）
  - _get_dt（输入依赖 Δt 投影 + [dt_min, dt_max] 裁剪）

构造核心用 __new__ 并手动注入最小 SSM 参数，做确定性数值断言。
"""

import numpy as np
import pytest

from src.core.models.mamba_predictor import SelectiveSSMCore


def _make_core(d_model=4, d_state=3, dt_min=0.001, dt_max=0.1):
    core = SelectiveSSMCore.__new__(SelectiveSSMCore)
    core.d_model = d_model
    core.d_state = d_state
    core.dt_min = dt_min
    core.dt_max = dt_max
    core.dt_rank = 1
    rng = np.random.default_rng(0)
    scale = d_model**-0.5
    core.A_log = np.tile(np.log(np.arange(1, d_state + 1).astype(float)), (d_model, 1))
    core.x_proj_W = rng.standard_normal((d_model, core.dt_rank + d_state * 2)) * scale
    core.x_proj_b = np.zeros(core.dt_rank + d_state * 2)
    core.dt_proj_W = rng.standard_normal((core.dt_rank, d_model)) * scale
    core.dt_proj_b = np.exp(
        rng.uniform(np.log(dt_min), np.log(dt_max), d_model)
    )
    return core


class TestDiscretize:
    def test_a_bar_in_unit_interval(self):
        core = _make_core()
        dt = np.full((5, core.d_model), 0.05)
        A_bar, B_bar = core._discretize(dt)
        # A = -exp(A_log) < 0，Δ>0 → exp(Δ·A) ∈ (0,1)
        assert A_bar.shape == (5, core.d_model, core.d_state)
        assert np.all(A_bar > 0.0)
        assert np.all(A_bar < 1.0)
        # B_bar 形状与 dt 一致（最后一维展开为 1）
        assert B_bar.shape == (5, core.d_model, 1)

    def test_b_bar_equals_dt(self):
        core = _make_core()
        dt = np.full((3, core.d_model), 0.02)
        _, B_bar = core._discretize(dt)
        assert np.allclose(B_bar[:, :, 0], dt)


class TestGetDt:
    def test_output_shape_and_clip(self):
        core = _make_core(dt_min=0.001, dt_max=0.1)
        seq_len = 6
        x = np.random.default_rng(1).standard_normal((seq_len, core.d_model))
        dt, x_proj = core._get_dt(x)
        assert dt.shape == (seq_len, core.d_model)
        assert x_proj.shape == (seq_len, core.dt_rank + core.d_state * 2)
        # 必须严格裁剪在 [dt_min, dt_max]
        assert dt.min() >= core.dt_min - 1e-12
        assert dt.max() <= core.dt_max + 1e-12

    def test_deterministic(self):
        core = _make_core()
        x = np.random.default_rng(2).standard_normal((4, core.d_model))
        dt1, _ = core._get_dt(x)
        dt2, _ = core._get_dt(x)
        assert np.allclose(dt1, dt2)
