"""Mamba SSM 前向向量化的等价性回归测试（P1 性能改动 2027-01-01）。

背景：py-spy 定位 ``SelectiveSSMCore.forward`` 是全量训练段（实测 ≥10 min）的栈顶热点。
2027-01-01 把该函数里两处**逐时间步**的 Python 循环向量化：

1. 因果深度卷积（原 ``for i in range(seq_len): for j in range(k)`` → 逐 tap 切片写回）；
2. 状态扫描（原逐点 ``np.outer`` + 临时数组 + ``list.append`` → 预分配缓冲 + ``out=`` 原地写）。

两条改动都**只重排 numpy 调用粒度、不改变浮点运算顺序**，因此输出应与旧实现
**逐位相同**（bitwise equal），而不是「近似相等」。本测试把旧实现原样保留为基准
（``_reference_forward``），并对 S 核 / MambaBlock / MambaSequencePredictor 三层
逐位比对，同时锁定「同 seed 同权重 → 前后输出一致」的可复现性。

若未来有人再改 ``forward`` 的算术顺序，本测试会以 ``np.array_equal`` 直接失败，
避免「数值等价」被静默降级成「差别不大」。
"""

import numpy as np
import pytest
from scipy.special import expit

from src.core.models.mamba_predictor import (
    MambaBlock,
    MambaSequencePredictor,
    SelectiveSSMCore,
)

pytestmark = [pytest.mark.unit, pytest.mark.model, pytest.mark.fast]


def _reference_forward(core: SelectiveSSMCore, x_seq: np.ndarray) -> np.ndarray:
    """改动前（逐时间步）的原始实现，作为逐位等价基准 —— 不要「优化」本函数。"""
    seq_len = x_seq.shape[0]

    conv_out = np.zeros_like(x_seq)
    k = core.conv1d_weight.shape[2]
    for i in range(seq_len):
        for j in range(k):
            idx = i - k + 1 + j
            if 0 <= idx < seq_len:
                conv_out[i] += x_seq[idx] * core.conv1d_weight[:, 0, j]
        conv_out[i] += core.conv1d_bias
    conv_out = conv_out * expit(conv_out)

    dt, x_proj = core._get_dt(conv_out)
    B = x_proj[:, core.dt_rank : core.dt_rank + core.d_state]
    C = x_proj[:, core.dt_rank + core.d_state :]

    A_bar, _B_bar = core._discretize(dt)

    h = np.zeros((core.d_model, core.d_state))
    outputs = []
    for t in range(seq_len):
        h = A_bar[t] * h + np.outer(conv_out[t], B[t])
        outputs.append(h @ C[t] + core.D * conv_out[t])

    y_seq = np.array(outputs)
    return y_seq @ core.out_proj_W + core.out_proj_b


def _make_core(d_model: int = 128, d_state: int = 16, seed: int = 0) -> SelectiveSSMCore:
    """固定 seed 构造 S 核（weights 随 seed 完全确定）。"""
    np.random.seed(seed)
    return SelectiveSSMCore(d_model=d_model, d_state=d_state)


def _make_predictor(seed: int = 7, n_layers: int = 2, d_model: int = 32) -> MambaSequencePredictor:
    np.random.seed(seed)
    return MambaSequencePredictor(n_layers=n_layers, d_model=d_model, d_state=8)


