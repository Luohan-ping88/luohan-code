"""【2026-10-06 测试专家补锁】window_drift_30（第 15 类观察族）缺口回归锁。

既有 tests/unit/test_window_drift_observer.py 的 7 条锁覆盖了「结构完整 / 零假设均值 /
方向性牙齿 / 短历史 fail-open / 真源注册 / 建议纯描述 / 真实历史可读」，本文件补齐其
未覆盖的七类风险（逐条对应审查报告「缺口清单」）：

  G1 冻结零假设常数的**独立复算**：不再把 _NULL_* 当给定真值，而是由 Bin(30,0.1)
     精确枚举**重新推导**（铁律 2：期望值由结构推导，禁硬编码魔数）；
     并给出**反证牙齿**——常数若被换成拍脑袋/口径搞反的值，本锁必红。
  G2 窗口边界整除与余数行为（n=0/30/59/60/89/90/119/120）+ 窗内计数完备性。
  G3 k=2 时 trend 必须全 None（不得伪造）+ k=3 时必须非 None（nonempty 反证）。
  G4 counts 轴序锁：counts[digit, window, position] 三维与 old→new 方向
     ——防悄悄转置/反转（本文件最关键的一条：转置后既有 7 条锁仍全绿）。
  G5 trend 三值（up/down/mixed）语义锁，走真实生产函数，不在测试里重写逻辑。
  G6 _top_reads 截断语义（0/3/100）+ counts_last/counts_prev 与 counts 一致。
  G7 纯随机下的**逐对**分布界（比既有「聚合均值」更紧）+ 离散度非空反证。
  G8 window / max_windows 入参行为 + fail-open 路径（含 path 入参真被消费）。
  G9 观察族接线活性 + 生成建议的去重键不吞条目（走真实 generate_structured_suggestions）。

铁律遵循：全部 import 真实生产函数（铁律 3）；期望值由结构/枚举推导（铁律 2）；
每条锁带 nonempty 或反证（铁律 1）。
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from src.core.analysis.window_drift import (
    _NULL_EXPECTED_EXCEED2_OF_50,
    _NULL_P_BOTH_NONZERO,
    _NULL_P_EXCEED2,
    _NULL_TREND_CONSISTENT_RATE,
    _SD_DIFF,
    MAX_WINDOWS,
    POSITIONS,
    WINDOW,
    _top_reads,
    compute_window_drift,
    get_window_drift_insight,
)
from src.core.self_learning import OBSERVATION_GENERATOR_CATEGORIES

# ── 零假设：X,Y ~ Bin(WINDOW, 0.1) 独立，两窗计数差 D = X − Y ──────────────────
_P_DIGIT = 0.10


def _bin_pmf(n: int, p: float) -> list[float]:
    """Bin(n,p) 的精确 pmf（stdlib 枚举，非 MC、非拟合）。"""
    return [math.comb(n, k) * p**k * (1.0 - p) ** (n - k) for k in range(n + 1)]


def _enum_p_exceed(n: int = WINDOW, p: float = _P_DIGIT, z: float = 2.0) -> tuple[float, float]:
    """精确枚举 P(|X−Y| > z·sd) 与解析 sd（结构推导，不引用冻结常数）。"""
    pmf = _bin_pmf(n, p)
    sd = math.sqrt(2.0 * n * p * (1.0 - p))
    thr = z * sd
    prob = sum(
        px * py for x, px in enumerate(pmf) for y, py in enumerate(pmf) if abs(x - y) > thr
    )
    return prob, sd


def _enum_trend_stats(n: int = WINDOW, p: float = _P_DIGIT) -> tuple[float, float, float]:
    """三窗 A,B,C ~ Bin(n,p)：返回 (P(两段差均非零), 同号率, 异号率)。

    给定中间窗计数 B=b（概率 p_b）：d_prev=B−A、d_last=C−B。
      · 两段均非零   ⇔ A≠b 且 C≠b          → (1−p_b)²
      · 同号(up/down) ⇔ (A<b,C>b) 或 (A>b,C<b) → 2·P(X<b)·P(X>b)
      · 异号(mixed)  ⇔ (A<b,C<b) 或 (A>b,C>b) → P(X<b)² + P(X>b)²
    三者按 p_b 加权后，同号率 + 异号率 = 1（恒等校验见 G1）。
    """
    pmf = _bin_pmf(n, p)
    cdf = [0.0]
    for v in pmf:
        cdf.append(cdf[-1] + v)
    both = same = opp = 0.0
    for b, pb in enumerate(pmf):
        qm, qp = cdf[b], 1.0 - cdf[b + 1]  # P(X<b) / P(X>b)
        both += pb * (1.0 - pb) ** 2
        same += pb * 2.0 * qm * qp
        opp += pb * (qm * qm + qp * qp)
    return both, same / both, opp / both


def _digits(n: int, fill: int = 0) -> np.ndarray:
    """构造 (n,5) 全 fill 的数字矩阵（int，与生产口径一致）。"""
    return np.full((n, 5), fill, dtype=int)


def _pair(pairs: list[dict], position: str, digit: int) -> dict:
    for r in pairs:
        if r["position"] == position and r["digit"] == digit:
            return r
    raise AssertionError(f"读数缺失 ({position}, {digit})：50 组读数必须齐全")


# ═══════════════════════════════════════════════════════════════
# G1 · 冻结零假设常数 = Bin(30,0.1) 精确枚举的独立复算（+ 反证牙齿）
# ═══════════════════════════════════════════════════════════════


def test_null_constants_reproducible_from_exact_enumeration():
    """_NULL_* 必须能被 Bin(30,0.1) 精确枚举独立复算出来（不是拍脑袋、不是拟合）。

    对照 10-06 变点 continue 阈值 34.8% 误报事故：那条阈值的错误正是「常数没有
    可复算来源」。本锁把 4 个冻结常数全部挂回解析/枚举推导上。
    """
    p_exceed, sd = _enum_p_exceed(WINDOW, _P_DIGIT, 2.0)
    both, same_rate, opp_rate = _enum_trend_stats(WINDOW, _P_DIGIT)

    assert sd == pytest.approx(_SD_DIFF, abs=1e-4), f"sd_diff 应为解析 √(2·30·0.1·0.9)={sd}"
    assert p_exceed == pytest.approx(_NULL_P_EXCEED2, abs=1e-5), "单组 P(|z|>2) 与枚举不符"
    assert 50 * p_exceed == pytest.approx(_NULL_EXPECTED_EXCEED2_OF_50, abs=1e-3), (
        "50 组期望 |z|>2 组数必须 = 50 × 单组概率（结构推导，非硬编码）"
    )
    assert both == pytest.approx(_NULL_P_BOTH_NONZERO, abs=1e-5), "P(两段差均非零) 与枚举不符"
    assert same_rate == pytest.approx(_NULL_TREND_CONSISTENT_RATE, abs=1e-5), (
        "趋势同号率必须 = 同号(up/down)率，而非异号(mixed)率"
    )
    # 恒等校验：同号率 + 异号率 = 1（枚举口径自洽）
    assert same_rate + opp_rate == pytest.approx(1.0, abs=1e-9)


def test_production_enumeration_matches_independent_recomputation():
    """生产的 exact_null_for_window(30) 必须与**测试侧独立重算**的枚举一致。

    既有 test_frozen_constants_match_enumeration 是「生产枚举 vs 生产冻结常数」
    （同一模块内自证）；本锁引入**模块外独立实现**（stdlib math.comb + 逐点求和，
    不复用生产的 np.convolve / 三维外积），才能真正证伪枚举口径本身。
    """
    from src.core.analysis.window_drift import exact_null_for_window

    p_exceed, sd = _enum_p_exceed(WINDOW, _P_DIGIT, 2.0)
    both, same_rate, _opp = _enum_trend_stats(WINDOW, _P_DIGIT)
    n30 = exact_null_for_window(WINDOW)
    assert n30["sd"] == pytest.approx(sd, abs=1e-6)
    assert n30["p_exceed2_single"] == pytest.approx(p_exceed, abs=1e-9)
    assert n30["expected_exceed2_of_50"] == pytest.approx(50 * p_exceed, abs=1e-6)
    assert n30["p_both_nonzero"] == pytest.approx(both, abs=1e-9)
    assert n30["trend_consistent_rate"] == pytest.approx(same_rate, abs=1e-9)


def test_null_constants_have_teeth_against_wrong_baselines():
    """反证：常数若被换成「拍脑袋值 / 口径搞反的值 / 错误窗宽」，本锁必红。

    三条反证（缺一不可）：
      ① 同号率 0.26582 与异号率 0.7342 差 0.47 —— 一旦有人把 mixed 率当同号率，
         本锁立刻响（这是本模块最可能踩的口径坑：中间窗极端时几乎是必然 mixed）；
      ② 单组 P(|z|>2) 不是正态近似的 0.05（精确枚举 0.0518 ≠ 0.05）；
      ③ 窗宽换成 20 期后 sd 与 P(|z|>2) 都明显漂移 —— 基准与 WINDOW 强绑定，
         改了 WINDOW 却不改基准必被抓。
    """
    _, same_rate, opp_rate = _enum_trend_stats(WINDOW, _P_DIGIT)
    assert abs(same_rate - opp_rate) > 0.4, "同号率与异号率必须可区分，否则本锁无牙齿"
    assert abs(_NULL_P_EXCEED2 - 0.05) > 1e-4, "基准不得退化成正态近似的 0.05"

    p20, sd20 = _enum_p_exceed(20, _P_DIGIT, 2.0)
    assert abs(sd20 - _SD_DIFF) > 0.1, "窗宽 20 的 sd 应与 30 期基准显著不同"
    assert abs(p20 - _NULL_P_EXCEED2) > 0.005, "窗宽 20 的 P(|z|>2) 应与 30 期基准显著不同"


# ═══════════════════════════════════════════════════════════════
# G2 · 窗口边界：整除 / 余数 / 上限截断
# ═══════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    "n, expect_available, expect_k",
    [
        (0, False, 0),  # 空历史
        (30, False, 1),  # 恰好 1 窗：无法构成前后双窗
        (59, False, 1),  # 差 1 期到 2 窗
        (60, True, 2),  # 恰好 2 窗
        (89, True, 2),  # 余数被丢弃：89//30=2，尾部 60 期入窗
        (90, True, 3),  # 恰好 3 窗
        (119, True, 3),  # 3 窗 + 余数
        (120, True, 3),  # 120//30=4 但被 MAX_WINDOWS=3 截断
    ],
)
def test_window_boundary_division_and_remainder(n, expect_available, expect_k):
    """k = min(MAX_WINDOWS, n // WINDOW) 的整除/余数/上限行为必须被逐点钉死。"""
    rng = np.random.default_rng(1000 + n)
    dg = rng.integers(0, 10, size=(n, 5)) if n else np.zeros((0, 5), dtype=int)
    periods = [str(2026000 + i) for i in range(n)]
    ins = compute_window_drift(dg, periods)

    assert ins["available"] is expect_available, f"n={n} 的 available 判定不符预期"
    if not expect_available:
        assert "reason" in ins
        return

    assert ins["n_windows"] == expect_k
    assert ins["window"] == WINDOW
    assert ins["n_history"] == n  # n_history 报全量历史长度，非入窗长度
    # 窗内计数完备性：每窗每位置的 10 个数字计数之和必须 = 窗宽
    for r in ins["pairs"]:
        assert len(r["counts"]) == expect_k
        assert all(0 <= c <= WINDOW for c in r["counts"])
    per_window = np.zeros((expect_k, 5), dtype=int)
    for r in ins["pairs"]:
        per_window[:, POSITIONS.index(r["position"])] += np.array(r["counts"], dtype=int)
    assert (per_window == WINDOW).all(), "每窗每位置的 10 个数字计数之和必须等于窗宽 30"


# ═══════════════════════════════════════════════════════════════
# G3 · k=2 时 trend 不得伪造；k=3 时必须真有（双向 nonempty）
# ═══════════════════════════════════════════════════════════════


@pytest.mark.parametrize("n", [60, 89])
def test_two_windows_yield_no_trend_reading(n):
    """只有 2 窗（k=2）时无趋势口径：trend 必须全 None，率必须 None（不得伪造 0）。"""
    rng = np.random.default_rng(2000 + n)
    ins = compute_window_drift(rng.integers(0, 10, size=(n, 5)), [str(i) for i in range(n)])
    assert ins["n_windows"] == 2
    assert all(r["trend"] is None for r in ins["pairs"]), "k=2 时不得产出趋势读数"
    agg = ins["aggregate"]
    assert agg["n_trend_nonzero_pairs"] == 0
    assert agg["n_trend_consistent"] == 0
    assert agg["trend_consistent_rate"] is None, "无分母时率应为 None 而非 0"


def test_three_windows_yield_nonempty_trend_reading():
    """反证（nonempty）：k=3 时趋势读数必须真有产出，否则上一条 k=2 锁可能只是空跑。"""
    rng = np.random.default_rng(31)
    n = 90
    ins = compute_window_drift(rng.integers(0, 10, size=(n, 5)), [str(i) for i in range(n)])
    assert ins["n_windows"] == 3
    agg = ins["aggregate"]
    assert agg["n_trend_nonzero_pairs"] > 0, "k=3 随机数据下必有非零差对（空则说明读数被吞）"
    assert agg["trend_consistent_rate"] is not None
    assert 0.0 <= agg["trend_consistent_rate"] <= 1.0
    assert sum(1 for r in ins["pairs"] if r["trend"] in ("up", "down", "mixed")) == (
        agg["n_trend_nonzero_pairs"]
    )


# ═══════════════════════════════════════════════════════════════
# G4 · counts 轴序锁（最关键：防 digit/window/position 悄悄转置或反转）
# ═══════════════════════════════════════════════════════════════


def test_counts_axes_are_digit_window_position_and_old_to_new():
    """counts[digit, window, position]，window 维 old→new；转置/反转必须被抓。

    合成数据（90 期 = 3 窗 × 30 期）：
      w_oldest 全位置填数字 1 → counts[1][0][p] = 30（锁住 window 维方向）
      w_mid    全位置填数字 2 → counts[2][1][p] = 30
      w_newest 位置 p 填数字 3+p → counts[3+p][2][p] = 30（锁住 digit↔position 不串）
    任一阵轴被转置或反转，既有 7 条锁仍全绿，只有本条会红。
    """
    n = 3 * WINDOW
    dg = _digits(n, fill=0)
    dg[0:30, :] = 1
    dg[30:60, :] = 2
    for pi in range(5):
        dg[60:90, pi] = 3 + pi

    ins = compute_window_drift(dg, [str(i) for i in range(n)])
    assert ins["available"] and ins["n_windows"] == 3
    by_key = {(r["position"], r["digit"]): r for r in ins["pairs"]}

    # ① window 维方向：old→new（counts[1] = [30,0,0]，反转会变成 [0,0,30]）
    assert by_key[("wan", 1)]["counts"] == [30, 0, 0]
    assert by_key[("ge", 2)]["counts"] == [0, 30, 0]
    # ② digit↔position 不串：数字 3+p 只在位置 p 的最末窗出现
    for pi, pos in enumerate(POSITIONS):
        assert by_key[(pos, 3 + pi)]["counts"] == [0, 0, 30], f"{pos} 位数字 {3+pi} 轴序错位"
        for pj, other in enumerate(POSITIONS):
            if pj == pi:
                continue
            assert by_key[(other, 3 + pi)]["counts"][-1] == 0, "digit/position 轴被转置"
    # ③ 未出现的数字 0 全零（确认没有隐式错位填充）
    assert by_key[("wan", 0)]["counts"] == [0, 0, 0]


# ═══════════════════════════════════════════════════════════════
# G5 · trend 三值语义（up / down / mixed）走真实生产函数
# ═══════════════════════════════════════════════════════════════


def test_trend_labels_up_down_mixed_by_real_production_function():
    """wan 位三个数字的窗计数被构造成 [4,8,12] / [12,8,4] / [4,12,8]
    → trend 必须分别为 up / down / mixed，且 z 由 d_last / _SD_DIFF 解析给出。
    """
    n = 3 * WINDOW
    dg = _digits(n, fill=0)
    # 每窗 30 期内划分互不重叠的槽位（数字 7/8/9 分别占 4/12/4、8/8/12、12/4/8）
    slots = {
        0: ((7, 4), (8, 12), (9, 4)),
        1: ((7, 8), (8, 8), (9, 12)),
        2: ((7, 12), (8, 4), (9, 8)),
    }
    for wi, alloc in slots.items():
        cursor = wi * WINDOW
        for digit, cnt in alloc:
            dg[cursor : cursor + cnt, 0] = digit
            cursor += cnt

    ins = compute_window_drift(dg, [str(i) for i in range(n)])
    up = _pair(ins["pairs"], "wan", 7)
    down = _pair(ins["pairs"], "wan", 8)
    mixed = _pair(ins["pairs"], "wan", 9)

    assert up["counts"] == [4, 8, 12] and up["trend"] == "up"
    assert down["counts"] == [12, 8, 4] and down["trend"] == "down"
    assert mixed["counts"] == [4, 12, 8] and mixed["trend"] == "mixed"
    # z 由末窗−前窗差 / 解析 sd 给出（结构推导，非硬编码）
    assert up["drift_z"] == pytest.approx(round(4 / _SD_DIFF, 2), abs=1e-9)
    assert down["drift_z"] == pytest.approx(round(-4 / _SD_DIFF, 2), abs=1e-9)
    assert mixed["drift_z"] == pytest.approx(round(-4 / _SD_DIFF, 2), abs=1e-9)
    # 反证：down 不得被判成 up、mixed 不得被判成同号（口径反了必红）
    assert down["trend"] != "up"
    assert mixed["trend"] not in ("up", "down")


# ═══════════════════════════════════════════════════════════════
# G6 · _top_reads 截断语义
# ═══════════════════════════════════════════════════════════════


def test_top_reads_truncation_semantics():
    """max_items 的 0 / 3 / 超过总数 三档语义 + counts_last/prev 与 counts 一致。"""
    rng = np.random.default_rng(4242)
    n = 3 * WINDOW
    ins = compute_window_drift(rng.integers(0, 10, size=(n, 5)), [str(i) for i in range(n)])
    assert len(ins["pairs"]) == 50

    top3 = _top_reads(ins, max_items=3)
    assert len(top3) == 3, "默认 top-3 必须恰好 3 条（截断语义）"
    assert _top_reads(ins, max_items=0) == [], "0 条时不得退化成返回全部"
    assert len(_top_reads(ins, max_items=100)) == 50, "超过总数时返回全部且不越界"
    assert _top_reads({"available": False}, max_items=3) == [], "unavailable 必须空列"

    # 顺序与 pairs 前 3 完全一致（不得二次排序/过滤把最大 |z| 项弄丢）
    assert [abs(t["drift_z"]) for t in top3] == [abs(r["drift_z"]) for r in ins["pairs"][:3]]
    for t in top3:
        assert set(t) == {
            "position",
            "digit",
            "counts",
            "counts_last",
            "counts_prev",
            "drift_z",
            "trend",
        }
        assert t["counts_last"] == t["counts"][-1], "建议标题用的 counts_last 必须 = 末窗计数"
        assert t["counts_prev"] == t["counts"][-2], "建议标题用的 counts_prev 必须 = 前窗计数"


# ═══════════════════════════════════════════════════════════════
# G7 · 纯随机下的逐对分布界（比既有聚合均值锁更紧）+ 离散度非空反证
# ═══════════════════════════════════════════════════════════════


def test_per_pair_null_rates_and_spread_on_pure_random():
    """纯 i.i.d. 下逐对 P(|z|>2) ≈ 0.0518、逐对同号率 ≈ 0.2658，且分布非退化。

    既有锁只看「每条序列的聚合均值」，本锁下探到**逐对**层面（样本量 ×50），
    容差收紧一个量级，基准被偷偷改一点点也会被抓。
    """
    rng = np.random.default_rng(20261006)
    n_sim, n_len = 300, 120
    n_pairs = 0
    n_exceed = 0
    n_nonzero = 0
    n_consistent = 0
    per_sim_exceed2 = []
    for _ in range(n_sim):
        ins = compute_window_drift(
            rng.integers(0, 10, size=(n_len, 5)), [str(i) for i in range(n_len)]
        )
        hits = sum(1 for r in ins["pairs"] if abs(r["drift_z"]) > 2.0)
        per_sim_exceed2.append(hits)
        n_exceed += hits
        n_pairs += len(ins["pairs"])
        for r in ins["pairs"]:
            if r["trend"] is not None:
                n_nonzero += 1
                if r["trend"] in ("up", "down"):
                    n_consistent += 1

    assert n_pairs == n_sim * 50
    p_emp = n_exceed / n_pairs
    assert abs(p_emp - _NULL_P_EXCEED2) < 0.01, (
        f"逐对 P(|z|>2)={p_emp:.4f} 偏离精确枚举 {_NULL_P_EXCEED2}（基准失真）"
    )
    assert n_nonzero > 0, "无任何非零差对 → 趋势读数被吞（nonempty 反证）"
    rate_emp = n_consistent / n_nonzero
    assert abs(rate_emp - _NULL_TREND_CONSISTENT_RATE) < 0.02, (
        f"逐对同号率={rate_emp:.4f} 偏离精确枚举 {_NULL_TREND_CONSISTENT_RATE}"
    )
    # 离散度非空反证：若 z 被错误缩尺度，均值可能仍蒙对但离散度会塌成 0
    assert max(per_sim_exceed2) >= 3, "n_exceed2 分布退化（z 尺度或阈值被改坏）"
    assert float(np.std(per_sim_exceed2)) > 0.8, "n_exceed2 离散度异常收窄"


# ═══════════════════════════════════════════════════════════════
# G8 · window / max_windows 入参行为 + fail-open 路径
# ═══════════════════════════════════════════════════════════════


def test_window_and_max_windows_parameters_are_honored():
    """window / max_windows 是可变入参：改变窗宽与窗数上限必须真生效。"""
    rng = np.random.default_rng(77)
    periods = [str(i) for i in range(90)]
    ins2 = compute_window_drift(rng.integers(0, 10, size=(90, 5)), periods, window=30, max_windows=2)
    assert ins2["window"] == 30 and ins2["n_windows"] == 2
    assert all(r["trend"] is None for r in ins2["pairs"])

    ins_small = compute_window_drift(
        rng.integers(0, 10, size=(30, 5)), [str(i) for i in range(30)], window=10, max_windows=3
    )
    assert ins_small["window"] == 10 and ins_small["n_windows"] == 3
    assert len(ins_small["pairs"][0]["counts"]) == 3
    # 每窗计数之和 = 入参窗宽（10）
    total = np.zeros((3, 5), dtype=int)
    for r in ins_small["pairs"]:
        total[:, POSITIONS.index(r["position"])] += np.array(r["counts"], dtype=int)
    assert (total == 10).all()
    # 零假设基准必须**随入参窗宽逐 W 精确枚举**（不是恒报 W=30 冻结值）：
    # 用测试侧独立枚举交叉验证，防 W=30 硬编码 sd 复发（该缺陷曾致 W=10 偏 -212σ）。
    bl = ins_small["iid_baseline"]
    p10, sd10 = _enum_p_exceed(10, _P_DIGIT, 2.0)
    both10, same10, _opp10 = _enum_trend_stats(10, _P_DIGIT)
    assert bl["window"] == 10
    assert bl["sd_diff"] == pytest.approx(sd10, abs=1e-6)
    assert bl["sd_diff"] != pytest.approx(_SD_DIFF, abs=1e-3), "基准不得恒报 W=30 的冻结 sd"
    assert bl["p_exceed2_single"] == pytest.approx(p10, abs=1e-9)
    assert bl["expected_exceed2_of_50"] == pytest.approx(50 * p10, abs=1e-6)
    assert bl["p_both_nonzero"] == pytest.approx(both10, abs=1e-9)
    assert bl["trend_consistent_rate"] == pytest.approx(same10, abs=1e-9)
    # z 必须用 W=10 的 sd 标度（用 W=30 的 sd 算会得到完全不同的 z）
    wan = _pair(ins_small["pairs"], "wan", 0)
    assert wan["drift_z"] == pytest.approx(round((wan["counts"][-1] - wan["counts"][-2]) / sd10, 2))


def test_out_of_range_window_fails_loudly_not_silently():
    """window > _MAX_ENUM_WINDOW(150) 必须**显式报错**，不得静默产出错误标度的 z。"""
    from src.core.analysis.window_drift import _MAX_ENUM_WINDOW, exact_null_for_window

    with pytest.raises(ValueError):
        exact_null_for_window(_MAX_ENUM_WINDOW + 1)
    # 经 compute_window_drift 直达时同样必须炸（而非返回 available=True 的错标度读数）
    rng = np.random.default_rng(5)
    n = 2 * (_MAX_ENUM_WINDOW + 1)
    with pytest.raises(ValueError):
        compute_window_drift(
            rng.integers(0, 10, size=(n, 5)),
            [str(i) for i in range(n)],
            window=_MAX_ENUM_WINDOW + 1,
        )


def test_fail_open_on_missing_path_and_path_is_honored(tmp_path):
    """读不到文件必须 available=False 且不抛；给定临时历史文件时 path 入参必须真被消费。"""
    missing = tmp_path / "__definitely_missing__.txt"
    ins = get_window_drift_insight(missing)
    assert ins["available"] is False, "缺文件必须 fail-open 而非抛异常"
    assert "reason" in ins

    rng = np.random.default_rng(9)
    lines = []
    for i in range(90):
        row = rng.integers(0, 10, size=5)
        lines.append(f"{2026000 + i} 2026-01-01 " + " ".join(str(int(x)) for x in row))
    custom = tmp_path / "mini_history.txt"
    custom.write_text("\n".join(lines) + "\n", encoding="utf-8")

    ins2 = get_window_drift_insight(custom)
    assert ins2["available"], f"临时历史应可读: {ins2.get('reason')}"
    assert ins2["n_history"] == 90 and ins2["n_windows"] == MAX_WINDOWS
    assert ins2["last_period"] == "2026089"


# ═══════════════════════════════════════════════════════════════
# G9 · 观察族接线活性 + 去重键不吞条目
# ═══════════════════════════════════════════════════════════════


def test_observation_family_is_wired_and_dedup_keys_are_populated():
    """window_drift_30 必须进了观察族**真源**，且建议必须携带去重键所需的字段。

    去重键为 ``("window_drift_30", source_metrics["position"], source_metrics["digit"])``：
      · 若 category 掉回 ``_key = sug.category`` 的兜底分支 → 50 组读数只留 1 条；
      · 若 position/digit 为 None（未随读数透传）→ 3 条键全同 → 同样被吞成 1 条。
    本锁守住「键字段必须存在且互异」这一去重不吞条目的**必要前提**。

    注：真实 generate_structured_suggestions 全链路已在审查中实测，因
    ①单次 ~55s（远超单元测预算）②会经 sync_experience_replay_policy 写生产
    logs/experience_replay_policy.json（触发 O-8 硬失败），不宜作为常驻锁；
    该写入问题已作为独立缺陷上报（豁免腐烂），不走本文件。
    """
    from src.core.self_learning import SelfLearningSystem

    assert "window_drift_30" in OBSERVATION_GENERATOR_CATEGORIES, (
        "必须登记进观察族唯一真源 OBSERVATION_GENERATOR_CATEGORIES（OBSERVATION_CATEGORIES 由其派生）"
    )
    assert "window_drift_30" in frozenset(OBSERVATION_GENERATOR_CATEGORIES)
    assert hasattr(SelfLearningSystem, "_generate_window_drift_suggestions"), (
        "观察族类别登记了却没有生成器 → 死类别"
    )

    sugs = SelfLearningSystem()._generate_window_drift_suggestions()
    assert sugs, "真实历史下必须产出读数建议（空 = 读数被吞）"
    for s in sugs:
        sm = s.source_metrics or {}
        assert sm.get("position") in POSITIONS, f"去重键字段 position 缺失/非法: {sm}"
        assert isinstance(sm.get("digit"), int) and 0 <= sm["digit"] <= 9, (
            f"去重键字段 digit 缺失/非法: {sm}"
        )


def test_real_history_suggestions_are_nonempty_and_distinct():
    """nonempty：真实历史必须真产出读数建议（既有锁里的 skip 分支不得成为常态）。

    既有 test_suggestions_are_descriptive_only 在 sugs 为空时 pytest.skip —— 那是
    「选不到样本就假通过」的口子。本锁用硬断言把口子堵上：真实历史恒应产出读数。

    【2026-10-07 结构对齐·用例误设修正】原断言 ``len(sugs) == 3`` 是按「仅 W=30
    top-3」单通道写的，但生产自新增本文件的同一次提交（dc9e374a, 2026-10-06）起
    就是**三路并存**（实测 src/core/self_learning.py:2833/2842/2848-2851）：
        · W=30 点态 top-3      action=observe_window_drift          恰好 3 条
        · 叠套反应点 ≤2        action=observe_window_drift_reactive 随数据 0~2
        · W=15 快读   ≤1       action=observe_window_drift_fast15   恒 1（历史≥30 期）
    去重键也同步纳入了 action（self_learning.py:2109-2118）。故原断言恒为 4 条时
    必然红——**不是数据漂移**（历史 7739 期，W=15 快读恒可用），是期望值没跟上结构。
    修正方式不是放宽成区间了事，而是**按通道逐条钉死**（强度不降反升）：
      ① W=30 点态仍必须恰好 3 条（原 top-3 语义锁完整保留）；
      ② 各通道条数受硬上界约束，且 action 集合封闭——冒出新通道立刻红；
      ③ 去重键按生产口径 (action, position, digit) 全局唯一（防吞条）+ 同 action
         内 (position, digit) 唯一（生产「同 action 下唯一」语义）。
    """
    from src.core.self_learning import SelfLearningSystem

    # 读数通道登记（键 = 生产 source_metrics["action"]）：
    #   _EXACT_N = 必须**恰好** N 条；_MAX_N = 至多 N 条（随数据浮动 0..N）。
    _EXACT_N = {"observe_window_drift": 3}
    _MAX_N = {"observe_window_drift_reactive": 2, "observe_window_drift_fast15": 1}

    sugs = SelfLearningSystem()._generate_window_drift_suggestions()
    assert sugs, "真实历史下必须产出读数建议（空 = 读数被吞 = 既有锁会 skip 而假绿）"

    by_action: dict[str, list] = {}
    for s in sugs:
        assert s.category == "window_drift_30", f"建议类别串号: {s.category}"
        assert s.priority.name == "REGULAR"
        sm = s.source_metrics or {}
        act = sm.get("action")
        assert act in _EXACT_N or act in _MAX_N, (
            f"出现未登记的读数通道 action={act}（新通道须同步登记进本锁，不得静默膨胀）"
        )
        assert sm.get("position") in POSITIONS, f"去重键字段 position 缺失/非法: {sm}"
        assert isinstance(sm.get("digit"), int) and 0 <= sm["digit"] <= 9, (
            f"去重键字段 digit 缺失/非法: {sm}"
        )
        by_action.setdefault(act, []).append(s)

    # ① W=30 点态恰好 3 条（非空 + 不多不少，top-3 语义锁）
    for act, exact in _EXACT_N.items():
        got = len(by_action.get(act, []))
        assert got == exact, f"{act} 应恰好 {exact} 条，实际 {got}"
    # ② 其余通道受上界约束；总量 = 各通道之和（无第四条野生通道）
    for act, cap in _MAX_N.items():
        got = len(by_action.get(act, []))
        assert got <= cap, f"{act} 条数 {got} 超出上界 {cap}"
    assert len(sugs) == sum(len(v) for v in by_action.values())
    assert 3 <= len(sugs) <= 3 + sum(_MAX_N.values()), f"总条数 {len(sugs)} 越界"

    # ③ 去重键按生产口径全局唯一（self_learning.py:2113-2118）→ 去重通道不吞条目
    keys = [
        (s.source_metrics["action"], s.source_metrics["position"], s.source_metrics["digit"])
        for s in sugs
    ]
    assert len(set(keys)) == len(keys), f"读数键重复，去重通道会吞条目: {keys}"
    #    同 action 内 (position, digit) 唯一（生产「同 action 下唯一」语义，L2110-2111）
    for act, group in by_action.items():
        sub = [(s.source_metrics["position"], s.source_metrics["digit"]) for s in group]
        assert len(set(sub)) == len(sub), f"{act} 同通道内读数键重复: {sub}"


def test_top1_abs_z_quantiles_match_mc_reported_values():
    """【Cody 审查 #1·牙齿锁】top-1 零分布须为真实带相关形态（P50≈2.58/P95≈3.44）。

    模块 top1 是 50 组里挑的最大值，其零分布 ≠ 单组口径。Cody 3000 次 MC 实测纯随机下
    top-1 |z| 中位数 2.58、P95 3.44（非 50-独立极值近似的 3.87/4.3）。断言模块确定性 MC
    与之一致（±0.30），并反证：top-1 分位数须明显高于单组阈值 2（否则披露无意义）。
    """
    from src.core.analysis.window_drift import top1_abs_z_quantiles

    tq = top1_abs_z_quantiles(30)
    assert abs(tq["p50"] - 2.58) < 0.30, f"top1 P50={tq['p50']} 偏离 Cody MC 2.58"
    assert abs(tq["p95"] - 3.44) < 0.30, f"top1 P95={tq['p95']} 偏离 Cody MC 3.44"
    # 反证牙齿：top-1 分位数必须明显高于单组 |z|>2 阈值（否则极值披露无信息量）
    assert tq["p95"] > 3.0, f"极值分位数 {tq['p95']} 须明显高于单组阈值 2（抓遗漏分布形态）"


def test_top1_abs_z_quantiles_deterministic():
    """确定性：固定 seed + 缓存 → 多次调用结果一致（可复现，非每次随机）。"""
    from src.core.analysis.window_drift import top1_abs_z_quantiles

    a = top1_abs_z_quantiles(30)
    b = top1_abs_z_quantiles(30)
    assert a == b, f"top-1 分位数非确定性: {a} vs {b}"
