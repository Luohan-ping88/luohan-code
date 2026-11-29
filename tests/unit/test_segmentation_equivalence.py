"""回归锁：分片等价性审计。

防的核心回归（都是 2026-10-30 实际踩过的坑）：
1. **自指分片必须被拒绝** —— 用「5 位和值」做分片会得到 15 项全过 FDR 的假发现。
2. **leave_one_out 必须真的排除被检验位**。
3. **equivalence 必须固定分片大小** —— 可变 k 会让极值统计量膨胀出假结论。
4. **equivalence 每段必须与全局比较** —— 曾误写成各段自比，导致偏离恒为 0。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.core.analysis import segmentation_equivalence as seg

POSITIONS = seg.POSITIONS


def _toy_df(n: int = 2000, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    data = {p: rng.integers(0, 10, n) for p in POSITIONS}
    return pd.DataFrame(data)


def test_leave_one_out_excludes_target_position() -> None:
    """⛔ LOO 和值/奇偶计数不得包含被检验位本身。"""
    df = pd.DataFrame({
        "wan": [1, 2, 3, 4],
        "qian": [5, 5, 5, 5],
        "bai": [0, 0, 0, 0],
        "shi": [0, 0, 0, 0],
        "ge": [0, 0, 0, 0],
    })
    total, odd = seg.leave_one_out(df, "wan")
    # 其余 4 位和 = 5，与 wan 取值无关
    assert list(total) == [5, 5, 5, 5]
    assert list(odd) == [1, 1, 1, 1]  # 只有 5 是奇数

    # 换个被检验位，wan 这时应计入
    total2, _ = seg.leave_one_out(df, "qian")
    assert list(total2) == [1, 2, 3, 4]


def test_self_reference_guard_detects_tautology() -> None:
    """
    ⛔ 核心防回归：用「5 位和值」分片时，guard 必须判定为自指。

    这正是 10-30 会话跑出 15 项假 FDR 拒绝的成因。
    """
    rng = np.random.default_rng(11)
    n = 4000
    wan = rng.integers(0, 10, n)
    # 构造一个强依赖 wan 的标签（模拟「和值」含被检验位）
    self_ref_labels = (wan > 4).astype(int)

    guard = seg.self_reference_guard(wan, self_ref_labels)
    assert guard["self_referential"] is True
    assert guard["purity"] > 0.95

    # 而 LOO 标签不该被判自指
    df = pd.DataFrame({p: rng.integers(0, 10, n) for p in POSITIONS})
    df["wan"] = wan
    total, odd = seg.leave_one_out(df, "wan")
    lab = np.digitize(total, [10, 15, 20, 25, 30])
    guard2 = seg.self_reference_guard(wan, lab)
    assert guard2["self_referential"] is False


def test_scan_intrinsic_api_prevents_self_reference() -> None:
    """
    ⛔ 核心防回归：自指必须靠**API 结构**杜绝，不能靠数据检测。

    自指是「标签构造方式」的属性，不是数据属性 —— 像「5 位和值」这种部分依赖
    （和值 = 被检验位 + 其余位）在数据上 purity 不会接近 1，任何纯度检测都抓不住。
    所以 scan_intrinsic 的签名里**不能有** loo_sum / loo_odd 这类外部标签参数，
    必须由内部 leave_one_out() 构造。
    """
    import inspect

    sig = inspect.signature(seg.scan_intrinsic)
    params = set(sig.parameters)
    assert "df" in params and "pos" in params
    assert "loo_sum" not in params, "签名不得接受外部 sum 标签（会重新打开自指通道）"
    assert "loo_odd" not in params, "签名不得接受外部 odd 标签"


def test_scan_intrinsic_runs_and_uses_loo() -> None:
    rng = np.random.default_rng(3)
    n = 3000
    df = pd.DataFrame({p: rng.integers(0, 10, n) for p in POSITIONS})
    values = df["wan"].to_numpy().astype(int)
    prev = np.concatenate([[np.nan], values[:-1]])

    out = seg.scan_intrinsic(df, "wan", values, prev)
    schemes = {t["scheme"] for t in out}
    assert "loo_sum_bucket" in schemes
    assert "lag1_condition" in schemes

    # LOO 与全位和值必须闭合（实现被改错时这里会崩）
    loo_sum, _ = seg.leave_one_out(df, "wan")
    full = df[list(POSITIONS)].sum(axis=1).to_numpy()
    assert np.array_equal(loo_sum + values, full)


def test_self_reference_guard_only_detects_full_dependence() -> None:
    """
    记录 guard 的能力边界（诚实标注局限，防止后人误以为它能防住自指）。
    """
    rng = np.random.default_rng(11)
    n = 4000
    wan = rng.integers(0, 10, n)

    # 完全依赖：能检出
    full_dep = (wan > 4).astype(int)
    assert seg.self_reference_guard(wan, full_dep)["self_referential"] is True

    # 部分依赖（模拟「5 位和值」）：**检不出** —— 这就是为什么必须靠 API 结构
    others = rng.integers(0, 10, n)
    partial = wan + others
    guard = seg.self_reference_guard(wan, partial)
    assert guard["self_referential"] is False, (
        "若此处变 True，说明阈值改了，请同步更新本注释与文档"
    )


def test_equivalence_fixed_seg_size_and_global_comparison() -> None:
    """
    ⛔ 两个必须防的点：
    (a) seg_size 太小要拒绝（极值统计量膨胀）
    (b) 每段必须与全局比较 —— 若误写成各段自比，ratio 会恒为 0 或异常小
    """
    rng = np.random.default_rng(5)
    v = rng.integers(0, 10, 6000)

    with pytest.raises(ValueError):
        seg.equivalence(v, seg_size=100)  # 太小
    with pytest.raises(ValueError):
        seg.equivalence(v, seg_size=3000)  # 6000/3000=2 段，不足 3

    res = seg.equivalence(v, seg_size=1000, reps=80)
    assert res["n_segments"] == 6
    # 均匀随机数据下，观测最大偏离应与零分布同量级
    assert 0.5 < res["ratio_obs_over_null_median"] < 2.0
    assert res["D_obs_max_pp"] > 0.0  # 若误写成自比会是 0
    assert res["verdict"] in ("无结构证据", "边界内", "待追")


def test_equivalence_no_verdict_style_negation() -> None:
    """⛔ 不得产出否决型裁定（「是噪声」「不可预测」这类）。"""
    rng = np.random.default_rng(9)
    v = rng.integers(0, 10, 4000)
    res = seg.equivalence(v, seg_size=1000, reps=50)
    assert res["verdict"] in ("无结构证据", "边界内", "待追")
    assert "噪声" not in res["verdict"]
    assert "不可预测" not in res["verdict"]


def test_g_test_rejects_strong_imbalance() -> None:
    """功效检查：明显偏斜必须被检出，否则说明检验实现错了。"""
    rng = np.random.default_rng(1)
    a = rng.integers(0, 10, 2000)
    b = np.zeros(2000, dtype=int)  # 全部是 0
    res = seg.g_test(seg.contingency(np.concatenate([a, b]),
                                     np.repeat([0, 1], 2000)))
    assert res["valid"] is True
    assert res["p"] < 1e-10


def test_bh_fdr_monotone() -> None:
    rejected = seg.bh_fdr([0.001, 0.01, 0.5, 0.9], q=0.05)
    assert rejected[0] is True
    assert rejected[3] is False


def test_time_labels_cover_all() -> None:
    lab = seg.time_labels(1000, 7)
    assert len(lab) == 1000
    assert lab.min() == 0
    assert lab.max() == 6