class TestSSMForwardBitwiseEquivalence:
    """核心层：向量化 forward 与逐时间步实现必须逐位相同。"""

    @pytest.mark.parametrize("seq_len", [1, 2, 3, 4, 7, 30, 64])
    def test_forward_matches_reference_bitwise(self, seq_len):
        core = _make_core()
        x = np.random.RandomState(seq_len).randn(seq_len, core.d_model)

        new = core.forward(x)
        old = _reference_forward(core, x)

        assert new.shape == old.shape == (seq_len, core.d_model)
        # 逐位相同：不是 allclose，是 array_equal（含符号零/位模式）
        assert np.array_equal(new, old), (
            f"seq_len={seq_len} 输出与逐时间步实现不再逐位一致，"
            f"max|diff|={np.max(np.abs(new - old)):.3e}"
        )

    def test_forward_is_pure_repeatable(self):
        """同一权重、同一输入连续调用必须完全相同（无隐藏状态残留）。"""
        core = _make_core()
        x = np.random.RandomState(11).randn(30, core.d_model)
        assert np.array_equal(core.forward(x), core.forward(x))

    def test_same_seed_same_weights_same_output(self):
        """两个独立构造（同 seed）的核：权重逐位相同 → 输出逐位相同。"""
        x = np.random.RandomState(12).randn(30, 128)
        core_a = _make_core(seed=3)
        core_b = _make_core(seed=3)
        assert np.array_equal(core_a.conv1d_weight, core_b.conv1d_weight)
        assert np.array_equal(core_a.forward(x), core_b.forward(x))

    def test_conv_padding_head_matches_reference(self):
        """seq_len < k 的头部边界（原实现里 idx<0 的 tap 被跳过）必须保持一致。"""
        core = _make_core(d_model=8, d_state=4)
        for seq_len in (1, 2, 3):
            x = np.random.RandomState(100 + seq_len).randn(seq_len, 8)
            assert np.array_equal(core.forward(x), _reference_forward(core, x))


class TestBlockAndPredictorBitwiseEquivalence:
    """整块 / 整预测器层：端到端输出（含 LayerNorm、dropout=off 路径）不变。"""

    def test_mamba_block_forward_unchanged(self, monkeypatch):
        np.random.seed(0)
        block = MambaBlock(d_model=32)
        block._training = False  # 推理模式：关闭 dropout（生产口径）
        x = np.random.RandomState(21).randn(30, 32)

        new_out = block.forward(x)

        monkeypatch.setattr(SelectiveSSMCore, "forward", _reference_forward)
        old_out = block.forward(x)
        monkeypatch.undo()

        assert np.array_equal(new_out, old_out)

    def test_predict_proba_unchanged(self, monkeypatch):
        predictor = _make_predictor()
        sequence = np.random.RandomState(31).randint(0, 10, 30)

        new_probs = predictor.predict_proba(sequence)

        monkeypatch.setattr(SelectiveSSMCore, "forward", _reference_forward)
        old_probs = predictor.predict_proba(sequence)
        monkeypatch.undo()

        assert np.array_equal(new_probs, old_probs)
        assert new_probs.shape == (10,)
        assert abs(float(new_probs.sum()) - 1.0) < 1e-9

    def test_predict_proba_repeatable_same_weights(self):
        """生产口径复现性：同权重同输入多次推理结果逐位一致（不可有 dropout 泄漏）。"""
        predictor = _make_predictor()
        sequence = np.random.RandomState(32).randint(0, 10, 30)
        first = predictor.predict_proba(sequence)
        second = predictor.predict_proba(sequence)
        assert np.array_equal(first, second)


class TestLayerNormAlreadyVectorized:
    """前提核实：``_layer_norm`` 在基线即为 axis=-1 单次归约（无逐时间步 var/mean）。

    2026-12-31 py-spy 的栈顶签名是 ``numpy._core._methods._var/_mean``，
    但基线代码已是 ``axis=-1`` 的**整表一次归约**；把它「再改一次」是空操作。
    本测试用「与逐行归约实现对齐」的方式锁定语义，防止将来回退成逐时间步归约。
    """

    @staticmethod
    def _rowwise_layer_norm(x, weight, bias, eps=1e-5):
        out = np.empty_like(x)
        for t in range(x.shape[0]):
            row = x[t]
            mean = np.mean(row)
            var = np.var(row)
            out[t] = weight * (row - mean) / np.sqrt(var + eps) + bias
        return out

    def test_block_layer_norm_matches_rowwise(self):
        block = MambaBlock(d_model=16)
        x = np.random.RandomState(41).randn(30, 16)
        got = block._layer_norm(x)
        want = self._rowwise_layer_norm(x, block.norm_weight, block.norm_bias)
        assert np.allclose(got, want, rtol=0, atol=1e-12)

    def test_predictor_layer_norm_matches_rowwise(self):
        predictor = _make_predictor(d_model=16)
        x = np.random.RandomState(42).randn(30, 16)
        got = predictor._layer_norm(x)
        want = self._rowwise_layer_norm(
            x, predictor.final_norm_weight, predictor.final_norm_bias
        )
        assert np.allclose(got, want, rtol=0, atol=1e-12)
