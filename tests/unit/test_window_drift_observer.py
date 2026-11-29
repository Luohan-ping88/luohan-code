"""【2026-10-06 回归锁】窗口频率漂移观察族 window_drift_30。

锁五件事：
  1. 读数结构完整（50 组(位置×数字)逐条带 counts/drift_z/trend + 零假设基准同报）；
  2. 零假设基准真实：纯 i.i.d. 随机序列上聚合读数（|z|>2 组数、趋势同号率、
     z 均值）必须落在 Bin(30,0.1) 精确枚举基准的噪声带内——防"拍脑袋基准"复发
     （对照 10-06 变点 continue 0.12 阈值 34.8% 误报事故）；
  3. 检测器有牙齿：构造极端方向性合成数据（末窗全 9 / 前窗全 0）必须被置顶读出；
  4. 观察族真源注册（OBSERVATION_CATEGORIES 由唯一真源派生）；
  5. 生成建议为纯描述（REGULAR + observe action，绝不携带可执行动作语义）。
"""

import numpy as np
import pytest

from src.core.analysis.window_drift import (
    _NULL_EXPECTED_EXCEED2_OF_50,
    _NULL_P_BOTH_NONZERO,
    _NULL_P_EXCEED2,
    _NULL_TREND_CONSISTENT_RATE,
    _SD_DIFF,
    STRIDE_MIN,
    compute_stacked_drift,
    compute_window_drift,
    exact_null_for_window,
    get_stacked_drift_insight,
    get_window_drift_insight,
    stacked_null_for,
)
from src.core.self_learning import OBSERVATION_CATEGORIES


def test_reads_structure_complete():
    """50 组(位置×数字)逐条读数 + 聚合 + 零假设基准必须齐全且与冻结常数一致。"""
    rng = np.random.default_rng(7)
    n = 120
    periods = [str(2026000 + i) for i in range(n)]
    ins = compute_window_drift(rng.integers(0, 10, size=(n, 5)), periods)
    assert ins["available"]
    assert ins["window"] == 30
    assert ins["n_windows"] == 3
    assert len(ins["pairs"]) == 50
    for r in ins["pairs"]:
        assert set(r) == {"position", "digit", "counts", "drift_z", "trend"}
        assert len(r["counts"]) == 3  # 3 窗计数（旧→新）
        assert r["trend"] in ("up", "down", "mixed", None)
    agg = ins["aggregate"]
    assert set(agg) == {"n_exceed2", "n_trend_consistent", "n_trend_nonzero_pairs", "trend_consistent_rate"}
    bl = ins["iid_baseline"]
    assert bl["sd_diff"] == pytest.approx(_SD_DIFF, abs=5e-4)
    assert bl["p_exceed2_single"] == pytest.approx(_NULL_P_EXCEED2, abs=1e-6)
    assert bl["expected_exceed2_of_50"] == pytest.approx(_NULL_EXPECTED_EXCEED2_OF_50, abs=1e-4)
    assert bl["p_both_nonzero"] == pytest.approx(_NULL_P_BOTH_NONZERO, abs=1e-6)
    assert bl["trend_consistent_rate"] == pytest.approx(_NULL_TREND_CONSISTENT_RATE, abs=1e-5)
    # |z| 降序排列（描述性排序契约）
    zs = [abs(r["drift_z"]) for r in ins["pairs"]]
    assert zs == sorted(zs, reverse=True)


def test_iid_baseline_holds_on_pure_random():
    """纯随机序列上聚合读数必须贴近精确枚举零假设（teeth：基准错了必炸）。

    200 条序列 × 120 期：|z|>2 组数期望 2.59（单组 p=0.0518×50 组）、
    趋势同号率期望 0.2658（条件于两段差非零）、z 均值期望 0。
    """
    rng = np.random.default_rng(20261006)
    n_sim, n_len = 200, 120
    exceed2s, rates, zmeans = [], [], []
    for _ in range(n_sim):
        dg = rng.integers(0, 10, size=(n_len, 5))
        periods = [str(i) for i in range(n_len)]
        ins = compute_window_drift(dg, periods)
        agg = ins["aggregate"]
        exceed2s.append(agg["n_exceed2"])
        if agg["trend_consistent_rate"] is not None:
            rates.append(agg["trend_consistent_rate"])
        zmeans.append(np.mean([r["drift_z"] for r in ins["pairs"]]))

    m_ex = float(np.mean(exceed2s))
    assert abs(m_ex - _NULL_EXPECTED_EXCEED2_OF_50) < 0.5, (
        f"|z|>2 组数均值 {m_ex:.3f} 偏离精确枚举期望 {_NULL_EXPECTED_EXCEED2_OF_50}（基准失真）"
    )
    m_rt = float(np.mean(rates))
    assert abs(m_rt - _NULL_TREND_CONSISTENT_RATE) < 0.03, (
        f"趋势同号率均值 {m_rt:.4f} 偏离精确枚举 {_NULL_TREND_CONSISTENT_RATE}（基准失真）"
    )
    m_z = float(np.mean(zmeans))
    assert abs(m_z) < 0.05, f"z 均值 {m_z:.4f} 显著偏离 0（z 标准化失真）"


