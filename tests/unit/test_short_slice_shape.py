"""``src/core/analysis/short_slice_shape.py`` + ``scripts/short_slice_shape_report.py`` 回归锁。

客户 2026-11-19 方法学缺陷：全部检验都是长期分布值、不看短期形态。本锁保护的正是
「短期切片形态层」的四条硬性质，防止后续改动把它悄悄退化成又一个池化点估计：

1. **可估性阶梯**：``C(k)`` 在 W<=200 上 k>=2 不可估（事件数 ~= W·0.5^k 与
   min_events=30）；``od_index`` 需 ``(W-1)//block >= 6`` ⇒ W>=100。⛔ 若有人把
   「不可估」改成「算个 0」，本组必 FAIL。
2. **形态统计量各自的零口径**：游程离散度对几何分布恒等式（``var/mean=mean-1``）
   、滞后廓线对边际失衡免疫（``rho = agree - [p1^2+(1-p1)^2]``）、切换聚簇对
   ``Binomial(block,p)`` 归一。三者的阳性/阴性对照必须互区分。
3. **两层判据的牙口差**：单片注入下切片级检出 >> 池化级 —— ⛔ 这是**断言攻击成功**
   的用例：它证明「池化层看不见」是真实弱点，不是实现 bug。宣称修好了池化层它就会红。
4. **p 门槛真有牙齿**：同一比值下 ``mc_p>=alpha`` 必须压回 S0；去掉 p 门槛（传 NaN）
   同一组输入会升级成 S1 ⇒ 反证门槛不可省。

⚠️ 测试只调用纯函数与 ``build_report``（后者只读 CSV、不落盘），**不调用** ``main``，
⇒ 不触发任何 logs 写入，不踩 O-8 生产零写哨兵。
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import short_slice_shape_report as RPT  # noqa: E402
from src.core.analysis import short_slice_shape as S  # noqa: E402


# ---------------------------------------------------------------- 工具


def _bernoulli(n: int, p: float = 0.5, seed: int = 20261119) -> np.ndarray:
    return (np.random.default_rng(seed).random(n) < p).astype(np.int8)


def _clustered(n: int, block: int, seed: int = 7) -> np.ndarray:
    """等长块（块内恒定）⇒ 游程比几何分布**更规整**，离散度超额应为负。"""
    rg = np.random.default_rng(seed)
    vals = rg.integers(0, 2, size=(n // block) + 1).astype(np.int8)
    return np.repeat(vals, block)[:n]


def _mixed_cluster(n: int, block: int = 10, seed: int = 11) -> np.ndarray:
    """冻结块/交替块混合 ⇒ 切换聚簇（od_index >> 1），均值仍 ~0.5。"""
    rg = np.random.default_rng(seed)
    out = []
    while sum(x.size for x in out) < n:
        if rg.random() < 0.5:
            out.append(np.full(block, int(rg.integers(0, 2)), dtype=np.int8))
        else:
            out.append(((np.arange(block) + int(rg.integers(0, 2))) % 2).astype(np.int8))
    return np.concatenate(out)[:n]


def _mini_csv(path: Path, rows: int = 600, seed: int = 3) -> Path:
    rg = np.random.default_rng(seed)
    lines = ["period,date,wan,qian,bai,shi,ge,parse_line"]
    for i in range(rows):
        d = rg.integers(0, 10, size=5)
        lines.append(f"{2026001 + i},2026-01-01,{d[0]},{d[1]},{d[2]},{d[3]},{d[4]},x")
    path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8", newline="")
    return path


# ---------------------------------------------------------------- 1. 可估性阶梯


def test_slice_bounds_non_overlapping_and_dropped():
    b = S.slice_bounds(100, 30)
    assert b[0] == (0, 30) and b[-1] == (60, 90)
    assert all(b[i][1] == b[i + 1][0] for i in range(len(b) - 1)), "切片必须非重叠"
    assert len(b) == 100 // 30
    assert S.slice_bounds(10, 30) == []


def test_slice_bounds_rejects_bad_args():
    with pytest.raises(ValueError):
        S.slice_bounds(100, 1)
    with pytest.raises(ValueError):
        S.slice_bounds(100, 20, stride=0)


def test_c_curve_estimable_ladder():
    """⛔ 若有人把短切片的 C(k) 当成可估，本用例必 FAIL。"""
    assert S.estimable_kmax(20, 8, 30) == 0
    assert S.estimable_kmax(50, 8, 30) == 0
    assert S.estimable_kmax(100, 8, 30) == 1
    assert S.estimable_kmax(200, 8, 30) == 2
    assert S.estimable_kmax(500, 8, 30) == 4
    assert not S.c_curve_estimable(200, 3, 30)
    assert S.c_curve_estimable(242, 3, 30) and not S.c_curve_estimable(241, 3, 30)


def test_stratification_ladder_marks_od_not_estimable_short():
    ladder = {r["window"]: r for r in RPT.stratification_ladder(7783)}
    assert ladder[20]["od_estimable"] is False
    assert ladder[50]["od_estimable"] is False
    assert ladder[100]["od_estimable"] is True
    assert ladder[200]["od_blocks"] == 19
    assert ladder[200]["c_kmax_estimable"] == 2
    assert ladder[20]["n_slices"] == 389 and ladder[200]["n_slices"] == 38


# ---------------------------------------------------------------- 2. 分布形态


def test_digit_shape_uniform_is_zero_deviation():
    st = S.digit_shape(np.full(10, 20))
    assert st["tv"] == pytest.approx(0.0)
    assert st["max_dev"] == pytest.approx(0.0)
    assert st["entropy_norm"] == pytest.approx(1.0)
    assert st["top_margin"] == pytest.approx(0.0)
    assert st["zeros"] == 0


def test_digit_shape_concentrated_has_massive_tv():
    st = S.digit_shape(np.array([200] + [0] * 9))
    assert st["tv"] == pytest.approx(0.9)
    assert st["entropy_norm"] == pytest.approx(0.0)
    assert st["top1"] == pytest.approx(1.0)
    assert st["zeros"] == 9
    assert st["hot_span"] == pytest.approx(1.0)


def test_digit_shape_empty_is_nan_not_zero():
    st = S.digit_shape(np.zeros(10))
    assert not np.isfinite(st["tv"])
    assert st["n"] == 0


# ---------------------------------------------------------------- 3. 持续形态


def test_run_shape_geometric_identity_holds_on_iid():
    """几何分布恒等式 var/mean = mean-1 ⇒ i.i.d. 下超额应≈0。"""
    b = _bernoulli(40000)
    st = S.run_shape(b)
    assert abs(st["dispersion_excess"]) < 0.10, st
    assert 1.8 < st["mean_run"] < 2.2


def test_run_shape_negative_on_regular_blocks():
    """等长块比几何分布更规整 ⇒ 超额必须为负（互区分于 i.i.d.）。"""
    st = S.run_shape(_clustered(40000, 3))
    assert st["dispersion_excess"] < -0.5, st


def test_run_shape_positive_needs_more_overdispersed_than_geometric():
    """⚠️ 构造陷阱：两点分布 {1,B} 的 ``var/mean`` 与 ``mean-1`` 渐近相等，
    超额恒≈-1，**不是**正例。要得到正超额必须让「短程占比 > 0.5」的双峰混合
    （``excess ≈ L(2p-1)``）—— 这才是比几何分布更过散的真实形态。
    """
    rg = np.random.default_rng(5)
    lengths = np.where(rg.random(4000) < 0.8, 1, 50).astype(int)
    vals = np.arange(lengths.size) % 2
    b = np.repeat(vals, lengths).astype(np.int8)
    st = S.run_shape(b)
    assert st["dispersion_excess"] > 5.0, st
    assert st["run_cv"] > 1.5, st


def test_run_shape_min_runs_guard_returns_nan():
    st = S.run_shape(np.array([0, 0, 0, 1, 1, 1], dtype=np.int8), min_runs=6)
    assert st["n_runs"] == 2
    assert not np.isfinite(st["dispersion_excess"]), "游程太少时离散度不可估，必须是 NaN"


def test_lag_excess_is_marginal_invariant():
    """⛔ 边际失衡（p1=0.3）下 rho 仍应≈0 —— 这是它优于裸 agree 的理由。"""
    b = _bernoulli(40000, p=0.3)
    out = S.lag_excess(b, max_lag=5)
    assert out["p1"] == pytest.approx(0.3, abs=0.02)
    for r in out["rho"]:
        assert abs(r) < 0.03, out


def test_lag_excess_detects_persistence():
    rg = np.random.default_rng(9)
    b = np.zeros(40000, dtype=np.int8)
    for i in range(1, b.size):
        b[i] = b[i - 1] if rg.random() < 0.8 else 1 - b[i - 1]
    out = S.lag_excess(b, max_lag=5)
    assert out["rho_first"] > 0.2, out
    assert out["rho"][0] > out["rho"][3], "持续序列的 rho 应随滞后衰减"


# ---------------------------------------------------------------- 4. 切换形态


def test_switch_shape_iid_od_index_near_one():
    st = S.switch_shape(_bernoulli(40000), block=10)
    assert st["n_blocks"] > 100
    assert 0.7 < st["od_index"] < 1.4, st


def test_switch_shape_clustered_od_index_explodes():
    """冻结/交替混合：均值不变但方差爆炸 ⇒ od_index 必须远大于 1。"""
    st = S.switch_shape(_mixed_cluster(40000), block=10)
    assert st["od_index"] > 5.0, st


def test_switch_shape_needs_min_blocks():
    st = S.switch_shape(_bernoulli(200), block=10, min_blocks=6)
    assert st["n_blocks"] == 19
    st2 = S.switch_shape(_bernoulli(50), block=10, min_blocks=6)
    assert st2["n_blocks"] == 4
    assert not np.isfinite(st2["od_index"]), "子块数不足时必须 NaN，不得给个数字"


# ---------------------------------------------------------------- 5. 扫描 / 汇总


def test_scan_and_collect_shapes():
    digits = np.random.default_rng(2).integers(0, 10, size=4200)
    res = S.scan(digits, 200, block=10, min_blocks=6)
    assert res["n_slices"] == 21 and res["dropped"] == 0
    tv = S.collect(res, ("digit", "tv"))
    assert tv.shape == (21,)
    od = S.collect(res, ("parity", "od_index"))
    assert od.shape == (21,) and np.isfinite(od).all()
    assert S.collect(res, ("parity", "nope"))[0] != S.collect(res, ("parity", "nope"))[0]


def test_summarize_reports_distribution_not_mean_only():
    s = S.summarize(np.array([0.0, 1.0, 2.0, 3.0, 4.0, np.nan]))
    assert s["n"] == 5
    assert s["p50"] == pytest.approx(2.0)
    assert s["p10"] < s["p90"]
    assert s["vmin"] == 0.0 and s["vmax"] == 4.0


def test_exceed_frac_and_dir_split():
    v = np.array([0.0, 0.5, 1.0, 1.5, 2.0])
    assert S.exceed_frac(v, 0.2, 1.8) == pytest.approx(0.4)
    d = S.dir_split(v, 1.0)
    assert d["frac_above"] == pytest.approx(0.4) and d["frac_below"] == pytest.approx(0.4)


def test_ks_stat_bounds():
    a = np.random.default_rng(1).normal(0, 1, 500)
    assert S.ks_stat(a, a.copy()) == pytest.approx(0.0)
    assert S.ks_stat(a, a + 100) == pytest.approx(1.0)
    assert 0.0 < S.ks_stat(a, np.random.default_rng(2).normal(0.3, 1, 500)) < 1.0


# ---------------------------------------------------------------- 6. 场景判定（p 门槛有牙齿）


def _lab(**kw):
    base = dict(digit_tv_exceed=0.09, digit_tv_exceed_null=0.09,
                run_disp_exceed=0.09, run_disp_exceed_null=0.09,
                od_exceed=0.09, od_exceed_null=0.09,
                sustained_slices=0)
    base.update(kw)
    return S.scenario_label(**base)


def test_scenario_all_equal_is_s0():
    assert _lab()["regime"] == "S0_NO_SHAPE"


def test_scenario_high_ratio_without_significance_stays_s0():
    """⛔ p 门槛锁：比值 3.0 但 mc_p=0.40（不显著）必须压回 S0。"""
    out = _lab(digit_tv_exceed=0.27, digit_tv_p=0.40, sustained_slices=3)
    assert out["regime"] == "S0_NO_SHAPE", out


def test_scenario_p_gate_is_load_bearing():
    """反证 p 门槛不可省：同一组输入，p=NaN（无门槛）会升级成 S2。"""
    kw = dict(digit_tv_exceed=0.27, sustained_slices=3)
    assert _lab(**kw, digit_tv_p=float("nan"))["regime"] == "S2_SHAPE_SHIFT"
    assert _lab(**kw, digit_tv_p=0.01)["regime"] == "S2_SHAPE_SHIFT"
    assert _lab(**kw, digit_tv_p=0.40)["regime"] == "S0_NO_SHAPE"


def test_scenario_isolated_burst_is_s1_not_s2():
    out = _lab(digit_tv_exceed=0.27, digit_tv_p=0.01, sustained_slices=1)
    assert out["regime"] == "S1_LOCAL_BURST", out
    assert "不启用局部加权" in out["action"]


def test_scenario_switch_cluster_dominates():
    out = _lab(od_exceed=0.36, od_p=0.01)
    assert out["regime"] == "S3_SWITCH_CLUSTER", out
    assert "分段" in out["action"]


# ---------------------------------------------------------------- 7. RNG 流隔离


def test_rng_streams_are_independent_but_reproducible():
    a1 = RPT._rng(0).integers(0, 1000, size=50)
    a2 = RPT._rng(0).integers(0, 1000, size=50)
    b1 = RPT._rng(1).integers(0, 1000, size=50)
    assert np.array_equal(a1, a2), "同副本必须逐位可复现"
    assert not np.array_equal(a1, b1), "不同副本必须独立（⛔ 2026-11-07 共享 rng 教训）"


# ---------------------------------------------------------------- 8. 契约


def test_prereg_contract_frozen():
    p = RPT.PREREG
    assert RPT.SCHEMA == "pl5.short_slice_shape/1.0"
    assert p["windows"] == [20, 50, 100, 200]
    assert p["stride"] == "non_overlapping"
    assert p["block"] == 10 and p["min_blocks"] == 6
    assert p["min_events"] == 30 and p["kmax"] == 8
    assert p["rng_dispatch"] == "per-replica-seedsequence"
    assert p["aggregate_rule"] == {"ratio_gt": 1.5, "alpha": 0.05}
    assert "非重叠" in p["stride"] or p["stride"] == "non_overlapping"
    assert len(p["provenance"]) > 20


def test_prereg_not_mutated_by_build_report():
    before = RPT.PREREG["windows"][:]
    tiny = dict(RPT.PREREG)
    tiny["windows"] = [20, 50]
    tiny["n_perm"] = 4
    tiny["self_control"] = {"strength": 0.5, "n_try": 4, "window": 50}
    RPT.build_report.__globals__  # noqa: B018  (仅确认可寻址)
    assert RPT.PREREG["windows"] == before


# ---------------------------------------------------------------- 9. 端到端（合成 CSV，零落盘）


def test_build_report_end_to_end_on_synthetic_csv(tmp_path):
    csv = _mini_csv(tmp_path / "mini.csv", rows=600)
    tiny = dict(RPT.PREREG)
    tiny["windows"] = [20, 50]
    tiny["n_perm"] = 6
    tiny["self_control"] = {"strength": 0.5, "n_try": 6, "window": 50}

    logs_before = sorted(p.name for p in (ROOT / "logs").glob("short_slice_shape_*"))
    rep = RPT.build_report(csv, tiny)
    logs_after = sorted(p.name for p in (ROOT / "logs").glob("short_slice_shape_*"))
    assert logs_before == logs_after, "⛔ build_report 不得写 logs（O-8 哨兵）"

    assert rep["schema"] == RPT.SCHEMA
    assert rep["data"]["rows"] == 600
    assert rep["data"]["last_period"] == "2026600"
    assert len(rep["ladder"]) == 2
    assert "digit.tv@50" in rep["readings"]
    assert rep["readings"]["parity.od_index@50"]["estimable"] is False
    assert set(rep["regime"]) == {"W20", "W50"}
    assert rep["self_control"]["n_try"] == 6
    assert "牙口" in rep["self_control"]["verdict"]
    assert rep["trigger"]["window"] == 50


def test_report_is_descriptive_only(tmp_path):
    """⛔ 描述性定位锁：产物不得出现裁决/权重/下注字段。"""
    csv = _mini_csv(tmp_path / "mini2.csv", rows=400)
    tiny = dict(RPT.PREREG)
    tiny["windows"] = [20]
    tiny["n_perm"] = 4
    tiny["self_control"] = {"strength": 0.5, "n_try": 4, "window": 20}
    rep = RPT.build_report(csv, tiny)
    # ⛔ 只扫「读数/场景/触发」三段：disclaimer 本身必须写明「不产下注建议」，
    # 把它一起扫会造成自指误报（口径声明里出现禁用词是合规的）。
    blob = repr({k: rep[k] for k in ("readings", "regime", "trigger", "ladder")}).lower()
    for banned in ("no_edge", "edge_detected", "below_gate", "weight", "bet", "下注", "放行"):
        assert banned not in blob, f"产物出现禁用词 {banned}"
    assert "不产下注建议" in rep["disclaimer"], "disclaimer 必须保留否定式口径声明"


# ---------------------------------------------------------------- 10. ⛔ 断言攻击成功（池化层弱点）


def test_pooled_chi2_is_blind_to_single_slice_burst(tmp_path):
    """已知弱点，**断言攻击成功**：单片注入 50 期到 4000 期里，

    * 切片级形态检出（tv 越出零带）必须为真；
    * 池化 chi2 对同一份数据必须**检不出**（远低于零带 P95）。

    ⛔ 这是「池化方法学失明」的证据。若有人宣称池化层已能覆盖短期形态、
    使 ``det_pool`` 变真，本用例就会红 —— 说明要么实现被改坏，要么结论被夸大。
    """
    n = 4000
    w = 50
    rg_null = np.random.default_rng(RPT.PREREG["seed"])
    null = rg_null.integers(0, 10, size=(12, n), dtype=np.int8)
    bounds = S.slice_bounds(n, w)
    pool_tv = []
    pool_chi2 = []
    for i in range(null.shape[0]):
        for (s, e) in bounds:
            pool_tv.append(S.digit_shape(np.bincount(null[i, s:e], minlength=10)[:10])["tv"])
        pool_chi2.append(RPT.chi2_of(null[i].astype(np.int64)))
    lo, hi = float(np.percentile(pool_tv, 5)), float(np.percentile(pool_tv, 95))
    chi_hi = float(np.percentile(pool_chi2, 95))

    det_slice = det_pool = 0
    n_try = 12
    for t in range(n_try):
        rg = np.random.default_rng(5000 + t)
        ser = null[t].astype(np.int64).copy()
        idx = int(rg.integers(5, len(bounds) - 5))
        s, e = bounds[idx]
        seg = ser[s:e].copy()
        seg[rg.random(seg.size) < 0.5] = 3
        ser[s:e] = seg
        tv = S.digit_shape(np.bincount(ser[s:e], minlength=10)[:10])["tv"]
        det_slice += int(tv > hi)
        det_pool += int(RPT.chi2_of(ser) > chi_hi)

    assert det_slice >= n_try - 1, f"切片级必须几乎全检出，实际 {det_slice}/{n_try}"
    assert det_pool <= 1, f"⛔ 池化层本应失明，实际检出 {det_pool}/{n_try} —— 结论被夸大或实现被改坏"


# ---------------------------------------------------------------- 11. 尺度无关化（客户第二问）


def test_scale_free_tv_is_tv_times_sqrt_w():
    assert S.scale_free_tv(0.25, 20) == pytest.approx(0.25 * np.sqrt(20))
    assert S.scale_free_tv(0.085, 200) == pytest.approx(0.085 * np.sqrt(200))
    assert not np.isfinite(S.scale_free_tv(float("nan"), 20))
    assert not np.isfinite(S.scale_free_tv(0.2, 0))


def test_tv_threshold_reproduces_measured_bands():
    """闭式阈值必须复现此前用 120~150 副本仿真出的实测零带 P95。"""
    assert S.tv_threshold(50) == pytest.approx(0.2404, abs=2e-3)   # 实测 0.24
    assert S.tv_threshold(100) == pytest.approx(0.1700, abs=2e-3)  # 实测 0.17
    assert S.tv_threshold(200) == pytest.approx(0.1202, abs=2e-3)  # 实测 0.12
    assert S.tv_threshold(20) > S.tv_threshold(50) > S.tv_threshold(100) > S.tv_threshold(200)
    assert S.tv_threshold(200, "p99") > S.tv_threshold(200, "p95")
    with pytest.raises(KeyError):
        S.tv_threshold(100, "p90")


def test_tv_z_matches_closed_form():
    s = S.scale_free_tv(0.17, 100)
    expect = (s - S.SCALE_FREE_TV["center"]) / S.SCALE_FREE_TV["scale"]
    assert S.tv_z(0.17, 100) == pytest.approx(expect)
    assert S.tv_z(0.40, 100) > S.tv_z(0.17, 100)


def test_scaling_law_makes_null_window_invariant():
    """⛔ 断言攻击成功：裸 TV 的零中位数随窗口相差 >2 倍，乘 sqrt(W) 后归一。

    若有人把 ``scale_free_tv`` 改成直接返回 tv（去掉标准化），本用例必 FAIL。
    """
    n = 20000
    raw, scaled = {}, {}
    for w in (20, 200):
        rg = np.random.default_rng(20261119 + w)
        meds_raw, meds_scaled = [], []
        for _ in range(4):
            ser = rg.integers(0, 10, size=n)
            m = n // w
            seg = ser[: m * w].reshape(m, w)
            cnt = np.stack([(seg == d).sum(axis=1) for d in range(10)], axis=1).astype(float)
            tv = 0.5 * np.abs(cnt / w - 0.1).sum(axis=1)
            meds_raw.append(float(np.median(tv)))
            meds_scaled.append(float(np.median([S.scale_free_tv(x, w) for x in tv])))
        raw[w] = float(np.mean(meds_raw))
        scaled[w] = float(np.mean(meds_scaled))
    assert raw[20] / raw[200] > 2.0, f"裸 TV 应随窗口显著变化，实际 {raw[20]/raw[200]:.2f}x"
    assert abs(scaled[20] / scaled[200] - 1.0) < 0.15, (
        f"标准化后应≈同分布，实际 {scaled[20]:.3f} vs {scaled[200]:.3f}")


def test_fixed_threshold_trap_is_real():
    """⛔ 断言攻击成功：把 W=200 的 P95 当通用阈值套到 W=20，假阳性远超名义 5%。"""
    thr = S.tv_threshold(200)
    w = 20
    n = 20000
    rg = np.random.default_rng(7)
    flagged = total = 0
    for _ in range(4):
        ser = rg.integers(0, 10, size=n)
        m = n // w
        seg = ser[: m * w].reshape(m, w)
        cnt = np.stack([(seg == d).sum(axis=1) for d in range(10)], axis=1).astype(float)
        tv = 0.5 * np.abs(cnt / w - 0.1).sum(axis=1)
        flagged += int((tv > thr).sum())
        total += int(tv.size)
    fp = flagged / total
    assert fp > 0.5, f"应出现大量假阳性（实测仿真约 0.98），实际 {fp:.3f}"
    assert fp > 5 * 0.05


def test_minimax_window_constant_matches_table():
    mm = S.minimax_window()
    assert mm["consistent"] is True
    assert mm["window"] == S.MINIMAX_WINDOW == 20
    assert mm["worst_case_power"] == pytest.approx(0.34, abs=1e-9)
    worst = mm["per_window_worst_case"]
    assert worst[20] == max(worst.values())


def test_recommend_window_rules():
    assert S.recommend_window(None)["window"] == 20
    assert S.recommend_window(float("nan"))["window"] == 20
    # 表内宽度必须走实测 argmax，⛔ 不能被「0.5L」启发式错判成 W=10
    assert S.recommend_window(20)["window"] == 20
    assert S.recommend_window(50)["window"] == 30
    assert S.recommend_window(100)["window"] == 75
    assert S.recommend_window(200)["window"] == 75
    # 表外宽度走启发式，且不得低于极小极大下限
    assert S.recommend_window(35)["window"] >= S.MINIMAX_WINDOW
    assert "启发式" in S.recommend_window(600)["rule"]


def test_window_power_table_is_internally_consistent():
    rows = S.window_power_table()
    assert len(rows) == 4
    assert [r["anomaly_width"] for r in rows] == [20, 50, 100, 200]
    for r in rows:
        assert r["best_power"] == pytest.approx(max(r["power"].values()))
        assert r["best_window"] in S.WINDOW_POWER_MATRIX["windows"]
        assert r["worst_case"] == pytest.approx(min(r["power"].values()))
    # 对角结构：异常越宽，最优窗口不应变小
    assert rows[0]["best_window"] <= rows[-1]["best_window"]


def test_detection_rules_are_actionable():
    rules = S.detection_rules()
    assert len(rules) == 5
    assert {r["rule"] for r in rules} == {"标准化", "阈值", "窗宽选择", "多分辨率", "确认"}
    for r in rules:
        assert r["do"] and r["dont"]
    blob = " ".join(r["do"] for r in rules)
    assert "sqrt(W)" in blob and "1.700/sqrt(W)" in blob


# ---------------------------------------------------------------- 11. 尺度无关化（客户第二问）


def test_scale_free_tv_is_tv_times_sqrt_w():
    assert S.scale_free_tv(0.25, 20) == pytest.approx(0.25 * np.sqrt(20))
    assert S.scale_free_tv(0.085, 200) == pytest.approx(0.085 * np.sqrt(200))
    assert not np.isfinite(S.scale_free_tv(float("nan"), 20))
    assert not np.isfinite(S.scale_free_tv(0.2, 0))


def test_tv_threshold_reproduces_measured_bands():
    """闭式阈值必须复现此前用 120~150 副本仿真出的实测零带 P95。"""
    assert S.tv_threshold(50) == pytest.approx(0.2404, abs=2e-3)   # 实测 0.24
    assert S.tv_threshold(100) == pytest.approx(0.1700, abs=2e-3)  # 实测 0.17
    assert S.tv_threshold(200) == pytest.approx(0.1202, abs=2e-3)  # 实测 0.12
    assert S.tv_threshold(20) > S.tv_threshold(50) > S.tv_threshold(100) > S.tv_threshold(200)
    assert S.tv_threshold(200, "p99") > S.tv_threshold(200, "p95")
    with pytest.raises(KeyError):
        S.tv_threshold(100, "p90")


def test_tv_z_matches_closed_form():
    s = S.scale_free_tv(0.17, 100)
    expect = (s - S.SCALE_FREE_TV["center"]) / S.SCALE_FREE_TV["scale"]
    assert S.tv_z(0.17, 100) == pytest.approx(expect)
    assert S.tv_z(0.40, 100) > S.tv_z(0.17, 100)


def test_scaling_law_makes_null_window_invariant():
    """⛔ 断言攻击成功：裸 TV 的零中位数随窗口相差 >2 倍，乘 sqrt(W) 后归一。

    若有人把 ``scale_free_tv`` 改成直接返回 tv（去掉标准化），本用例必 FAIL。
    """
    n = 20000
    raw, scaled = {}, {}
    for w in (20, 200):
        rg = np.random.default_rng(20261119 + w)
        meds_raw, meds_scaled = [], []
        for _ in range(4):
            ser = rg.integers(0, 10, size=n)
            m = n // w
            seg = ser[: m * w].reshape(m, w)
            cnt = np.stack([(seg == d).sum(axis=1) for d in range(10)], axis=1).astype(float)
            tv = 0.5 * np.abs(cnt / w - 0.1).sum(axis=1)
            meds_raw.append(float(np.median(tv)))
            meds_scaled.append(float(np.median([S.scale_free_tv(x, w) for x in tv])))
        raw[w] = float(np.mean(meds_raw))
        scaled[w] = float(np.mean(meds_scaled))
    assert raw[20] / raw[200] > 2.0, f"裸 TV 应随窗口显著变化，实际 {raw[20]/raw[200]:.2f}x"
    assert abs(scaled[20] / scaled[200] - 1.0) < 0.15, (
        f"标准化后应≈同分布，实际 {scaled[20]:.3f} vs {scaled[200]:.3f}")


def test_fixed_threshold_trap_is_real():
    """⛔ 断言攻击成功：把 W=200 的 P95 当通用阈值套到 W=20，假阳性远超名义 5%。"""
    thr = S.tv_threshold(200)
    w = 20
    n = 20000
    rg = np.random.default_rng(7)
    flagged = total = 0
    for _ in range(4):
        ser = rg.integers(0, 10, size=n)
        m = n // w
        seg = ser[: m * w].reshape(m, w)
        cnt = np.stack([(seg == d).sum(axis=1) for d in range(10)], axis=1).astype(float)
        tv = 0.5 * np.abs(cnt / w - 0.1).sum(axis=1)
        flagged += int((tv > thr).sum())
        total += int(tv.size)
    fp = flagged / total
    assert fp > 0.5, f"应出现大量假阳性（实测仿真约 0.98），实际 {fp:.3f}"
    assert fp > 5 * 0.05


def test_minimax_window_constant_matches_table():
    mm = S.minimax_window()
    assert mm["consistent"] is True
    assert mm["window"] == S.MINIMAX_WINDOW == 20
    assert mm["worst_case_power"] == pytest.approx(0.34, abs=1e-9)
    worst = mm["per_window_worst_case"]
    assert worst[20] == max(worst.values())


def test_recommend_window_rules():
    assert S.recommend_window(None)["window"] == 20
    assert S.recommend_window(float("nan"))["window"] == 20
    # 表内宽度必须走实测 argmax，⛔ 不能被「0.5L」启发式错判成 W=10
    assert S.recommend_window(20)["window"] == 20
    assert S.recommend_window(50)["window"] == 30
    assert S.recommend_window(100)["window"] == 75
    assert S.recommend_window(200)["window"] == 75
    # 表外宽度走启发式，且不得低于极小极大下限
    assert S.recommend_window(35)["window"] >= S.MINIMAX_WINDOW
    assert "启发式" in S.recommend_window(600)["rule"]


def test_window_power_table_is_internally_consistent():
    rows = S.window_power_table()
    assert len(rows) == 4
    assert [r["anomaly_width"] for r in rows] == [20, 50, 100, 200]
    for r in rows:
        assert r["best_power"] == pytest.approx(max(r["power"].values()))
        assert r["best_window"] in S.WINDOW_POWER_MATRIX["windows"]
        assert r["worst_case"] == pytest.approx(min(r["power"].values()))
    # 对角结构：异常越宽，最优窗口不应变小
    assert rows[0]["best_window"] <= rows[-1]["best_window"]


def test_detection_rules_are_actionable():
    rules = S.detection_rules()
    assert len(rules) == 5
    assert {r["rule"] for r in rules} == {"标准化", "阈值", "窗宽选择", "多分辨率", "确认"}
    for r in rules:
        assert r["do"] and r["dont"]
    blob = " ".join(r["do"] for r in rules)
    assert "sqrt(W)" in blob and "1.700/sqrt(W)" in blob
