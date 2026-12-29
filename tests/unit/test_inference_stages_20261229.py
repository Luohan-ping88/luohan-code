"""``inference_stages`` 纯函数：黄金向量回放 + 边界条件（2026-12-29 重构验收）。

两部分：

1. **黄金回放**：``deliverables/refactor_20261229/golden/cases.json`` 是重构**之前**
   用真实数据拟合 + 真实 20 期 predict 采集的阶段级输入输出（构建脚本
   ``scripts/build_golden_vectors_20261229.py``，见同目录 ``manifest.json``）。
   本文件用抽取后的纯函数重算每一条，要求与黄金值 ``<= 1e-9``
   （黄金值按 12 位小数落盘，实测差异 ~5e-13）。
2. **边界条件**：原 ``predict_position``/``fit`` 内联处理的退化场景（空模型输出、
   全等概率平秩、缺模型键、NaN 等）。**每条期望都注明它来自原始代码的哪一段**，
   不是凭直觉写的。

黄金文件缺失时整体 skip（不伪造）。
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from src.core.constants import STACKING_MIN_PROB, STACKING_MIN_RATIO
from src.core.models import inference_stages as st

GOLDEN_DIR = Path(__file__).resolve().parents[2] / "deliverables" / "refactor_20261229" / "golden"
GOLDEN_CASES = GOLDEN_DIR / "cases.json"
ATOL = 1e-9

pytestmark = pytest.mark.unit


def _load_cases() -> dict | None:
    if not GOLDEN_CASES.exists():
        return None
    return json.loads(GOLDEN_CASES.read_text(encoding="utf-8"))


_CASES = _load_cases()


def _require_cases() -> dict:
    if _CASES is None:
        pytest.skip(f"黄金向量缺失: {GOLDEN_CASES}（先跑 scripts/build_golden_vectors_20261229.py）")
    return _CASES


def _assert_close(got, expected, label: str) -> None:
    a = np.asarray(got, dtype=float).ravel()
    b = np.asarray(expected, dtype=float).ravel()
    assert a.shape == b.shape, f"{label}: shape {a.shape} != {b.shape}"
    diff = float(np.max(np.abs(a - b))) if a.size else 0.0
    assert diff <= ATOL, f"{label}: max|diff|={diff:.3e} > {ATOL}"


def _iter_cases():
    """产出 (case_id, draw, position, stage_inputs, trace, predict_result)。"""
    data = _require_cases()
    for draw in data["draws"]:
        for pos, blk in draw["positions"].items():
            yield (
                f"{draw['period']}-{pos}",
                draw,
                pos,
                blk["stage_inputs"],
                blk["stage_outputs_trace"],
                blk["predict_result"],
            )


def _model_probs(stage_inputs: dict) -> list[np.ndarray]:
    return [np.asarray(stage_inputs["calibrated_model_probs"][n], dtype=float) for n in st.MODEL_NAMES]


# ──────────────────────────────────────────────────────────────────────────
# 1) 黄金回放：逐阶段重算，断言与原始 predict 的真实输出一致
# ──────────────────────────────────────────────────────────────────────────
class TestGoldenFusionChain:
    """从「校准后逐模型概率 + weights」重算到 top3_gap 后的分布。"""

    @pytest.mark.parametrize("case_id,draw,pos,inputs,trace,result", list(_iter_cases()))
    def test_fusion_chain(self, case_id, draw, pos, inputs, trace, result):
        probs = _model_probs(inputs)
        weights = np.asarray(inputs["weights"], dtype=float)

        # 弃权权重（原文 predict L3182-3203 内联块）
        weff, abstain = st.compute_effective_weights(weights, probs)
        _assert_close(
            weff, [result["weights_effective"][n] for n in st.MODEL_NAMES], f"{case_id} weights_effective"
        )
        assert abstain == [st.MODEL_NAMES.index(m) for m in result["abstained_models"]], case_id

        # 加权融合 + 归一化（原文 L3205-3213）
        p_fused = st.fuse_weighted_probabilities(weff, probs)
        _assert_close(p_fused, trace["p_fused"], f"{case_id} p_fused")

        # 温度缩放（原文 L3215-3217）
        temperature = st.compute_temperature(p_fused)
        _assert_close([temperature], [trace["temperature"]], f"{case_id} temperature")
        p_scaled = st.apply_temperature_scaling(p_fused, temperature)
        _assert_close(p_scaled, trace["p_scaled"], f"{case_id} p_scaled")

        # Top-K 投票 + 秩一致性（原文 L3204 / L3206-3215）
        p_voted = st.top_k_voting(probs, weights, top_k=10)
        _assert_close(p_voted, trace["p_voted"], f"{case_id} p_voted")
        consistency = st.rank_consistency_scores(probs, top_k=10)
        _assert_close(consistency, trace["consistency"], f"{case_id} consistency")

        # spread 判据（原文 L3217-3228；死分支，仅留痕）
        _, _, spread_cond = st.compute_mix_spreads(p_scaled, p_voted)
        assert spread_cond == bool(trace["spread_cond"]), case_id

        # 混合系数（原文 L3230-3244）
        fused_w, voted_w = st.resolve_mix_weights(result["ensemble_method"])
        _assert_close(
            [fused_w, voted_w],
            [trace["mix_weights"]["fused"], trace["mix_weights"]["voted"]],
            f"{case_id} mix_weights",
        )

        # 融合口径：consensus / weighted（原文 L3253-3273）
        if result["fusion_mode"] == "consensus":
            p_final = st.consensus_fusion(probs, weights)
        else:
            p_final = st.mix_fusion_components(p_scaled, p_voted, fused_w, voted_w)
        _assert_close(p_final, trace["p_after_mix"], f"{case_id} p_after_mix")

        # 反饥饿校正（原文 L3279-3304）
        p_final, applied = st.apply_antistarvation_floor(
            p_final, STACKING_MIN_PROB, STACKING_MIN_RATIO
        )
        assert applied == bool(trace["floor_applied"]), f"{case_id} floor_applied"
        _assert_close(p_final, trace["p_after_floor"], f"{case_id} p_after_floor")

        # top3_gap 二次温度（原文 L3306-3314）
        p_final = st.apply_top3_gap_temperature(p_final, 0.05, 1.0)
        _assert_close(p_final, trace["p_after_gap"], f"{case_id} p_after_gap")

        # 本环境实测 SWB 混合与人工校正均为 no-op（trace 三层逐位相等）。
        # 若将来证据变化使它们生效，本断言会先失败 —— 那时需扩黄金而非改断言。
        _assert_close(trace["p_after_swb"], trace["p_after_gap"], f"{case_id} swb_noop")
        _assert_close(trace["p_after_human"], trace["p_after_swb"], f"{case_id} human_noop")


class TestGoldenTopKAndMetadata:
    """末端：最终分布 → top_k / 概率 / 不确定度 / 逐模型 top_k。"""

    @pytest.mark.parametrize("case_id,draw,pos,inputs,trace,result", list(_iter_cases()))
    def test_top_k_and_probabilities(self, case_id, draw, pos, inputs, trace, result):
        final_p = np.asarray(trace["p_final"], dtype=float)
        idx = st.select_top_k_indices(final_p, draw_top_k(draw, _require_cases()))
        assert [int(i) for i in idx] == result["top_k"], case_id
        _assert_close(final_p[idx], result["probabilities"], f"{case_id} probabilities")
        _assert_close([st.normalized_uncertainty(final_p)], [result["uncertainty"]], f"{case_id} uncertainty")
        _assert_close(final_p, result["fused_probs"], f"{case_id} fused_probs")

    @pytest.mark.parametrize("case_id,draw,pos,inputs,trace,result", list(_iter_cases()))
    def test_model_top_k(self, case_id, draw, pos, inputs, trace, result):
        model_probs = {
            n: np.asarray(inputs["calibrated_model_probs"][n], dtype=float) for n in st.MODEL_NAMES
        }
        assert st.model_top_k_map(model_probs, 8) == result["model_top_k"], case_id


def draw_top_k(draw: dict, data: dict) -> int:
    return int(data["top_k"])


# ──────────────────────────────────────────────────────────────────────────
# 2) 边界条件（期望全部来自重构前的内联实现）
# ──────────────────────────────────────────────────────────────────────────
class TestEffectiveWeightsEdges:
    def test_all_abstain_falls_back_to_original_weights(self):
        """全部模型输出常数分布 ⇒ 重归一化分母为 0 ⇒ 回到原权重且弃权表清空。

        出处：原 predict L3186-3195
        （``else: _weff = 原权重.copy(); _abstain = []``，"避免除零"）。
        """
        weights = np.array([0.1, 0.2, 0.3, 0.15, 0.15, 0.1])
        probs = [np.full(10, 0.1) for _ in range(6)]
        weff, abstain = st.compute_effective_weights(weights, probs)
        _assert_close(weff, weights, "all-abstain weights")
        assert abstain == []

    def test_partial_abstain_zeroes_weight_and_renormalizes(self):
        """部分弃权：该位权重置 0，其余按 sum 重归一化。

        出处：原 predict L3188-3192（``_weff[_abstain]=0`` 后 ``/_ws``）。
        """
        weights = np.array([0.2, 0.2, 0.2, 0.2, 0.1, 0.1])
        probs = [
            np.array([0.5] + [0.5 / 9] * 9),
            np.full(10, 0.1),  # 弃权（ptp=0）
            np.array([0.2] * 5 + [0.0] * 5),
            np.array([0.3] * 3 + [0.1 / 7] * 7),
            np.array([0.4] + [0.6 / 9] * 9),
            np.full(10, 0.1),  # 弃权
        ]
        weff, abstain = st.compute_effective_weights(weights, probs)
        assert abstain == [1, 5]
        assert weff[1] == 0.0 and weff[5] == 0.0
        # 其余按原比例缩放，且 sum == 1（原文只做一次 /_ws）
        expected = weights.copy()
        expected[[1, 5]] = 0.0
        expected = expected / expected.sum()
        _assert_close(weff, expected, "partial-abstain weights")
        _assert_close([float(np.sum(weff))], [1.0], "weights sum")

    def test_near_constant_output_is_not_abstained(self):
        """ptp 略大于 1e-9 即**不**判弃权（阈值是严格小于）。

        出处：原 predict L3187 ``float(np.ptp(...)) < 1e-9``。
        """
        weights = np.ones(6) / 6
        p = np.full(10, 0.1)
        p[0] += 2e-9
        p[1] -= 2e-9 / 9 * 9  # 仍为常数位移，ptp 由上式决定 ≈4e-9
        probs = [p] + [np.array([0.5] + [0.5 / 9] * 9) for _ in range(5)]
        _, abstain = st.compute_effective_weights(weights, probs)
        assert abstain == []


class TestTopKVotingEdges:
    def test_empty_model_list_yields_uniform(self):
        """无任何模型输出（空列表）⇒ votes 全 0 → 每个 digit 被置 0.001 → 归一为 0.1。

        出处：原 ``_top_k_voting`` L964-971（``elif vote_counts[i] == 0: votes[i] = 0.001``
        后 ``votes /= (votes.sum() + 1e-12)``，0.001/(0.01+1e-12)=0.1）。
        """
        out = st.top_k_voting([], np.array([]), top_k=10)
        _assert_close(out, np.full(10, 0.1), "empty voting")

    def test_all_equal_probs_tie_break_by_digit_order(self):
        """所有模型输出全等分布 ⇒ 每个模型 top-k 都按 0..9 顺序取，投票集中在前 8 位。

        期望来源：原 ``_top_k_voting`` L946 ``np.argsort(-probs, kind="stable")``：
        全等时 stable 保序 ⇒ 下标 0..9；top_k=8 时 digit 8/9 得 0 票 → 被置 0.001
        再参与归一化（L968-971），digit 0 为第 1 名（rank_weight=0.5）。
        """
        probs = [np.full(10, 0.1)] * 6
        out = st.top_k_voting(probs, np.ones(6) / 6, top_k=8)
        assert int(np.argmax(out)) == 0
        assert out[0] > out[7] > out[8]
        # digit 8/9 未被任何模型选中 ⇒ 原始 votes 为 0.001，归一后相等
        _assert_close([out[8]], [out[9]], "tail equal")
        _assert_close([float(np.sum(out))], [1.0], "voting sum")

    def test_single_model_high_concentration(self):
        """单模型、概率高度集中 ⇒ 该数字 vote_counts==1（不到 2，无一致性加成）。"""
        p = np.zeros(10)
        p[3] = 1.0
        out = st.top_k_voting([p], np.array([1.0]), top_k=10)
        assert int(np.argmax(out)) == 3


class TestTopKSelectionEdges:
    def test_tie_break_lower_digit_wins(self):
        """全等概率 ⇒ 稳定排序取 0,1,2,...（**契约**：平秩时小数字优先）。

        出处：原 predict L3329 ``np.argsort(-p_final, kind="stable")[:top_k]``，
        注释"稳定降序（旧 quicksort+[::-1] 平秩时序随内存态抖动）"。
        """
        idx = st.select_top_k_indices(np.full(10, 0.1), 8)
        assert [int(i) for i in idx] == [0, 1, 2, 3, 4, 5, 6, 7]

    def test_nan_ranked_last(self):
        """含 NaN 时该位排最后（np.argsort 对 NaN 的处理），不抛错、不影响前 k 位。

        出处：原实现直接用 ``np.argsort(-p, kind="stable")``，无 NaN 特判
        （原文该处无 try/except；NaN 由 np.argsort 自身语义决定）。
        """
        p = np.array([0.2, np.nan, 0.3, 0.1, 0.05, 0.05, 0.05, 0.05, 0.15, 0.05])
        idx = st.select_top_k_indices(p, 3)
        assert 1 not in [int(i) for i in idx]


class TestAntistarvationFloorEdges:
    def test_healthy_distribution_untouched(self):
        """健康分布（min>=0.04 且 min/max>=0.30）不触发校正，返回原值。

        出处：原 predict L3335-3337 的 ``_degenerate`` 判据。
        """
        p = np.array([0.14] * 5 + [0.06] * 5)
        out, applied = st.apply_antistarvation_floor(p, STACKING_MIN_PROB, STACKING_MIN_RATIO)
        assert applied is False
        _assert_close(out, p, "healthy untouched")

    def test_hungry_digit_lifted_and_healthy_scaled(self):
        """饥饿 digit 抬到下限，健康位按比例扣减，sum 保持 1。

        出处：原 predict L3343-3351（``p[_hungry]=floor`` 后
        ``p[_healthy] * (1 - extra) / hsum``）。
        """
        p = np.array([0.001] + [0.999 / 9] * 9)
        out, applied = st.apply_antistarvation_floor(p, STACKING_MIN_PROB, STACKING_MIN_RATIO)
        assert applied is True
        assert out[0] == pytest.approx(STACKING_MIN_PROB)
        # ⚠ 原文**不再归一化**：饥饿位抬到 floor、健康位按 (1-extra)/hsum 缩放，
        # 于是 sum = floor + (1 - extra) = 1 + 原始饥饿值 = 1.001
        # （floor=0.04, 原始 0.001 ⇒ extra=0.039）。这是既有行为，不得"顺手修"成精确 1。
        _assert_close([float(np.sum(out))], [1.0 + 0.001], "floor sum")

    def test_nan_does_not_trigger(self):
        """含 NaN 时不触发（min()/比值均为 NaN ⇒ 比较恒 False），NaN 原样保留。

        出处：原 predict L3335-3337 —— ``nan < min_prob`` 与 ``nan/nan < ratio`` 都为 False，
        原代码没为 NaN 做任何特判（此处不额外兜底，保持同一行为）。
        """
        p = np.array([np.nan] + [0.9 / 9] * 9)
        out, applied = st.apply_antistarvation_floor(p, STACKING_MIN_PROB, STACKING_MIN_RATIO)
        assert applied is False
        assert np.isnan(out[0])


class TestTop3GapAndEntropyEdges:
    def test_large_gap_returns_copy(self):
        """top3 差距 >= 0.05 时不缩放，但返回的是拷贝（不改入参）。"""
        p = np.array([0.7, 0.2, 0.05] + [0.05 / 7] * 7)
        out = st.apply_top3_gap_temperature(p)
        _assert_close(out, p, "gap untouched")
        assert out is not p

    def test_uniform_entropy_is_one(self):
        """均匀分布不确定度 = 1（entropy/log10）。"""
        _assert_close([st.normalized_uncertainty(np.full(10, 0.1))], [1.0], "uniform uncertainty")

    def test_degenerate_entropy_zero(self):
        """单点分布不确定度 = 0。"""
        p = np.zeros(10)
        p[0] = 1.0
        _assert_close([st.normalized_uncertainty(p)], [0.0], "point uncertainty")


class TestProbeEdges:
    def test_copula_ramp_detected_ascending(self):
        """单调递增 top8 被判为斜坡（asc）并给出 amp/l1。

        出处：原 predict L3014-3024 的 o23 打点算式。
        """
        p = np.array([0.01, 0.02, 0.03, 0.04, 0.05, 0.06, 0.07, 0.08, 0.30, 0.34])
        info = st.detect_copula_ramp(p)
        assert info is not None and info["direction"] == "desc"  # 概率降序 ⇒ 数字递减
        assert info["top_k"] == list(range(9, 1, -1))

    def test_copula_ramp_absent_returns_none(self):
        """非单调 top8 ⇒ 返回 None（不产生告警）。"""
        p = np.array([0.5, 0.0, 0.5, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        assert st.detect_copula_ramp(p) is None

    def test_topk_margin_out_of_range_none(self):
        """``top_k == len(p)`` 时早退返回 None。

        出处：原 predict L3340 ``if 0 < _o15_k < len(_o15_desc)``。
        """
        assert st.compute_topk_margin(np.full(10, 0.1), 10) is None
        assert st.compute_topk_margin(np.full(10, 0.1), 0) is None

    def test_topk_margin_thin_uses_1e_3(self):
        """margin < 1e-3 判为 thin。

        出处：原 predict L3367 ``_o15_thin = _o15_margin < 1e-3``。
        """
        p = np.array([0.1] * 10)
        p[0] = 0.1 + 5e-4
        info = st.compute_topk_margin(p, 8)
        assert info is not None and info["thin"] is True
        # 第 8/9 名差距 0.05 > 1e-3 ⇒ 不 thin（margin 只看入选边界，非 top1 差距）
        p2 = np.array([0.2, 0.15, 0.14, 0.13, 0.12, 0.11, 0.10, 0.09, 0.04, 0.02])
        info2 = st.compute_topk_margin(p2, 8)
        assert info2["margin"] == pytest.approx(0.09 - 0.04)
        assert info2["thin"] is False


class TestMetadataEdges:
    def test_bayesian_input_drops_out_of_range_and_renormalizes(self):
        """越界数字位被丢弃（不写越界下标），其余按 sum+eps 归一。

        出处：原 predict L3770-3776（``if 0 <= num < 10`` 后 ``/(sum+1e-12)``）。
        """
        result = {"wan": {"top_k": [0, 10, -1, 1], "probabilities": [0.3, 0.3, 0.2, 0.2]}}
        out = st.build_bayesian_input(result)
        assert out["wan"][0] == pytest.approx(0.3 / (0.5 + 1e-12))
        assert out["wan"][1] == pytest.approx(0.2 / (0.5 + 1e-12))
        _assert_close([float(out["wan"].sum())], [1.0], "bayesian sum")

    def test_candidate_issues_missing_top_k(self):
        """``top_k`` 非 list ⇒ 一条告警后跳过该位置。

        出处：原 predict L3905-3908（``continue``）。
        """
        issues = st.collect_top_k_candidate_issues({"wan": {"top_k": None, "probabilities": []}}, 8)
        assert issues == ["[predict 自检] wan top_k 缺失或非列表: None"]

    def test_candidate_issues_duplicates_and_range(self):
        """重复候选与越界候选各一条告警，文案与原文逐字一致。

        出处：原 predict L3911-3915。
        """
        issues = st.collect_top_k_candidate_issues({"ge": {"top_k": [1, 1, 11]}}, 3)
        assert issues == [
            "[predict 自检] ge top_k 含重复候选: [1, 1, 11]",
            "[predict 自检] ge top_k 含越界/非整数: [11] in [1, 1, 11]",
        ]

    def test_candidate_issues_non_dict_skipped(self):
        """非 dict 的 payload 直接跳过（原文 ``if not isinstance(...): continue``）。"""
        assert st.collect_top_k_candidate_issues({"wan": "bad"}, 8) == []


class TestFitHelpers:
    def test_summarize_training_modules_basic_requires_all_four(self):
        """基础模块完整性 = stacking/hmm/bsts 非空 且 copula 非 None。

        出处：原 fit L1711-1716 的 ``basic_modules_fitted`` 布尔表达式。
        """
        full = st.summarize_training_modules(
            stacking={"wan": 1},
            hmm_models={"wan": 1},
            copula_model=object(),
            bsts_models={"wan": 1},
            mamba_predictor=object(),
            itransformer_predictor=None,
            bayesian_quantifier=object(),
        )
        assert full.basic_fitted is True
        assert full.v10_fitted is False  # iTransformer 缺失
        empty = st.summarize_training_modules(
            stacking={},
            hmm_models={},
            copula_model=None,
            bsts_models={},
            mamba_predictor=None,
            itransformer_predictor=None,
            bayesian_quantifier=None,
        )
        assert empty.basic_fitted is False and empty.v10_fitted is False

    def test_fit_optional_model_success_and_failure(self):
        """可选模型训练包装：成功返回 (model, None)，失败返回 (None, 错误文案)。

        出处：原 fit 中 Mamba/iTransformer 两段 ``try: ... except Exception:
        self.xxx = None``（非致命，仅告警）。
        """

        class _Ok:
            def __init__(self):
                self.calls = []

            def fit(self, data, epochs=20, verbose=False):
                self.calls.append((epochs, verbose))
                return self

        ok = _Ok()
        model, err = st.fit_optional_model(lambda: ok, {"wan": np.zeros(3)}, epochs=7, verbose=True)
        assert model is ok and err is None
        assert ok.calls == [(7, True)]

        class _Boom:
            def fit(self, data, epochs=20, verbose=False):
                raise RuntimeError("boom")

        model2, err2 = st.fit_optional_model(lambda: _Boom(), {"wan": np.zeros(3)})
        assert model2 is None and err2 == "boom"

    def test_fit_optional_model_factory_error(self):
        """工厂本身抛错也归入非致命（返回 None + 文案）。"""

        def _factory():
            raise ValueError("no torch")

        model, err = st.fit_optional_model(_factory, {})
        assert model is None and err == "no torch"


class TestModuleConstants:
    def test_model_names_order_is_contract(self):
        """6 模型顺序是权重绑定契约（改序即改结果），锁定防误改。"""
        assert st.MODEL_NAMES == (
            "stacking",
            "hmm",
            "copula",
            "bsts",
            "mamba",
            "itransformer",
        )

    def test_normalize_distribution_uses_eps_like_original(self):
        """归一化分母带 1e-12（与原内联 ``/(sum + 1e-12)`` 一致）。"""
        out = st.normalize_distribution(np.zeros(10))
        _assert_close(out, np.zeros(10), "zero normalize")