def test_detector_has_teeth_on_directional_data():
    """构造极端方向性数据（末窗万位全 9 / 前窗全 0）必须被置顶读出（teeth）。"""
    rng = np.random.default_rng(11)
    n = 60
    dg = rng.integers(0, 10, size=(n, 5))
    dg[:30, 0] = 0  # 前 30 期万位全 0
    dg[30:, 0] = 9  # 末 30 期万位全 9
    periods = [str(i) for i in range(n)]
    ins = compute_window_drift(dg, periods)
    assert ins["available"]
    # wan/9（前0后20，z=+8.6）与 wan/0（前20后0，z=−8.6）|z| 相同，须并列 top-2
    top2 = {(r["position"], r["digit"]): r for r in ins["pairs"][:2]}
    assert set(top2) == {("wan", 9), ("wan", 0)}
    assert top2[("wan", 9)]["counts"] == [0, 30]  # 窗口计数：前窗 0 次 → 末窗 30 次
    assert top2[("wan", 9)]["drift_z"] == pytest.approx(30 / _SD_DIFF, abs=0.01)
    assert top2[("wan", 0)]["drift_z"] == pytest.approx(-30 / _SD_DIFF, abs=0.01)
    # k=2 时无趋势读数（3 窗才判），不得伪造
    assert top2[("wan", 9)]["trend"] is None
    assert ins["aggregate"]["n_trend_nonzero_pairs"] == 0


def test_frozen_constants_match_enumeration():
    """W=30 冻结常数必须与通用精确枚举逐一相等（守卫逐 W 化重构不漂移）。"""
    n30 = exact_null_for_window(30)
    assert n30["window"] == 30
    assert n30["sd"] == pytest.approx(_SD_DIFF, abs=5e-4)
    assert n30["p_exceed2_single"] == pytest.approx(_NULL_P_EXCEED2, abs=1e-6)
    assert n30["expected_exceed2_of_50"] == pytest.approx(_NULL_EXPECTED_EXCEED2_OF_50, abs=1e-3)
    assert n30["p_both_nonzero"] == pytest.approx(_NULL_P_BOTH_NONZERO, abs=1e-6)
    assert n30["trend_consistent_rate"] == pytest.approx(_NULL_TREND_CONSISTENT_RATE, abs=1e-5)


def test_per_window_calibration_on_pure_random():
    """非 30 窗宽校准 teeth：W=20 纯随机聚合读数必须贴合该 W 自身精确枚举零假设。

    背景：300 端点真实历史校准曾暴露 W≠30 时 z 用 W=30 冻结 sd 错误标度
    （W=10 偏 -212σ）。本用例锁 W=20 修复后校准成立（回归锁防复发）。
    """
    rng = np.random.default_rng(2026020)
    n_sim, n_len, w = 100, 60, 20
    n20 = exact_null_for_window(w)
    ex2s = []
    for _ in range(n_sim):
        dg = rng.integers(0, 10, size=(n_len, 5))
        periods = [str(i) for i in range(n_len)]
        ins = compute_window_drift(dg, periods, window=w)
        assert ins["available"]
        assert ins["iid_baseline"]["sd_diff"] == pytest.approx(n20["sd"], abs=1e-9)
        ex2s.append(ins["aggregate"]["n_exceed2"])
    # 期望 3.15，单模拟 sd≈1.72 → 100 次均值 se≈0.17，3.5σ 余量
    assert abs(float(np.mean(ex2s)) - n20["expected_exceed2_of_50"]) < 0.6


