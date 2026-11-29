"""回归锁：i.i.d. 三段式口径 + 措辞违规检测。

防的核心回归（2026-10-30 会话实际犯过两次）：
1. 把「未证伪」说成「不存在可利用规律」—— 违规句式必须被拦住。
2. 把「敌不动我不动」误用为「禁止写回文件」—— 必须能识别这个特定误用。
3. 正常表述（如「未拒绝 i.i.d. 零假设」）不得误报。
"""

from __future__ import annotations

import pytest

from src.core.analysis import iid_scope as sc


VIOLATIONS = [
    ("i.i.d. 下换号是代价", "iid_as_premise"),
    ("i.i.d. 条件下这就是噪声", "iid_as_premise"),
    ("该偏差 = 噪声", "equals_noise"),
    ("这个信号就是噪声", "equals_noise"),
    ("判定为伪信号", "pseudo_signal"),
    ("短期偏离不可预测", "unpredictable"),
    ("已证明 i.i.d. 成立", "proved_iid"),
    ("证实了均匀分布", "proved_uniform"),
    ("机制永远不变", "forever_true"),
    ("结论始终成立", "forever_true"),
    ("不存在可利用规律", "no_exploitable"),
    ("不存在可利用的结构", "no_exploitable"),
    ("全历史统计证伪了该信号", "falsified_by_dilution"),
    ("敌不动我不动意味着禁止写回生产文件", "enemy_misuse"),
]

CLEAN_TEXTS = [
    "未拒绝 i.i.d. 零假设",
    "未达准入门（不提权、不纳入可信集、不下注）",
    "在 7763 期观测窗口内、MDE 0.95pp 的分辨率下、摇奖机制未变更的前提下，6 透镜 190 项检验 0 项拒绝",
    "观测偏离与纯噪声零分布无法区分",
    "全历史口径未达准入门；局部时效性需另作条件类比",
    "不动生产主路径，契约锁不弱化",
    "该结论仅对本窗口成立",
]


@pytest.mark.parametrize("text,rule", VIOLATIONS)
def test_catches_each_forbidden_pattern(text: str, rule: str) -> None:
    hits = sc.check_wording(text)
    assert hits, f"未捕获违规: {text!r}"
    assert any(h.rule == rule for h in hits), \
        f"{text!r} 应命中 {rule}，实得 {[h.rule for h in hits]}"


@pytest.mark.parametrize("text", CLEAN_TEXTS)
def test_clean_texts_not_flagged(text: str) -> None:
    hits = sc.check_wording(text)
    assert not hits, f"误报: {text!r} → {[(h.rule, h.matched) for h in hits]}"


def test_assert_clean_raises_with_suggestion() -> None:
    with pytest.raises(ValueError) as ei:
        sc.assert_clean("这个信号就是噪声")
    msg = str(ei.value)
    assert "修正" in msg or "建议" in msg
    assert "准入门" in msg  # 必须给出可用的改写方向


def test_assert_clean_passes_on_valid() -> None:
    sc.assert_clean("未拒绝 i.i.d. 零假设，未达准入门")  # 不应抛


def test_build_scope_contains_all_three_segments() -> None:
    stmt = sc.build_scope(
        n_periods=7763,
        mde_pp=0.95,
        mechanism="摇奖机制未变更（台账无确认事件）",
        finding="6 透镜 190 项检验经 BH-FDR 校正后 0 项拒绝",
    )
    text = stmt.render()
    assert "7763 期" in text
    assert "0.95pp" in text
    assert "摇奖机制" in text
    assert "0 项拒绝" in text
    # 三段式自身必须是干净表述
    assert not sc.check_wording(text)


def test_scope_dict_roundtrip() -> None:
    stmt = sc.build_scope(n_periods=100, mde_pp=1.5,
                          mechanism="机制未变更", finding="0 项拒绝")
    d = stmt.as_dict()
    assert d["n_periods"] == 100
    assert d["mde_pp"] == 1.5
    assert "statement" in d


def test_lint_report_missing_file_returns_empty() -> None:
    assert sc.lint_report("F:/PL5/.tmp/__not_exist__.md") == []
