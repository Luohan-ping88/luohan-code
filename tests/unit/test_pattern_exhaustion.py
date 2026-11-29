"""单元测试: 形态耗散检测 + 盲点修复闸门 (pattern_exhaustion / enhanced_predictor gate)

客户盲点（2026-09-2x）：当某位置近期出现"已完成"的极端形态（对称回文 / 长连号）时，
短窗结构监测器(SWB)仍把相关 digit 当 over_digits 提权推进预测分布，导致
"对称形态顺完了，预测前三还是 936"这类盲猜。

本测试覆盖：
  A. 形态耗散检测器本身（真实千位回文 + 合成回文/连号/随机/持续偏差/边界）。
  B. 预测融合闸门 `_apply_short_window_break_blend`：用真实生产 qian 条目
     (over_digits=[3,6,9]) 证明 —— 旧 state(无 pattern_exhausted) 会提权盲猜，
     新 state(pattern_exhausted=True) 被抑制、p_final 保持不变（回退诚实集成融合）。
"""

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from src.core.analysis.pattern_exhaustion import (  # noqa: E402
    detect_pattern_exhaustion,
    exhaustion_for_position,
    _load_digits,
)

# enhanced_predictor 在部分极简环境可能不可导入(重型依赖) → 优雅跳过
try:
    from src.core.models.enhanced_predictor import EnhancedPL5Predictor  # noqa: E402
except Exception:  # pragma: no cover - 仅环境缺失时触发
    EnhancedPL5Predictor = None


# ───────────────────────────────────────────────────────────
# A. 检测器
# ───────────────────────────────────────────────────────────

def test_real_history_detector_runs_and_is_wellformed():
    """真实历史冒烟：五位置尾段均能被检测且返回结构完整。

    【2026-09-29 复检修正】原用例 `test_real_qian_palindrome_exhausted` 硬断言
    「真实千位尾段必为回文」，属**数据漂移脆弱断言**：该回文是 2026258 边界的
    瞬时形态，后续开奖已将其打破（09-26 复检即已记录"qian 已非 breakout"）。
    历史文件每日期号递增 → 该断言必然随数据演进失效，与检测器正确性无关。

    改为：对真实历史做**结构完整性 + 无异常**的冒烟（保留真实数据覆盖），
    形态族正确性与「回文必检出」由合成用例 `test_synthetic_palindrome`
    与 v2 用例 `test_palindrome_still_works_and_reports_length` 确定性保证。
    """
    digits = _load_digits()
    if digits is None:
        pytest.skip("history file unavailable in this env")
    checked = 0
    for pos in ("wan", "qian", "bai", "shi", "ge"):
        seq = digits.get(pos) or []
        if len(seq) < 2:
            continue
        # 排除已开奖的下一期，避免泄漏（与原用例同口径）
        tail = seq[:-1] if len(seq) > 1 else seq
        res = detect_pattern_exhaustion(tail, sorted({tail[-1]}), window=10)
        assert isinstance(res, dict)
        assert "exhausted" in res and "kind" in res and "exhausted_digits" in res
        assert isinstance(res["exhausted"], bool)
        # 不变量：exhausted 为 True 时必须给出形态族，为 False 时必须为空
        if res["exhausted"]:
            assert res["kind"] is not None
            assert len(res["exhausted_digits"]) > 0
        else:
            assert res["kind"] is None
        checked += 1
    assert checked == 5


def test_synthetic_realistic_palindrome_exhausted():
    """真实场景的确定性复刻：千位尾段 ...39966993 对称回文，over=[3,6,9]。

    用固定序列固化原真实用例的语义（不随历史文件漂移）。
    """
    seq = [1, 7, 2, 0, 5, 3, 9, 9, 6, 6, 9, 9, 3]
    res = detect_pattern_exhaustion(seq, [3, 6, 9], window=10)
    assert res["exhausted"] is True
    assert res["kind"] == "palindrome"
    assert sorted(res["exhausted_digits"]) == [3, 6, 9]


def test_synthetic_palindrome():
    # 8 位对称回文收尾 (检测窗 K=8 命中)
    seq = [1, 2, 3, 4, 4, 3, 2, 1]
    res = detect_pattern_exhaustion(seq, [1, 2, 3, 4], window=10)
    assert res["exhausted"] is True
    assert res["kind"] == "palindrome"

    # 6 位对称回文收尾 (检测窗 K=6 命中)
    seq6 = [9, 9, 5, 4, 4, 5, 9]
    res6 = detect_pattern_exhaustion(seq6, [4, 5, 9], window=10)
    assert res6["exhausted"] is True
    assert res6["kind"] == "palindrome"


def test_synthetic_run_exhausted():
    seq = [0, 1, 2, 3, 4, 5, 6, 7, 9, 9, 9, 9, 3]  # 尾 99993（4连9被3打破）
    res = detect_pattern_exhaustion(seq, [9], window=10)
    assert res["exhausted"] is True
    assert res["kind"] == "run"