def test_stacked_stride_below_minimum_rejected():
    """叠套步长 <5 必须拒绝（客户指令：最低 5 期及以上叠套）。"""
    rng = np.random.default_rng(3)
    dg = rng.integers(0, 10, size=(300, 5))
    periods = [str(i) for i in range(300)]
    for bad_stride in (1, 2, 4):
        ins = compute_stacked_drift(dg, periods, stride=bad_stride)
        assert not ins["available"]
        assert "最低 5 期" in ins["reason"]


def test_stacked_window_below_3s_rejected():
    """W < 3·stride 必须拒绝（独立性定理前提，p_confirm=p_single^r 否则失准）。"""
    rng = np.random.default_rng(4)
    dg = rng.integers(0, 10, size=(300, 5))
    ins = compute_stacked_drift(dg, [str(i) for i in range(300)], window=12, stride=5)
    assert not ins["available"]
    assert "独立性" in ins["reason"]


def test_stacked_null_enumeration_hand_value():
    """叠套零假设枚举 teeth：p_single(s=5,t=4) 手算值 2·[P4·P0+P5·(P0+P1)]。"""
    hand = 2 * (0.00045 * 0.59049 + 1e-5 * (0.59049 + 0.32805))
    sn = stacked_null_for(5, 4, 2)
    assert sn["p_single"] == pytest.approx(hand, rel=1e-6)
    assert sn["p_confirm"] == pytest.approx(hand**2, rel=1e-9)


def test_stacked_iid_false_positive_calibration():
    """纯随机上反应点率必须贴合精确枚举零假设（teeth：判据拍松必炸）。

    s=5,t=4,r=2 → 每序列期望 50·394·p_confirm≈0.006 个；100 序列期望 0.60。
    若有人把 t 拍松到 2，期望将放大 1 万倍以上 → 本用例必炸。
    """
    rng = np.random.default_rng(20261007)
    n_sim, n_len = 100, 2000
    total = 0
    for _ in range(n_sim):
        dg = rng.integers(0, 10, size=(n_len, 5))
        ins = compute_stacked_drift(dg, [str(i) for i in range(n_len)])
        assert ins["available"]
        exp = ins["iid_baseline"]["expected_reactive_points"]
        assert exp == pytest.approx(50 * ins["n_steps"] * stacked_null_for(5, 4, 2)["p_confirm"], rel=1e-9)
        total += ins["aggregate"]["n_reactive_points"]
    assert total <= 6, f"100 条纯随机序列共出现 {total} 个反应点，远超零假设期望 ~0.6（判据失准）"


def test_stacked_detects_synthetic_large_drift():
    """构造极端结构突变（万位数字 9 从 0.1 垄断到 0.9）必须定位出升温反应点（teeth）。

    能力边界（诚实）：滑动差分在阶跃转折期后均值归零，单次阶跃只提供 W/s≈6 个
    转折步的信号窗口——+40pp 级单次阶跃检出力仅 7.1%（精确枚举），本测试用
    +80pp 垄断级突变（生产真实出过的事故形态：万位对某数字极端饥饿/垄断）。
    """
    rng = np.random.default_rng(20261008)
    n, drift_start = 1200, 600
    dg = rng.integers(0, 10, size=(n, 5))
    # 后半段万位以 0.9 概率放 9（0.1 → 0.9，垄断级结构突变）
    post9 = rng.random(n - drift_start) < 0.9
    dg[drift_start:, 0] = np.where(post9, 9, rng.integers(0, 9, size=(n - drift_start)))
    periods = [str(2026000 + i) for i in range(n)]
    ins = compute_stacked_drift(dg, periods)
    assert ins["available"]
    hits = [
        r
        for r in ins["reactive_points"]
        if r["position"] == "wan" and r["digit"] == 9 and r["direction"] == "up"
    ]
    assert hits, "合成 +80pp 垄断级突变未检出任何升温反应点（检测器无牙齿）"
    # 反应点定位期必须落在漂移起点之后、转折窗宽余量之内（0-based → 期号偏移 2026000）
    first_idx = int(hits[0]["reactive_period"]) - 2026000
    assert drift_start <= first_idx <= drift_start + 100, (
        f"反应点定位在 {first_idx}，偏离漂移起点 {drift_start} 过远"
    )
    # 零假设基准必须同报
    assert "p_confirm" in ins["iid_baseline"]["stacked_null"]
    assert "expected_reactive_points" in ins["iid_baseline"]


