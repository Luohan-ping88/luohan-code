"""【2026-10-06 回归锁】短期变化形态观察族 delta_pattern_short。

锁四件事：
  1. 读数结构完整（5 位置 × 窗口 × 5 指标，全部与零假设同报）；
  2. 零假设基准真实：纯 i.i.d. 随机序列上各读数均值须落在解析期望噪声带内
     （防"拍脑袋基准"复发——对照 10-06 变点 continue 0.12 阈值 34.8% 误报事故）；
  3. 观察族真源注册（OBSERVATION_CATEGORIES 由唯一真源派生）；
  4. 生成建议为纯描述（REGULAR + observe action，绝不携带可执行动作语义）。
"""

import numpy as np
import pytest

from src.core.analysis.delta_pattern import (
    _IID_MEAN_ABS_DELTA,
    _IID_P_JUMP,
    _IID_P_MICRO,
    _IID_P_SAME_BAND,
    _IID_P_SAME_DIGIT,
    WINDOWS,
    compute_delta_pattern,
    get_delta_pattern_insight,
)
from src.core.self_learning import OBSERVATION_CATEGORIES


def test_reads_structure_complete():
    """5 位置 × 每窗 × 5 指标 + 零假设基准必须齐全。"""
    rng = np.random.default_rng(7)
    periods = [str(2026000 + i) for i in range(120)]
    digits = rng.integers(0, 10, size=(120, 5))
    ins = compute_delta_pattern(digits, periods)
    assert ins["available"]
    assert set(ins["windows"].keys()) == set(WINDOWS)
    for w, wres in ins["windows"].items():
        assert set(wres.keys()) == {"wan", "qian", "bai", "shi", "ge"}
        for pos, rd in wres.items():
            for key in (
                "mean_abs_delta",
                "mean_abs_z",
                "micro_rate",
                "micro_z",
                "jump_rate",
                "jump_z",
                "same_digit_rate",
                "same_digit_z",
                "band_stick_rate",
                "band_stick_z",
            ):
                assert key in rd, f"window={w} pos={pos} 缺 {key}"
    bl = ins["iid_baseline"]
    assert bl["mean_abs_delta"] == pytest.approx(_IID_MEAN_ABS_DELTA)
    assert bl["p_same_band"] == pytest.approx(_IID_P_SAME_BAND)


def test_iid_baseline_holds_on_pure_random():
    """纯随机序列上，各读数的样本均值必须贴近解析零假设（teeth：基准错了必炸）。

    200 条序列 × 220 期 → 每条 30 期窗读数，均值的标准误按模拟实测对比解析期望。
    """
    rng = np.random.default_rng(20261006)
    n_sim, n_len, w = 200, 220, 30
    micros, jumps, sticks, sames, means = [], [], [], [], []
    for _ in range(n_sim):
        dg = rng.integers(0, 10, size=(n_len, 5))
        periods = [str(i) for i in range(n_len)]
        ins = compute_delta_pattern(dg, periods, windows=(w,))
        rd = ins["windows"][w]["wan"]
        micros.append(rd["micro_rate"])
        jumps.append(rd["jump_rate"])
        sticks.append(rd["band_stick_rate"])
        sames.append(rd["same_digit_rate"])
        means.append(rd["mean_abs_delta"])

    def _assert_close(sample, exp, tol):
        m = float(np.mean(sample))
        assert abs(m - exp) < tol, f"均值 {m:.4f} 偏离零假设 {exp} 超过 {tol}（基准失真）"

    # 200 样本均值的 se：单序列读数 se ≈ sqrt(p(1-p)/30)≈0.082 → 均值 se≈0.006，给 3σ 余量
    _assert_close(micros, _IID_P_MICRO, 0.03)
    _assert_close(jumps, _IID_P_JUMP, 0.03)
    _assert_close(sticks, _IID_P_SAME_BAND, 0.02)
    _assert_close(sames, _IID_P_SAME_DIGIT, 0.015)
    _assert_close(means, _IID_MEAN_ABS_DELTA, 0.10)


def test_short_history_fail_open():
    """历史过短必须 available=False（fail-open），不抛异常。"""
    rng = np.random.default_rng(1)
    ins = compute_delta_pattern(rng.integers(0, 10, size=(8, 5)), [str(i) for i in range(8)])
    assert not ins["available"]


def test_real_history_insight_available():
    """真实生产历史必须可读且 available（守护数据路径契约 data/raw/pl5_history.txt）。"""
    ins = get_delta_pattern_insight()
    assert ins["available"], f"真实历史读数失败: {ins.get('reason')}"
    assert ins["n_history"] > 7000
    # 30 期窗全部 5 位置有读数
    assert set(ins["windows"][30].keys()) == {"wan", "qian", "bai", "shi", "ge"}


def test_observation_category_registered():
    """第 14 类必须进观察族真源（结构性断言，禁硬编码全集字面量）。"""
    assert "delta_pattern_short" in OBSERVATION_CATEGORIES


def test_suggestions_are_descriptive_only():
    """生成建议必须 REGULAR + observe action（纯描述，绝不携带可执行动作语义）。"""
    from src.core.self_learning import SelfLearningSystem, SuggestionPriority

    eng = SelfLearningSystem()
    sugs = eng._generate_delta_pattern_suggestions()
    assert isinstance(sugs, list)
    if not sugs:
        pytest.skip("真实历史当前无可展示读数（不制造伪建议）")
    for s in sugs:
        assert s.category == "delta_pattern_short"
        assert s.priority == SuggestionPriority.REGULAR
        sm = s.source_metrics or {}
        assert sm.get("action") == "observe_delta_pattern"
        desc = s.description
        assert "不动作、不改生产" in desc or "不动作" in desc
