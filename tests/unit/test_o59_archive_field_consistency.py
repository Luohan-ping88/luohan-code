# -*- coding: utf-8 -*-
"""O-59（2026-10-10 登记 → 2026-10-11 取证关闭）归档台账双字段一致性**结构性回归锁**。

背景：
    复检判据要求「top_k ≡ argsort(-fused_probs)[:8]」且
    「probabilities ≡ round(fused_probs[top_k], 4)（容差 1.5e-4，O-51 舍入 tie）」。
    但台账 196 条里 135 条**没有** fused_probs —— 经 10-11 取证：

      * 120 条 source=backfill_walkforward：回填补录，天然无该字段（非缺陷）
      *  15 条 source=email（期号 2026191–2026207）：早于该字段引入（非缺陷）
      * 2026208–2026221（14 期）：fused_probs 是**空 list**（字段已引入但 predict()
        未返回）—— 注意与「字段缺失」是两回事，判非空须 len>0
      * **2026222 / 2026223：双字段五位置 10/10 全差 max 2.70e-2 / 2.50e-2**
        根因是**归一化口径切换**（实测 ΣP：2026223 五位置均 =1.0000，2026225 起
        ≈0.83–0.87），不是舍入；scripts/prediction_archive.py:168 的注释亦记录
        「2026222 前后曾落盘 top3」的口径不一致历史
      * 2026225 起（含当期 2026270）残差 **≤1.0e-4**，其中 **10 期为 1.0e-4**
        （2026226/2026239/2026241-244/2026252/2026256/**2026267/2026268**）

    ⇒ O-59 定性为**已闭环的历史遗留，非活缺陷**，本轮关闭。

    ⚠️ 复检口径修正（2026-10-11）：**maxdiff==0 不是正确硬门**。
    probabilities 由原始浮点 round 4 位、fused_probs 先 round 6 位，复检恒等式对
    已舍到 6 位的值再舍 4 位，在第五位恰为 5 的边界必然掉 1 个末位 ⇒
    **构造性下限 1e-4**（与 2026222/2026223 的 1e-2 级真失配差两个数量级）。
    因此本锁用 1.5e-4 容差（O-51），并以「失配集 ⊆ 豁免集」兜底，
    不追求 maxdiff==0。
    【C-3 已修补】scripts/prediction_archive.py 改为双次舍入
    （probabilities=round(round(x,5),4)、fused_probs=round(x,5)），
    自本期起恒等式残差应为 **0**，且边界触发概率降至 1/10。
    但「一致性判据只适用当期 + 有 fused_probs 条目」（O-59 口径）目前只写在提示词里，
    没有机器可执行的守卫 —— 一旦将来再出现 2026222 类错配，只能靠人肉复检发现。

本锁的作用：
    把「自 CONSISTENT_FROM_PERIOD 起，凡有 fused_probs 的台账条目必须自洽」
    变成每轮 CI 可回归的断言。**期望全部由台账结构推导，不硬编码逐期数值。**

防腐烂三条守卫（O-53 教训：断言行为而非实现文本）：
    1) 豁免期号必须真实存在于台账（否则豁免条目失效 → 锁空转）
    2) 台账最大期号（当期）必须自洽 —— 防止「只查历史不查当期」
    3) 超容差的期号集合 ⊆ 豁免集合 —— 任何**新**失配必然使本锁失败
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

# ── 常量（全部带来源说明，禁凭空写死） ──────────────────────────────
# 最后一个已知双字段失配期号是 2026223（10-11 实测 max|Δ|=2.70e-2）。
# 因此「自 2026224 起」视为一致性基线生效区间。
CONSISTENT_FROM_PERIOD = 2026224

# 逐条登记豁免（理由必填，禁止批量豁免）：
EXEMPT_PERIODS = {
    "2026222": "历史血缘失配：probabilities 与 fused_probs 来自不同批次，五位置全差 max 2.56e-2（10-11 实测，O-59 取证）",
    "2026223": "历史血缘失配：同上，五位置全差 max 2.43e-2（10-11 实测，O-59 取证）",
}

# O-51：probabilities 是 round(...,4) 的舍入结果，浮点 tie 可略超 1e-4
ROUND_TOL = 1.5e-4

# [O-130 · 2026-11-02] 并列容差：fused_probs 出现**精确并列**时（实测 2026285/shi
# 末两位同为 0.08751，Δ=0.000e+00），top_k 内部顺序由排序实现的稳定次序决定，
# 「并列位互换」不是缺陷（复检 §2 明文）。故判据从「逐位列表相等」放宽为三条并列容差：
#   ① 集合相同（Top-8 成员必须一致）
#   ② 按 fused 概率非增（容差 TIE_EPS，仅容纳并列/浮点噪声）
#   ③ 界外最大 ≤ 界内最小 + TIE_EPS（并列不得让界外号挤进 Top-8）
# 三条并行 ⇒ 既容纳真并列，又不放过真逆序（见 test_6 正向断言）。
TIE_EPS = 1e-9

ARCHIVE_PATH = Path(__file__).resolve().parents[2] / "data" / "archive" / "prediction_archive.json"


@pytest.fixture(scope="module")
def archive() -> dict:
    if not ARCHIVE_PATH.is_file():
        pytest.skip("生产台账不存在：%s" % ARCHIVE_PATH)
    with ARCHIVE_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def _in_scope(archive: dict) -> dict:
    """一致性基线生效区间内的条目（期号 >= CONSISTENT_FROM_PERIOD）。"""
    return {
        k: v
        for k, v in archive.items()
        if k.isdigit() and int(k) >= CONSISTENT_FROM_PERIOD
    }


def _positions(entry: dict) -> dict:
    return (entry or {}).get("predictions") or {}


def _has_fused(entry: dict) -> bool:
    for x in _positions(entry).values():
        if not isinstance(x, dict) or not x.get("fused_probs"):
            return False
    return bool(_positions(entry))


def test_1_baseline_range_entries_all_carry_fused(archive):
    """守卫主断言：基线区间内**每条**都必须带非空 fused_probs。

    2026208–2026221 的空壳 fused_probs=[] 正是这类缺陷，不得复现。
    """
    scope = _in_scope(archive)
    assert scope, "基线区间内没有任何台账条目（台账结构异常）"
    missing = sorted(k for k, v in scope.items() if not _has_fused(v))
    assert not missing, (
        "基线区间(>=%d) 存在 fused_probs 缺失/为空的条目 %s —— 与 2026208–2026221 "
        "空壳字段同类缺陷" % (CONSISTENT_FROM_PERIOD, missing[:10])
    )


def _tie_tolerant_ok(fp: np.ndarray, tk: list) -> bool:
    """[O-130] 并列容差版 top-8 合法性判据（替代逐位列表相等）。

    返回 True ⇔ tk 是 fp 的一个合法 Top-8 选择（允许精确并列内部任意次序）。
    """
    if len(tk) != 8 or len(set(tk)) != 8:
        return False
    want = [int(v) for v in np.argsort(-fp)[:8]]
    if set(tk) != set(want):  # ① 成员集合必须一致
        return False
    if min(fp[tk[i]] - fp[tk[i + 1]] for i in range(7)) < -TIE_EPS:  # ② 非增
        return False
    outside = [j for j in range(len(fp)) if j not in set(tk)]
    if outside and max(fp[j] for j in outside) - min(fp[j] for j in tk) > TIE_EPS:  # ③ 边界
        return False
    return True


def test_2_topk_equals_argsort_of_fused(archive):
    """top_k ≡ argsort(-fused_probs)[:8]，逐位逐期（并列容差，见 TIE_EPS 说明）。"""
    bad = []
    for period, entry in sorted(_in_scope(archive).items()):
        if period in EXEMPT_PERIODS or not _has_fused(entry):
            continue
        for pos, x in sorted(_positions(entry).items()):
            fp = np.asarray(x["fused_probs"], dtype=float)
            tk = [int(v) for v in x.get("top_k", [])]
            if not _tie_tolerant_ok(fp, tk):
                bad.append((period, pos, tk, [int(v) for v in np.argsort(-fp)[:8]]))
    assert not bad, "top_k 非法的条目（非并列能解释）: %s" % bad[:6]


def test_3_probabilities_equals_rounded_fused(archive):
    """probabilities ≡ round(fused_probs[top_k], 4)，容差 1.5e-4（O-51）。"""
    bad = []
    for period, entry in sorted(_in_scope(archive).items()):
        if period in EXEMPT_PERIODS or not _has_fused(entry):
            continue
        for pos, x in sorted(_positions(entry).items()):
            fp = np.asarray(x["fused_probs"], dtype=float)
            tk = [int(v) for v in x.get("top_k", [])]
            pb = np.asarray(x.get("probabilities") or [], dtype=float)
            if pb.size != len(tk) or not tk:
                bad.append((period, pos, "len", len(pb), len(tk)))
                continue
            diff = float(np.max(np.abs(pb - np.round(fp[tk], 4))))
            if diff > ROUND_TOL:
                bad.append((period, pos, round(diff, 6)))
    assert not bad, (
        "probabilities ≠ round(fused_probs[top_k],4)（>%.1e）的条目: %s"
        % (ROUND_TOL, bad[:6])
    )


def test_4_current_period_is_self_consistent(archive):
    """防腐烂守卫 A：台账**当期**（最大期号）必须自洽 —— 防止只查历史不查当期。"""
    if not archive:
        pytest.skip("台账为空")
    latest = max(archive, key=lambda k: int(k) if k.isdigit() else -1)
    entry = archive[latest]
    assert _has_fused(entry), "当期 %s 缺少 fused_probs" % latest
    for pos, x in sorted(_positions(entry).items()):
        fp = np.asarray(x["fused_probs"], dtype=float)
        tk = [int(v) for v in x["top_k"]]
        pb = np.asarray(x["probabilities"], dtype=float)
        assert _tie_tolerant_ok(fp, tk), (
            "当期 %s/%s top_k 与 fused_probs 不一致（并列容差外）" % (latest, pos)
        )
        assert float(np.max(np.abs(pb - np.round(fp[tk], 4)))) <= ROUND_TOL, (
            "当期 %s/%s probabilities 与 fused_probs 不一致" % (latest, pos)
        )


def test_5_exemptions_are_live_and_minimal(archive):
    """防腐烂守卫 B/C：豁免条目必须真实存在且为**唯一**的失配来源。

    B) 豁免期号若已不在台账（被清理/重建），豁免就失效 → 锁空转，必须失败。
    C) 反向重算全区间（含豁免期内）失配集合，断言其 **⊆ 豁免集合**：
       任何新失配都会让本断言失败，从而无法靠「加豁免」静默放过。
    """
    absent = sorted(p for p in EXEMPT_PERIODS if p not in archive)
    assert not absent, (
        "豁免期号 %s 已不在台账 —— 豁免失效（锁空转），请复核 O-59 取证结论"
        % absent
    )

    mismatched = set()
    for period, entry in archive.items():
        if not period.isdigit() or not _has_fused(entry):
            continue
        for pos, x in _positions(entry).items():
            fp = np.asarray(x["fused_probs"], dtype=float)
            tk = [int(v) for v in x.get("top_k", [])]
            pb = np.asarray(x.get("probabilities") or [], dtype=float)
            if pb.size != len(tk) or not tk:
                mismatched.add(period)
                continue
            if float(np.max(np.abs(pb - np.round(fp[tk], 4)))) > ROUND_TOL:
                mismatched.add(period)
                break
    unexpected = sorted(mismatched - set(EXEMPT_PERIODS))
    assert not unexpected, (
        "出现未登记的双字段失配期号 %s —— 属新缺陷，须取证后**逐条**登记豁免或修复，"
        "不得批量放过" % unexpected[:10]
    )


def test_6_tie_tolerance_must_not_swallow_real_inversion():
    """[O-130] 正向断言：放宽并列后，判据**仍必须**抓住真逆序/真漏号。

    防止把 O-130 修成「什么都放过」（O-124 教训：放宽必配反向/正向用例）。
    """
    # ① 精确并列互换（2026285/shi 实测形态）⇒ 合法
    fp_tie = np.array([0.09, 0.08751, 0.05, 0.08751, 0.10, 0.095, 0.093, 0.092, 0.091, 0.04])
    assert _tie_tolerant_ok(fp_tie, [4, 5, 6, 7, 8, 0, 3, 1])
    assert _tie_tolerant_ok(fp_tie, [4, 5, 6, 7, 8, 0, 1, 3])

    # ② 真逆序（第 8 位概率反而低于第 9 位）⇒ 必须判失败
    fp_inv = np.array([0.20, 0.19, 0.18, 0.17, 0.16, 0.15, 0.14, 0.05, 0.13, 0.12])
    assert not _tie_tolerant_ok(fp_inv, [0, 1, 2, 3, 4, 5, 6, 7])

    # ③ 界外号挤进 Top-8（漏掉真正第 8 高的号）⇒ 必须判失败
    fp_miss = np.array([0.20, 0.19, 0.18, 0.17, 0.16, 0.15, 0.14, 0.13, 0.12, 0.11])
    assert not _tie_tolerant_ok(fp_miss, [0, 1, 2, 3, 4, 5, 6, 9])