def test_real_stacked_insight_available():
    """真实生产历史叠套读数可用且结构完整（只读守护）。"""
    ins = get_stacked_drift_insight()
    assert ins["available"], f"真实历史叠套读数失败: {ins.get('reason')}"
    assert ins["n_history"] > 7000
    assert ins["stride"] >= STRIDE_MIN
    assert ins["n_steps"] > 1000
    assert set(ins["aggregate"]) == {"n_reactive_points"}


def test_short_history_fail_open():
    """历史过短（<60 期）必须 available=False（fail-open），不抛异常。"""
    rng = np.random.default_rng(1)
    ins = compute_window_drift(rng.integers(0, 10, size=(50, 5)), [str(i) for i in range(50)])
    assert not ins["available"]


def test_real_history_insight_available():
    """真实生产历史必须可读且 available（守护数据路径契约 data/raw/pl5_history.txt）。"""
    ins = get_window_drift_insight()
    assert ins["available"], f"真实历史读数失败: {ins.get('reason')}"
    assert ins["n_history"] > 7000
    assert ins["n_windows"] == 3
    assert len(ins["pairs"]) == 50
    # 零假设基准必须逐条同报（诚实纪律）
    assert "expected_exceed2_of_50" in ins["iid_baseline"]
    assert "trend_consistent_rate" in ins["iid_baseline"]


def test_observation_category_registered():
    """第 15 类必须进观察族真源（结构性断言，禁硬编码全集字面量）。"""
    assert "window_drift_30" in OBSERVATION_CATEGORIES


def test_suggestions_are_descriptive_only():
    """生成建议必须 REGULAR + observe action（纯描述，绝不携带可执行动作语义）。"""
    from src.core.self_learning import SelfLearningSystem, SuggestionPriority

    eng = SelfLearningSystem()
    sugs = eng._generate_window_drift_suggestions()
    assert isinstance(sugs, list)
    if not sugs:
        pytest.skip("真实历史当前无可展示读数（不制造伪建议）")
    assert len(sugs) <= 6  # 点态 top |z| 3 项 + 叠套反应点 top 2 项 + W=15 快读 1 项
    actions = set()
    for s in sugs:
        assert s.category == "window_drift_30"
        assert s.priority == SuggestionPriority.REGULAR
        sm = s.source_metrics or {}
        actions.add(sm.get("action"))
        assert sm.get("action") in {
            "observe_window_drift",
            "observe_window_drift_reactive",
            "observe_window_drift_fast15",
        }
        desc = s.description
        assert "不动作" in desc
    # 点态诚实边界必须同报：多重比较期望组数
    if "observe_window_drift" in actions:
        point = [s for s in sugs if s.source_metrics.get("action") == "observe_window_drift"]
        assert all("期望出现" in s.description for s in point)
    # 反应点诚实边界必须同报：零假设期望 0.023 + 独立性定理
    if "observe_window_drift_reactive" in actions:
        react = [s for s in sugs if s.source_metrics.get("action") == "observe_window_drift_reactive"]
        assert all("0.023" in s.description and "独立性定理" in s.description for s in react)
    # W=15 快读诚实边界必须同报：仅点态定位 + top-1 分位
    if "observe_window_drift_fast15" in actions:
        fast = [s for s in sugs if s.source_metrics.get("action") == "observe_window_drift_fast15"]
        assert all("仅点态" in s.description and "P95" in s.description for s in fast)


def test_fast15_structure_and_scale():
    """W=15 快读结构 + 逐 W 标度锁（仅点态：n_windows=2、trend 全 None）。"""
    ins = get_window_drift_insight(window=15, max_windows=2)
    assert ins["available"], f"W=15 快读失败: {ins.get('reason')}"
    assert ins["window"] == 15
    assert ins["n_windows"] == 2
    n15 = exact_null_for_window(15)
    assert ins["iid_baseline"]["sd_diff"] == pytest.approx(n15["sd"], abs=1e-9)
    assert ins["iid_baseline"]["expected_exceed2_of_50"] == pytest.approx(
        n15["expected_exceed2_of_50"], abs=1e-6
    )
    for r in ins["pairs"]:
        assert r["trend"] is None, "快读模式（k=2）不得伪造趋势读数"
        assert len(r["counts"]) == 2
    # top-1 极值分位必须随 W=15 同报（MC 带相关零分布）
    assert "top1_abs_z_p50" in ins["iid_baseline"]
    assert "top1_abs_z_p95" in ins["iid_baseline"]
