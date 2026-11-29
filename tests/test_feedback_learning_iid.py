#!/usr/bin/env python3
"""V10.8 摘帽改造后验证：i.i.d. 基线作为「非压制式参照」的标注逻辑。

反馈学习已从旧「i.i.d. 硬上限强制降级(_downgrade_to_iid_ceiling)」改造为
「诚实基线标注(_annotate_iid_baseline)」：已达基线的 issue 仅追加参照说明、
保留 severity，真正的"是否可超越基线"交由 walk-forward 样本外边缘检测判定。

纯逻辑、无 IO、无模型加载，确定性可重复。
"""

import sys

sys.path.insert(0, "src")

from src.core.feedback_learning import _IID_TOL, IID_BASELINE, FeedbackAnalyzer


def _make_analyzer():
    # 不触发 __init__（避免加载数据/模型）；标注函数只用模块级常量与 re
    return FeedbackAnalyzer.__new__(FeedbackAnalyzer)


def test_iid_baseline_constants():
    # 非"上限"，仅作检验参照；top8=0.80 是盲选 8 个的伯努利噪声基线
    assert IID_BASELINE == {"top1": 0.10, "top3": 0.30, "top5": 0.50, "top8": 0.80}
    assert _IID_TOL > 0


def test_annotate_keeps_severity_at_baseline():
    """已达基线(≥ 基线-容差)的 issue 仅追加标注、保留原 severity —— 不再压制降级"""
    fa = _make_analyzer()
    issues = [
        {
            "severity": "high",
            "category": "overall_performance",
            "description": "8码总体命中率未达到目标",
            "current_value": 0.80,  # == 基线 0.80
        },
        {
            "severity": "high",
            "category": "position_qian",
            "description": "qian位8码命中率未达到目标",
            "current_value": 0.81,  # > 基线
        },
    ]
    out = fa._annotate_iid_baseline(issues)
    for it in out:
        # 标注追加了 i.i.d. 参照说明
        assert "i.i.d. 基线参照" in it["description"]
        # 保留原 severity，不做降级
        assert it["severity"] == "high"


def test_no_annotation_below_ceiling_tol():
    """显著低于基线(超出容差)的 issue 不做基线标注"""
    fa = _make_analyzer()
    issues = [
        {
            "severity": "high",
            "category": "position_bai",
            "description": "bai位8码命中率未达到目标",
            "current_value": 0.60,  # < 0.80 - 0.03
        },
    ]
    out = fa._annotate_iid_baseline(issues)
    assert "i.i.d. 基线参照" not in out[0]["description"]
    assert out[0]["severity"] == "high"