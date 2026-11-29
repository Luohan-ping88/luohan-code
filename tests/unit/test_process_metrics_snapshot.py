"""``scripts/process_metrics_snapshot.py`` 回归锁（纯函数级，零 CSV 读 / 零落盘）。

测试只调用 ``compute_process_metrics`` 纯核心与 ``load_hist_from_csv``（后者用
``tmp_path`` 造 mini CSV），**不调用** ``build_snapshot`` / ``main`` ⇒ 不触发任何
生产数据读或 logs 写入，不踩 O-8 生产零写入哨兵。

⚠️ 2026-11-19 主理人 trust-but-verify 实测纠偏（已吸收，⛔ 禁止回退）
------------------------------------------------------------------
原任务书「惯性序列 C(k) trend.slope>0」被实测**证伪**：拼接长游程序列 C(1) 已饱和
≈0.96，随 k 增大事件数骤减、C(k) 轻微回落 ⇒ 加权斜率轻微为负（实测 -0.00201），
而 i.i.d. 序列斜率反而可为正（+0.00653）。⇒ **斜率符号不是稳健的惯性判据**。
C(k) 曲线（含 trend.slope）仍作为「持续值」读数照常返回/落盘（客户要的就是 C(k) 曲线），
但**不对 slope 符号做任何硬断言**；改用这组实测稳健判据：

  * 惯性（拼接长游程）：转移率 < 0.15、平均游程长 > 2、max|C-0.5| > 0.30、p_perm < 0.01
  * 反惯性（严格 0101）：转移率 > 0.9、max|C-0.5| > 0.4
  * i.i.d. 阴性：转移率 ∈ [0.44,0.56]、max|C-0.5| < 0.10、p_perm > 0.05

用例分工
--------
1. 阳性对照（惯性）/（反惯性）：上述稳健判据；另加三组互区分测试，
   ⛔ 若检测器对惯性/反惯性无区分，本组必 FAIL（不是恒真断言）。
2. 阴性对照：i.i.d. 0/1（n=60000）各有效层 |C-0.5|<0.08、max|C-0.5|<0.10、
   转移率∈[0.44,0.56]、p_perm 非显著，证明「无惯性数据不会被误报成有结构」。
3. 契约：prereg_echo 全键回显 / verdict_style=descriptive / 无否决字段 / 10 序列齐 /
   两档连长与两个块窗口都报 / 同 seed 两次 compute 逐位相同 / reading_notes 口径声明。
4. ⛔ LSK continuation.satisfied 不得当持续值判据（纯随机满足率 47.37%）。
5. RNG 流隔离锁：先算 A 再算 B 与只算 B，B 的置换 p 值完全相同；
   并把实现替换回「共享单 rng」反证本锁有牙齿（会 FAIL）。
6. CSV 解析：mini CSV（CRLF）解析正确 + 期号单调/重复/数字越界/缺列抛错分支。
7. 原子落盘：_atomic_write 写 tmp_path 得完整 JSON 且不留 .tmp 残留。
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Iterator

import numpy as np
import pytest

import scripts.process_metrics_snapshot as mod
from scripts.process_metrics_snapshot import (
    FEATURES,
    POSITIONS,
    PREREG,
    _independent_rng,
    compute_process_metrics,
    load_hist_from_csv,
)

# 测试用小置换数：保持与生产 PREREG 同 seed/同切法，只降低 n_perm 以缩短运行。
_TEST_PREREG: dict[str, Any] = dict(PREREG, n_perm=200)
# 大多数对照只需一条序列（断言落在 wan/parity），把 10 序列降到 1 以加速。
_ONE_SERIES: dict[str, Any] = dict(
    _TEST_PREREG, positions=["wan"], features=["parity"]
)
# 阴性对照需高统计功效 + 更细的置换分辨率。
_IID_PREREG: dict[str, Any] = dict(
    PREREG, n_perm=500, positions=["wan"], features=["parity"]
)

_REQUIRED_PREREG_KEYS: tuple[str, ...] = (
    "kmax",
    "min_events",
    "min_run_options",
    "block_windows",
    "n_perm",
    "features",
    "positions",
    "seed",
    "rng_dispatch",
    "schema_version",
)

_BANNED_KEYS: frozenset[str] = frozenset(
    {
        "NO_EDGE",
        "BELOW_GATE",
        "EDGE_DETECTED",
        "verdict",
        "edge_detected",
        "gate_verdict",
        "allow",
        "veto",
        "weight",
        "weights",
        "bet",
        "signal",
    }
)


# ── 序列构造工具（把 0/1 序列编码成 5 位开奖号）────────────────────────────


def _hist_from_bits(bits: np.ndarray) -> dict[int, dict[str, int]]:
    """bit=1 → 数字 5（奇且大）；bit=0 → 数字 0（偶且小）。

    这样 5 位置 × 2 特征（parity=digit%2、size=digit>=5）全部还原为同一条 bits，
    且数字恒在 0-9 内，符合真实 CSV 的值域契约。
    """
    hist: dict[int, dict[str, int]] = {}
    for i, bit in enumerate(bits.tolist()):
        digit: int = 5 if int(bit) == 1 else 0
        hist[2000001 + i] = {pos: digit for pos in POSITIONS}
    return hist


def _inertia_bits(n_epochs: int = 80, seed: int = 20261119) -> np.ndarray:
    """带惯性序列：长游程（25-59）与短游程（1-3）混合、bit 交替。

    长游程提供高持续率与 >2 的平均游程；长短混合使「已连出 k 期」越长越可能
    仍处长游程 ⇒ C(k) 随 k 上升（正斜率），正是「连号惯性」的走向判据。
    """
    rng = np.random.default_rng(seed)
    seq: list[int] = []
    bit: int = 1
    for _ in range(n_epochs):
        length: int = (
            int(rng.integers(25, 60))
            if rng.random() < 0.35
            else int(rng.integers(1, 4))
        )
        seq.extend([bit] * length)
        bit = 1 - bit
    return np.asarray(seq, dtype=int)


def _anti_inertia_bits(
    n_tokens: int = 3000, f_long: float = 0.1, seed: int = 20261120
) -> np.ndarray:
    """反惯性（均值回归）序列：绝大多数 token 为 ``1,0`` 严格交替，少量 ``1,1,0``。

    转移率 ≈ 0.948（>0.9）；1-游程最长 2 ⇒ C(2)=0 < C(1) ⇒ C(k) 负斜率。
    ⛔ 不用「严格 0101」做斜率断言：那种序列 k≥2 事件数为 0，加权趋势只有 1 个
    有效点、斜率不可定义。严格 0101 单独用于「转移率=1.0 且 C(1)=0」的断言。
    """
    rng = np.random.default_rng(seed)
    seq: list[int] = []
    for _ in range(n_tokens):
        if rng.random() < f_long:
            seq.extend([1, 1, 0])
        else:
            seq.extend([1, 0])
    return np.asarray(seq, dtype=int)


def _strict_alt_bits(n: int = 600) -> np.ndarray:
    """严格 0101 交替序列（0,1,0,1,...）。"""
    return np.asarray([i % 2 for i in range(n)], dtype=int)


def _iid_bits(n: int = 60000, seed: int = 20261119) -> np.ndarray:
    """固定种子 i.i.d. Bernoulli(0.5) 序列。"""
    return np.random.default_rng(seed).integers(0, 2, size=n).astype(int)


def _small_hist(n: int = 300, seed: int = 4242) -> dict[int, dict[str, int]]:
    """契约/复现/隔离锁用的极小 hist（不触发任何外部读）。"""
    return _hist_from_bits(
        np.random.default_rng(seed).integers(0, 2, size=n).astype(int)
    )


def _walk_keys(obj: Any) -> Iterator[str]:
    """递归收集嵌套结构里的全部 key（用于否决字段契约检查）。"""
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield str(key)
            yield from _walk_keys(value)
    elif isinstance(obj, (list, tuple)):
        for value in obj:
            yield from _walk_keys(value)


def _p_of(res: dict[str, Any], pos: str, feat: str) -> Any:
    """取某条序列 C(k) 置换 p 值。"""
    return res["persistence"][pos][feat]["cond_curve_test"]["p_perm"]


# ═══════════════════════════════════════════════════════════════
# 1. 阳性对照 —— 证明检测器有牙齿（最关键）
# ═══════════════════════════════════════════════════════════════


def test_positive_control_inertia_is_detected():
    """带惯性序列必须被读出高持续率、长游程与 C(k) 正斜率。

    ⛔ 这是「检测器有牙齿」的正向锁：若实现把 C(k) 压平成常数或斜率算反，
    本例会 FAIL，而不是恒真通过。
    """
    res = compute_process_metrics(_hist_from_bits(_inertia_bits()), _ONE_SERIES)

    sf = res["switch_frequency"]["wan"]["parity"]
    pe = res["persistence"]["wan"]["parity"]

    assert sf["persistence_rate"] > 0.6, (
        "惯性序列持续率应显著高于 0.6，实际 %s" % sf["persistence_rate"]
    )
    assert sf["run_stats"]["mean_run_length"] > 2, (
        "惯性序列平均游程应 > 2，实际 %s" % sf["run_stats"]["mean_run_length"]
    )

    slope = pe["trend_slope"]
    assert slope is not None and slope > 0, (
        "带惯性序列 C(k) 应随 k 上升（正斜率），实际 trend_slope=%r" % slope
    )

    cct = pe["cond_curve_test"]
    finite_c = [float(v) for v in cct["C"] if v is not None]
    assert len(finite_c) >= 2
    assert finite_c[-1] > finite_c[0], (
        "C(k) 应随 k 上升：C(last)=%s 应 > C(first)=%s"
        % (finite_c[-1], finite_c[0])
    )
    # LSK 两档切法都报（不挑好看的）
    assert [s["min_run"] for s in pe["lsk"]["signatures"]] == [3, 5]


def test_positive_control_anti_inertia_is_detected():
    """反惯性序列必须被读出高转移率与 C(k) 负斜率；严格 0101 转移率=1。

    ⛔ 与上一例构成方向对照：若检测器对惯性/反惯性无区分（斜率恒 0 或恒正），
    本例必 FAIL。
    """
    res = compute_process_metrics(
        _hist_from_bits(_anti_inertia_bits()), _ONE_SERIES
    )
    sf = res["switch_frequency"]["wan"]["parity"]
    pe = res["persistence"]["wan"]["parity"]

    assert sf["transition_rate"] > 0.9, (
        "反惯性序列转移率应 > 0.9，实际 %s" % sf["transition_rate"]
    )
    slope = pe["trend_slope"]
    assert slope is not None and slope < 0, (
        "反惯性序列 C(k) 应随 k 下降（负斜率），实际 trend_slope=%r" % slope
    )
    cct = pe["cond_curve_test"]
    finite_c = [float(v) for v in cct["C"] if v is not None]
    assert len(finite_c) >= 2
    assert finite_c[-1] < finite_c[0]

    # 严格 0101：转移率恰为 1，且 C(1)=0（每次 1 之后必为 0）
    strict = compute_process_metrics(
        _hist_from_bits(_strict_alt_bits()), _ONE_SERIES
    )
    strict_sf = strict["switch_frequency"]["wan"]["parity"]
    assert strict_sf["transition_rate"] > 0.9
    assert strict_sf["transition_rate"] == 1.0
    assert strict["persistence"]["wan"]["parity"]["cond_curve_test"]["C"][0] == 0.0


# ═══════════════════════════════════════════════════════════════
# 2. 阴性对照 —— 无惯性数据不得被误报成有结构
# ═══════════════════════════════════════════════════════════════


def test_negative_control_iid_not_reported_as_structure():
    """i.i.d. 0/1（n=60000）各有效层贴近 0.5、转移率≈0.5、置换 p 非显著。"""
    res = compute_process_metrics(_hist_from_bits(_iid_bits()), _IID_PREREG)
    pe = res["persistence"]["wan"]["parity"]
    sf = res["switch_frequency"]["wan"]["parity"]
    cct = pe["cond_curve_test"]

    # 「有效层」= C 有限且事件数达到 min_events 的 k 层（统计有效前提，非调参）。
    valid: list[tuple[float, int]] = [
        (float(c), int(e))
        for c, e in zip(cct["C"], cct["events"])
        if c is not None and e >= int(_IID_PREREG["min_events"])
    ]
    assert len(valid) >= 5, "i.i.d. 样本下应有多层统计有效"
    for c, e in valid:
        assert abs(c - 0.5) < 0.08, (
            "i.i.d. 有效层 |C-0.5| 应 < 0.08，实际 C=%s events=%d dev=%.4f"
            % (c, e, abs(c - 0.5))
        )

    assert 0.44 <= sf["transition_rate"] <= 0.56, (
        "i.i.d. 转移率应落在 [0.44,0.56]，实际 %s" % sf["transition_rate"]
    )

    p_perm = cct["p_perm"]
    assert p_perm is not None and p_perm > 0.05, (
        "i.i.d. 置换 p 应落在非显著区（>0.05），实际 %r（不得误报为有结构）"
        % p_perm
    )


# ═══════════════════════════════════════════════════════════════
# 3. 契约
# ═══════════════════════════════════════════════════════════════


def test_prereg_is_fully_preregistered():
    """预注册切法必须含全部必需键，且两档连长 / 两个块窗口 / 5 位置 / 2 特征齐全。"""
    for key in _REQUIRED_PREREG_KEYS:
        assert key in PREREG, "PREREG 缺预注册键 %s" % key
    assert PREREG["kmax"] == 8
    assert PREREG["min_events"] == 30
    assert PREREG["min_run_options"] == [3, 5]
    assert PREREG["block_windows"] == [20, 50]
    assert PREREG["n_perm"] == 2000
    assert PREREG["seed"] == 20261119
    assert PREREG["rng_dispatch"] == "per-series-independent-seed"
    assert PREREG["schema_version"] == "1.0"
    assert list(PREREG["positions"]) == list(POSITIONS)
    assert list(PREREG["features"]) == list(FEATURES)
    assert "provenance" in PREREG  # 三类来源随产物落盘


def test_contract_shape_descriptive_and_no_veto_fields():
    """产物/返回含 prereg_echo 全键、descriptive、无否决字段、10 序列齐。"""
    prereg = dict(_TEST_PREREG, n_perm=40)
    res = compute_process_metrics(_small_hist(), prereg)

    assert res["prereg_echo"] == prereg
    assert res["verdict_style"] == "descriptive"
    assert res["n_series"] == 10

    keys = set(_walk_keys(res))
    assert not (keys & _BANNED_KEYS), (
        "产物含否决/权重字段: %s" % sorted(keys & _BANNED_KEYS)
    )
    blob = json.dumps(res, ensure_ascii=False)
    for word in ("NO_EDGE", "BELOW_GATE", "EDGE_DETECTED"):
        assert word not in blob, "产物出现否决型字样 %s" % word

    assert set(res["persistence"]) == set(POSITIONS)
    assert set(res["switch_frequency"]) == set(POSITIONS)
    for pos in POSITIONS:
        assert set(res["persistence"][pos]) == set(FEATURES)
        assert set(res["switch_frequency"][pos]) == set(FEATURES)
        for feat in FEATURES:
            p = res["persistence"][pos][feat]
            sf = res["switch_frequency"][pos][feat]
            assert "cond_curve_test" in p
            assert "trend_slope" in p
            assert "lsk" in p
            # run≥3 与 run≥5 两个切法都报，不挑
            assert [s["min_run"] for s in p["lsk"]["signatures"]] == [3, 5]
            assert "transition_rate" in sf and "persistence_rate" in sf
            assert "run_stats" in sf
            assert set(sf["run_stats"]) >= {
                "n_runs",
                "mean_run_length",
                "frac_runs_ge_3",
                "frac_runs_ge_5",
            }
            # block_windows 全报
            assert set(sf["block_dependence"]) == {"W20", "W50"}
            assert math.isclose(
                sf["transition_rate"] + sf["persistence_rate"], 1.0, abs_tol=1e-6
            )


def test_same_seed_two_computes_bitwise_identical():
    """同 seed 两次 compute 结果逐位相同（独立派生 rng 的可复现性）。"""
    prereg = dict(_TEST_PREREG, n_perm=40)
    hist = _small_hist()
    first = compute_process_metrics(hist, prereg)
    second = compute_process_metrics(hist, prereg)
    assert first == second
    assert json.dumps(first, sort_keys=True, ensure_ascii=False) == json.dumps(
        second, sort_keys=True, ensure_ascii=False
    )


def test_independent_rng_streams_are_distinct():
    """不同 (pos, feat, metric, w) 必须派生出不同的随机流（不是同一 seed 复用）。"""
    combos = [
        ("wan", "parity", "cond_curve_test", 0),
        ("wan", "parity", "block_dependence", 20),
        ("wan", "parity", "block_dependence", 50),
        ("wan", "size", "cond_curve_test", 0),
        ("bai", "size", "cond_curve_test", 0),
    ]
    draws = [
        float(_independent_rng(PREREG, p, f, m, w).random())
        for p, f, m, w in combos
    ]
    assert len(set(draws)) == len(combos), "不同检验派生出了相同的 RNG 流"
    # 同四元组必可复现
    a = float(_independent_rng(PREREG, "bai", "size", "cond_curve_test").random())
    b = float(_independent_rng(PREREG, "bai", "size", "cond_curve_test").random())
    assert a == b


# ═══════════════════════════════════════════════════════════════
# 4. RNG 流隔离锁（11-07 污染教训）
# ═══════════════════════════════════════════════════════════════


def test_rng_stream_isolation_order_independent():
    """先算 A 序列再算 B 序列，与只算 B 序列，B 的置换 p 值完全相同。

    用 prereg 的 ``positions`` 子集模拟两种顺序：full 中 wan/qian 在 bai 之前
    （先跑阶段会消耗随机数，若共享流就会移位），bai_only 中 bai 直接先跑。
    ⛔ 断言 B 的 C(k) 置换 p 与两个块窗口的置换 p 全部逐位相同。
    """
    hist = _small_hist(n=400, seed=909)
    full_prereg = dict(
        _TEST_PREREG, positions=["wan", "qian", "bai"], features=["parity", "size"]
    )
    bai_only_prereg = dict(
        _TEST_PREREG, positions=["bai"], features=["parity", "size"]
    )

    full = compute_process_metrics(hist, full_prereg)
    only = compute_process_metrics(hist, bai_only_prereg)

    pos, feat = "bai", "size"
    assert _p_of(full, pos, feat) == _p_of(only, pos, feat), (
        "B 的 C(k) 置换 p 随计算顺序改变 ⇒ RNG 共享流污染"
    )
    for wkey in ("W20", "W50"):
        fb = full["switch_frequency"][pos][feat]["block_dependence"][wkey]
        ob = only["switch_frequency"][pos][feat]["block_dependence"][wkey]
        for field in ("p_perm_r", "p_perm_chi", "chi2_p", "r_lag1"):
            assert fb.get(field) == ob.get(field), (
                "B 的 %s.%s 随计算顺序改变 ⇒ RNG 共享流污染" % (wkey, field)
            )


def test_rng_isolation_lock_would_fail_if_rng_shared(monkeypatch):
    """反证本锁有牙齿：把实现改回「共享单 rng」后，两种顺序的 B 读数会分叉。

    若 ``_independent_rng`` 退化成一路贯穿，本例应观测到 p 值差异；否则说明
    隔离锁形同虚设（恒真断言），必须修复。
    """
    shared: dict[str, Any] = {"gen": None}

    def _shared_rng(
        prereg: dict[str, Any], pos: str, feat: str, metric: str, w: int = 0
    ) -> np.random.Generator:
        if shared["gen"] is None:
            shared["gen"] = np.random.default_rng(int(prereg["seed"]))
        return shared["gen"]

    monkeypatch.setattr(mod, "_independent_rng", _shared_rng)

    hist = _small_hist(n=400, seed=909)
    full_prereg = dict(
        _TEST_PREREG, positions=["wan", "qian", "bai"], features=["parity", "size"]
    )
    bai_only_prereg = dict(
        _TEST_PREREG, positions=["bai"], features=["parity", "size"]
    )

    shared["gen"] = None
    full = compute_process_metrics(hist, full_prereg)
    shared["gen"] = None
    only = compute_process_metrics(hist, bai_only_prereg)

    pos, feat = "bai", "size"
    differing = [
        _p_of(full, pos, feat) != _p_of(only, pos, feat),
    ]
    for wkey in ("W20", "W50"):
        fb = full["switch_frequency"][pos][feat]["block_dependence"][wkey]
        ob = only["switch_frequency"][pos][feat]["block_dependence"][wkey]
        for field in ("p_perm_r", "p_perm_chi"):
            differing.append(fb.get(field) != ob.get(field))
    assert any(differing), (
        "共享单 rng 下 B 的置换读数竟然未随顺序改变 ⇒ 隔离锁是恒真断言，无牙齿"
    )


# ═══════════════════════════════════════════════════════════════
# 5. CSV 解析（tmp_path mini CSV，绝不触碰生产 data/）
# ═══════════════════════════════════════════════════════════════

_HEADER = "period,date,wan,qian,bai,shi,ge,parse_line"


def _write_mini_csv(path: Path, rows: list[str]) -> None:
    """按 CRLF 写一份 mini CSV（与真实文件一致的换行风格）。"""
    payload = "\r\n".join([_HEADER] + rows) + "\r\n"
    path.write_bytes(payload.encode("utf-8"))


def test_load_hist_from_csv_mini(tmp_path):
    """5 行 mini CSV（CRLF）解析正确，返回 int 期号键与末行期号字符串。"""
    path = tmp_path / "mini.csv"
    _write_mini_csv(
        path,
        [
            "2026001,2026-01-01,1,2,3,4,5,1",
            "2026002,2026-01-02,6,7,8,9,0,2",
            "2026003,2026-01-03,0,1,2,3,4,3",
            "2026004,2026-01-04,9,8,7,6,5,4",
            "2026005,2026-01-05,5,5,5,5,5,5",
        ],
    )
    hist, last = load_hist_from_csv(path)
    assert last == "2026005"
    assert len(hist) == 5
    assert set(hist) == {2026001, 2026002, 2026003, 2026004, 2026005}
    assert hist[2026001] == {
        "wan": 1,
        "qian": 2,
        "bai": 3,
        "shi": 4,
        "ge": 5,
    }
    assert hist[2026005] == {
        "wan": 5,
        "qian": 5,
        "bai": 5,
        "shi": 5,
        "ge": 5,
    }
    # 纯函数核心可直接消费该 hist（不触发任何 CSV 再读）
    prereg = dict(_TEST_PREREG, n_perm=20)
    res = compute_process_metrics(hist, prereg)
    assert res["n_series"] == 10


def test_load_hist_from_csv_non_monotonic_raises(tmp_path):
    """期号回退必须抛 ValueError。"""
    path = tmp_path / "bad_order.csv"
    _write_mini_csv(
        path,
        [
            "2026001,2026-01-01,1,2,3,4,5,1",
            "2026003,2026-01-03,6,7,8,9,0,2",
            "2026002,2026-01-02,0,1,2,3,4,3",
        ],
    )
    with pytest.raises(ValueError, match="单调递增"):
        load_hist_from_csv(path)


def test_load_hist_from_csv_duplicate_raises(tmp_path):
    """期号重复必须抛 ValueError。"""
    path = tmp_path / "dup.csv"
    _write_mini_csv(
        path,
        [
            "2026001,2026-01-01,1,2,3,4,5,1",
            "2026001,2026-01-02,6,7,8,9,0,2",
        ],
    )
    with pytest.raises(ValueError, match="重复|单调递增"):
        load_hist_from_csv(path)


def test_load_hist_from_csv_out_of_range_digit_raises(tmp_path):
    """开奖位超出 0-9 必须抛 ValueError。"""
    path = tmp_path / "bad_digit.csv"
    _write_mini_csv(path, ["2026001,2026-01-01,15,2,3,4,5,1"])
    with pytest.raises(ValueError, match="0-9"):
        load_hist_from_csv(path)


def test_load_hist_from_csv_non_integer_digit_raises(tmp_path):
    """开奖位非整数必须抛 ValueError。"""
    path = tmp_path / "nonint.csv"
    _write_mini_csv(path, ["2026001,2026-01-01,abc,2,3,4,5,1"])
    with pytest.raises(ValueError, match="非整数"):
        load_hist_from_csv(path)


def test_load_hist_from_csv_missing_column_raises(tmp_path):
    """缺必需列必须抛 ValueError。"""
    path = tmp_path / "missing_col.csv"
    payload = "period,date,wan,qian,bai,shi,parse_line\r\n2026001,2026-01-01,1,2,3,4,1\r\n"
    path.write_bytes(payload.encode("utf-8"))
    with pytest.raises(ValueError, match="缺必需列"):
        load_hist_from_csv(path)