def test_random_no_exhaustion():
    """i.i.d. 均匀随机序列不应被判耗散（原意：防误报）。

    【2026-09-29 复检修正】原用例名为"random"却喂了一个**确定性连续递增 ramp**
    `[0..9,0..5]` —— 它不是随机样本。v2 新增「严格单调」族后，尾 6 位 [0,1,2,3,4,5]
    被正确判为已走完形态（over={0,1} 全在块内），用例因此失败。

    这是**用例误设**而非检测器缺陷：ramp 本就是形态，检出是设计语义
    （v2 `test_monotonic_exhaustion_when_over_inside` 已锁定）。
    修正为真正随机的样本（固定种子，可复现），保留原始防误报意图。
    """
    import random

    rng = random.Random(20260929)
    hits = total = 0
    for _ in range(3000):
        seq = [rng.randrange(10) for _ in range(16)]
        w = seq[-10:]
        over = sorted({d for d in w if w.count(d) >= 2})
        if not over:
            continue
        total += 1
        if detect_pattern_exhaustion(seq, over, window=10)["exhausted"]:
            hits += 1
    assert total > 1000, f"样本不足: {total}"
    rate = hits / total
    # 与 v2 `test_random_iid_false_positive_rate_is_bounded` 同口径（<2%）。
    # 注意：i.i.d. 下误报率**非零但极低**——形态判据是结构性判据，
    # 随机序列有小概率恰好生成回文/连号/单调块。硬断言「0 命中」不成立。
    assert rate < 0.02, f"随机误报率过高: {rate:.4%}（形态判据把噪声当成了图案）"


def test_deterministic_ramp_is_exhausted_by_monotonic_family():
    """锁定 v2 语义：连续递增 ramp 由「严格单调」族捕获（非回归）。

    原 `test_random_no_exhaustion` 的旧输入。保留为显式断言，防止后续把
    「ramp 被判耗散」误当缺陷而削弱单调族。
    """
    seq = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 0, 1, 2, 3, 4, 5]
    res = detect_pattern_exhaustion(seq, [0, 1], window=10)
    assert res["exhausted"] is True
    assert res["kind"] == "monotonic"


def test_sustained_bias_not_exhausted():
    """持续偏差(非对称/非连号)不该被判耗散 —— 反向防止误伤真实偏差。"""
    seq = [3, 1, 4, 1, 5, 9, 2, 6, 5, 3, 5, 8, 9, 7, 9, 3, 2, 3, 8, 4]
    res = detect_pattern_exhaustion(seq, [3], window=10)
    assert res["exhausted"] is False


def test_edge_empty_over_digits():
    assert detect_pattern_exhaustion([1, 2, 3, 4, 3, 2, 1], [], window=10)["exhausted"] is False


def test_edge_too_short():
    assert detect_pattern_exhaustion([3, 6], [3, 6], window=10)["exhausted"] is False


def test_exhaustion_for_position_delegates():
    digits = _load_digits()
    if digits is None:
        pytest.skip("history file unavailable in this env")
    # 直接委托封装：传入 digits 字典，避免重复读盘
    res = exhaustion_for_position("qian", [3, 6, 9], digits=digits, window=10)
    assert isinstance(res, dict) and "exhausted" in res


# ───────────────────────────────────────────────────────────
# B. 预测融合闸门（调用真实生产代码，非复刻）
# ───────────────────────────────────────────────────────────

def _qian_production_entry() -> dict:
    """2026259 期真实生产 qian 条目（来自 models/structural_break_state.json）。"""
    return {
        "structure_level": "high",
        "current_S": 0.7243354314427665,
        "quantiles": [0.47469503945243785, 0.5926657840165676],
        "over_digits": [3, 6, 9],
        "under_digits": [0, 1, 2, 4, 5],
        "adj_p_value": 0.16720396943531654,
        "gain_p_high_vs_low": 0.9985826527077535,
    }


def _state_with(entry: dict) -> dict:
    return {"breakout_detected": True, "breakout_positions": {"qian": entry}}


def test_gate_suppresses_exhausted_pattern():
    if EnhancedPL5Predictor is None:
        pytest.skip("enhanced_predictor not importable in this env")

    p_final = np.ones(10, dtype=float) / 10.0

    # 旧行为：state 无 pattern_exhausted 键（修复前的生产 state）
    old_entry = _qian_production_entry()
    blended_old, info_old = EnhancedPL5Predictor._apply_short_window_break_blend(
        None, p_final, "qian", _state_with(old_entry)
    )
    assert info_old is not None and info_old["applied"] is True, "修复前应对 {3,6,9} 提权"
    assert not np.allclose(blended_old, p_final), "修复前 p_final 被改写(盲猜提权)"
    assert (
        blended_old[3] > p_final[3]
        and blended_old[6] > p_final[6]
        and blended_old[9] > p_final[9]
    ), "修复前 {3,6,9} 概率被推高(即 2026259 出 936 的根因)"

    # 新行为：注入真实检测器结果 pattern_exhausted=True（palindrome）
    new_entry = _qian_production_entry()
    new_entry["pattern_exhausted"] = True
    new_entry["exhaustion_kind"] = "palindrome"
    new_entry["exhausted_digits"] = [3, 6, 9]
    blended_new, info_new = EnhancedPL5Predictor._apply_short_window_break_blend(
        None, p_final, "qian", _state_with(new_entry)
    )
    assert info_new is not None
    assert info_new["applied"] is False, "修复后耗散形态应被抑制(不提权)"
    assert info_new["suppressed_by"] == "pattern_exhaustion"
    assert np.allclose(blended_new, p_final), "修复后 p_final 保持不变(回退诚实集成融合)"


def test_gate_backward_compatible_no_key():
    """旧 state 缺 pattern_exhausted 键 → 退回历史行为(不误杀正常提权)。"""
    if EnhancedPL5Predictor is None:
        pytest.skip("enhanced_predictor not importable in this env")
    p_final = np.ones(10, dtype=float) / 10.0
    entry = _qian_production_entry()  # 故意不含 pattern_exhausted
    blended, info = EnhancedPL5Predictor._apply_short_window_break_blend(
        None, p_final, "qian", _state_with(entry)
    )
    assert info is not None and info["applied"] is True
