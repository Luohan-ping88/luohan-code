"""max-statistic 门控（gate_mode="max" / "legacy"）的单元测试。

覆盖 src/core/adaptive/signal_gate.py 2026-10-24 改造：
- ``_cell_z``                : 标准化超额的有符号语义
- ``_normalize_gate_mode``   : 合法直通 / 非法告警回退
- ``_mde_pp``                : 解析式 MDE 口径
- ``evaluate_signal_gate``   : 默认门控 = max；新增字段齐备；确定性
- 判定不变量                : max ⇒ verdict ⇔ p_max<alpha；legacy ⇒ verdict ⇔ fdr_edge∧perm_passed
- ``NO_DATA`` 路径           : 与正常路径同构
- ``_max_stat_null``         : 零分布形状与确定性

设计原则：统计性断言一律**放宽**（只断言「不可能被正确实现违反」的性质），
避免把测试变成脆弱的蒙特卡洛复现——精确的 FPR/功效数字由
``scripts/validate_max_gate.py`` 负责产出。
"""

import numpy as np
import pytest

from src.core.adaptive import signal_gate as sg


# ----------------------------------------------------------------------
# 合成数据构造
# ----------------------------------------------------------------------
def _make_pairs(
    n: int = 160,
    seed: int = 7,
    delta: float = 0.0,
    planted: tuple[str, ...] = (),
    score_lo: float = 0.02,
    score_hi: float = 0.20,
) -> list[tuple[int, float, dict[str, int]]]:
    """构造合成 pairs：score 与 hit 独立，hit ~ Bernoulli(0.8+delta on planted)。

    score 刻意落在 0.02~0.20（与真实信号分同量级），以保证生产默认阈值网格
    ``[0.55..0.75]`` 无有效格 → 走 ``_derive_grid`` 分位回退分支（生产实际路径）。

    Args:
        n: 期数。
        seed: 随机种子。
        delta: 植入效应。
        planted: 被植入的位置。
        score_lo: 信号分下界。
        score_hi: 信号分上界。

    Returns:
        合成 pairs 列表。
    """
    rng = np.random.default_rng(seed)
    s = rng.uniform(score_lo, score_hi, size=n)
    probs = {pos: 0.8 + (delta if pos in planted else 0.0) for pos in sg.POSITIONS}
    u = {pos: rng.random(n) for pos in sg.POSITIONS}
    return [(i, float(s[i]), {pos: int(u[pos][i] < probs[pos]) for pos in sg.POSITIONS}) for i in range(n)]


# ----------------------------------------------------------------------
# _cell_z
# ----------------------------------------------------------------------
class TestCellZ:
    def test_exact_value(self):
        # n=100, p0=0.8 ⇒ mean=80, sd=4 ⇒ k=84 时 z=1.0
        assert sg._cell_z(84, 100, 0.8) == pytest.approx(1.0)

    def test_zero_at_baseline(self):
        assert sg._cell_z(80, 100, 0.8) == pytest.approx(0.0)

    def test_signed_not_absolute(self):
        # 低于基线必须给负 z —— 否则「显著低于基线」会被误当成 edge
        assert sg._cell_z(70, 100, 0.8) < 0.0
        assert sg._cell_z(90, 100, 0.8) > 0.0

    def test_degenerate_inputs(self):
        assert sg._cell_z(0, 0, 0.8) == 0.0
        assert sg._cell_z(5, 10, 0.0) == 0.0
        assert sg._cell_z(5, 10, 1.0) == 0.0


# ----------------------------------------------------------------------
# _normalize_gate_mode
# ----------------------------------------------------------------------
class TestNormalizeGateMode:
    def test_valid_passthrough(self):
        assert sg._normalize_gate_mode("max") == sg.GATE_MODE_MAX
        assert sg._normalize_gate_mode("legacy") == sg.GATE_MODE_LEGACY
        assert sg._normalize_gate_mode(" LEGACY ") == sg.GATE_MODE_LEGACY

    def test_default_is_max(self):
        assert sg.DEFAULT_GATE_MODE == "max"
        assert sg._normalize_gate_mode(None) == "max"

    def test_invalid_falls_back_with_warning(self, caplog):
        with caplog.at_level("WARNING"):
            assert sg._normalize_gate_mode("typo") == sg.GATE_MODE_MAX
        assert "未知 gate_mode" in caplog.text


# ----------------------------------------------------------------------
# _mde_pp
# ----------------------------------------------------------------------
class TestMdePp:
    def test_formula(self):
        # (1.6448536+0.8416212)*sqrt(0.8*0.2/207)*100 = 6.913 pp
        assert sg._mde_pp(0.8, 207) == pytest.approx(6.913, abs=1e-2)

    def test_scales_with_sqrt_n(self):
        a = sg._mde_pp(0.8, 100)
        b = sg._mde_pp(0.8, 400)
        assert a == pytest.approx(2.0 * b, rel=1e-9)

    def test_none_and_zero(self):
        assert sg._mde_pp(0.8, None) is None
        assert sg._mde_pp(0.8, 0) is None


# ----------------------------------------------------------------------
# _max_stat_null
# ----------------------------------------------------------------------
class TestMaxStatNull:
    @staticmethod
    def _fixture():
        pairs = _make_pairs(n=160, seed=3)
        pos_data = sg._build_pos_data(pairs)
        cells, _pvals, _grid = sg._resolve_cells(pos_data, [0.55, 0.60, 0.65, 0.70, 0.75], 50, 0.8)
        return cells, pos_data

    def test_shape_and_determinism(self):
        cells, pos_data = self._fixture()
        assert cells, "合成数据应产出至少 1 个有效格"
        a = sg._max_stat_null(cells, pos_data, 0.8, 200, 20260814)
        b = sg._max_stat_null(cells, pos_data, 0.8, 200, 20260814)
        assert a.shape == (200,)
        assert np.array_equal(a, b), "同种子必须逐元素相同"

    def test_seed_changes_stream(self):
        cells, pos_data = self._fixture()
        a = sg._max_stat_null(cells, pos_data, 0.8, 200, 1)
        b = sg._max_stat_null(cells, pos_data, 0.8, 200, 2)
        assert not np.array_equal(a, b)

    def test_null_is_centered_above_zero(self):
        # 取 max 必然抬高端点：中位数应明显 > 0（否则说明没在做 max，或基线写错）
        cells, pos_data = self._fixture()
        null = sg._max_stat_null(cells, pos_data, 0.8, 600, 20260814)
        assert float(np.median(null)) > 0.5
        assert float(np.median(null)) < 4.0

    def test_cell_counts_are_binomial(self):
        # 单格、满样本 ⇒ null 的均值应≈0、方差应≈1（z 的标准化必须自洽）
        pairs = _make_pairs(n=200, seed=5)
        pos_data = sg._build_pos_data(pairs)
        cells = [("wan", -1.0e9, 200, 160, 0.8, 1.0)]
        null = sg._max_stat_null(cells, pos_data, 0.8, 2000, 20260814)
        assert abs(float(null.mean())) < 0.15
        assert 0.85 < float(null.std()) < 1.15


# ----------------------------------------------------------------------
# mid-p 校准（2026-10-23）：并列折半 + 相对旧「+1 校正」的严格单调性
# ----------------------------------------------------------------------
class TestMidP:
    """``p_max`` 必须按 mid-p 口径计算。

    背景：max_z 是离散统计量，零分布与观测量并列率可达 ~7%；把并列全计在拒绝侧
    会让 α_eff 只有名义值的 2/3（实测 FPR 0.0336 vs 名义 0.05）。本组测试把
    **公式本身**钉死（而不是钉某个随机数的结果），并锁住一条解析性质：
    ``p_old − p_new = (0.5 + 0.5·n_eq)/(1 + n_sim) > 0`` ⇒ mid-p 的 p 值恒更小，
    判定只能由「未检出」翻为「检出」，反向为 0（此性质是「校准不会损失功效」的依据）。
    """

    @staticmethod
    def _patch_null(monkeypatch, values: list[float]):
        """把零分布替换成给定数组，使 p 值公式可被精确断言。"""

        def _fake_null(*_args, **_kwargs):
            return np.asarray(values, dtype=float)

        monkeypatch.setattr(sg, "_max_stat_null", _fake_null)

    def test_formula_matches_midp_with_ties(self, monkeypatch):
        """零分布里 3 个严格大于观测量、4 个严格等于 ⇒ p 必须 = (0.5+3+0.5*4)/11。"""
        pairs = _make_pairs(n=200, seed=11)
        pos_data = sg._build_pos_data(pairs)
        cells, _pv, _g = sg._resolve_cells(pos_data, [0.55, 0.60, 0.65, 0.70, 0.75], 50, 0.8)
        assert cells, "合成数据应产出至少 1 个有效格"
        # 先用生产算法把观测量算出来，再据此摆零分布 —— 这样「3 大于 / 4 等于」是精确的
        ms = float(max(sg._cell_z(k, n, 0.8) for (_p, _t, n, k, _r, _q) in cells))
        null_values = [ms + 1.0, ms + 2.0, ms + 3.0, ms, ms, ms, ms, ms - 1.0, ms - 2.0, ms - 3.0]
        self._patch_null(monkeypatch, null_values)

        res = sg.evaluate_signal_gate(pairs, n_sim=10, gate_mode="max")
        assert res["max_stat"] == pytest.approx(ms)
        expected = (0.5 + 3 + 0.5 * 4) / (1.0 + 10)
        assert res["p_max"] == pytest.approx(expected, abs=1e-12)

    def test_ties_are_halved_not_fully_counted(self, monkeypatch):
        # 零分布**全部**等于观测量（极端并列）⇒ p = (0.5 + 0 + 0.5*n)/(1+n) ≈ 0.5，
        # 而不是旧写法的 (1+n)/(1+n) = 1.0。
        n = 40
        pairs = _make_pairs(n=200, seed=12)
        pos_data = sg._build_pos_data(pairs)
        cells, _pv, _g = sg._resolve_cells(pos_data, [0.55, 0.60, 0.65, 0.70, 0.75], 50, 0.8)
        assert cells
        ms = float(max(sg._cell_z(k, nsub, 0.8) for (_p, _t, nsub, k, _r, _q) in cells))
        self._patch_null(monkeypatch, [ms] * n)
        res = sg.evaluate_signal_gate(pairs, n_sim=n, gate_mode="max")
        assert res["max_stat"] == pytest.approx(ms)
        assert res["p_max"] == pytest.approx((0.5 + 0.5 * n) / (1.0 + n), abs=1e-12)

    def test_p_is_strictly_positive(self, monkeypatch):
        # 全部零分布都远小于观测量 ⇒ n_gt=n, n_eq=0 ⇒ p=(0.5+n)/(1+n) < 1 且 > 0
        self._patch_null(monkeypatch, [-9.0] * 30)
        pairs = _make_pairs(n=200, seed=13)
        res = sg.evaluate_signal_gate(pairs, n_sim=30, gate_mode="max")
        assert 0.0 < res["p_max"] < 1.0, "mid-p 必须保留 '+1 校正' 那半格，使 p 严格落在开区间"

    def test_monotone_versus_plus_one_correction(self):
        """对同一批数据，mid-p 的 p 值必须**恒小于**旧「+1 校正」写法。

        这条是解析恒等式 ``p_old − p_new = (0.5 + 0.5·n_eq)/(1 + n_sim) > 0`` 的实测印证：
        它保证本次校准**只可能**增加检出、不可能减少 ⇒ 功效不会因校准而下降。
        """
        for seed in (21, 22, 23, 24, 25):
            pairs = _make_pairs(n=200, seed=seed)
            res = sg.evaluate_signal_gate(pairs, n_sim=600, gate_mode="max", seed=99)
            max_stat = float(res["max_stat"])
            pos_data = sg._build_pos_data(pairs)
            cells, _pv, _g = sg._resolve_cells(pos_data, [0.55, 0.60, 0.65, 0.70, 0.75], 50, 0.8)
            null = sg._max_stat_null(cells, pos_data, 0.8, 600, 99)
            n_sim = null.size
            p_old = (1.0 + int(np.sum(null >= max_stat))) / (1.0 + n_sim)
            p_new = float(res["p_max"])
            gap = (0.5 + 0.5 * int(np.sum(null == max_stat))) / (1.0 + n_sim)
            assert p_old - p_new == pytest.approx(gap, abs=1e-12)
            assert p_new < p_old, "mid-p 的 p 值必须严格小于旧写法（否则会变成收紧口径）"


# ----------------------------------------------------------------------
# evaluate_signal_gate：默认模式与字段
# ----------------------------------------------------------------------
NEW_FIELDS = (
    "gate_mode",
    "p_max",
    "max_stat",
    "null_q95",
    "n_sim",
    "mde_pp",
    "edge_detected",
    "mde_basis_n",
    "mde_pp_at_n_periods",
    "threshold_grid_used",
)


class TestEvaluateDefaults:
    def test_default_gate_is_max(self):
        res = sg.evaluate_signal_gate(_make_pairs(n=160, seed=11), n_sim=300)
        assert res["gate_mode"] == sg.GATE_MODE_MAX
        assert res["n_sim"] == 300
        assert res["p_max"] is not None
        assert res["max_stat"] is not None
        assert res["null_q95"] is not None
        for key in NEW_FIELDS:
            assert key in res, f"结果字典缺字段 {key}"

    def test_required_outputs_preserved(self):
        res = sg.evaluate_signal_gate(_make_pairs(n=160, seed=12), n_sim=300)
        cell = res["best_cell"]
        assert cell is not None
        for key in ("position", "threshold", "n", "k", "rate", "baseline", "p", "adj_p"):
            assert key in cell, f"best_cell 缺字段 {key}"
        assert cell["position"] in sg.POSITIONS
        assert res["n_cells"] > 0
        assert res["n_periods"] == 160

    def test_p_max_in_open_unit_interval(self):
        res = sg.evaluate_signal_gate(_make_pairs(n=160, seed=13), n_sim=300)
        # +1 校正 ⇒ p 严格 > 0 且 ≤ 1
        assert 0.0 < res["p_max"] <= 1.0
        assert res["p_max"] == pytest.approx(round(res["p_max"] * 301) / 301, rel=1e-12)

    def test_max_stat_equals_best_cell_z(self):
        res = sg.evaluate_signal_gate(_make_pairs(n=160, seed=14), n_sim=300)
        cell = res["best_cell"]
        assert res["max_stat"] == pytest.approx(sg._cell_z(cell["k"], cell["n"], cell["baseline"]))

    def test_mde_basis_is_largest_cell(self):
        res = sg.evaluate_signal_gate(_make_pairs(n=160, seed=15), n_sim=300)
        assert res["mde_basis_n"] == res["best_cell"]["n"] or res["mde_basis_n"] >= res["best_cell"]["n"]
        assert res["mde_pp"] == pytest.approx(sg._mde_pp(0.8, res["mde_basis_n"]))
        assert res["mde_pp_at_n_periods"] == pytest.approx(sg._mde_pp(0.8, 160))
        # 子集化 ⇒ 参考 n 小于总期数 ⇒ 解析 MDE 更大
        assert res["mde_pp"] > res["mde_pp_at_n_periods"]

    def test_threshold_grid_used_reports_fallback(self):
        # 生产默认网格对 0.02~0.20 的分数一定无有效格 ⇒ 必须报出回退后的网格
        res = sg.evaluate_signal_gate(_make_pairs(n=160, seed=16), n_sim=300)
        assert res["threshold_grid_used"] != [0.55, 0.60, 0.65, 0.70, 0.75]
        assert res["threshold_grid_used"] == sorted(res["threshold_grid_used"])

    def test_n_sim_override_from_call(self):
        low = sg.evaluate_signal_gate(_make_pairs(n=160, seed=17), n_sim=100)
        high = sg.evaluate_signal_gate(_make_pairs(n=160, seed=17), n_sim=500)
        assert low["n_sim"] == 100
        assert high["n_sim"] == 500
        # 分辨率不同 ⇒ p 的粒度不同，但统计量本身（给定 score 与标签）不变
        assert low["max_stat"] == pytest.approx(high["max_stat"])


# ----------------------------------------------------------------------
# 判定不变量
# ----------------------------------------------------------------------
class TestDecisionInvariants:
    def test_max_mode_verdict_follows_p_max(self):
        for seed in (21, 22, 23, 24):
            res = sg.evaluate_signal_gate(_make_pairs(n=180, seed=seed), alpha=0.05, n_sim=400)
            expected = sg.VERDICT_EDGE if res["p_max"] < 0.05 else sg.VERDICT_BELOW_GATE
            assert res["verdict"] == expected
            assert res["edge_detected"] == (res["verdict"] == sg.VERDICT_EDGE)

    def test_max_mode_ignores_legacy_perm_gate(self):
        # max 模式下 perm 字段只作占位，不承载判定
        res = sg.evaluate_signal_gate(_make_pairs(n=160, seed=25), n_sim=300)
        assert res["perm"]["p_perm"] is None
        assert res["perm"]["perm_passed"] is None

    def test_legacy_mode_reproduces_double_gate(self):
        for seed in (31, 32, 33):
            res = sg.evaluate_signal_gate(
                _make_pairs(n=200, seed=seed), gate_mode="legacy", n_perm=100, alpha=0.05
            )
            assert res["gate_mode"] == sg.GATE_MODE_LEGACY
            assert res["p_max"] is None
            expect_edge = bool(res["fdr_edge"] and res["perm"]["perm_passed"])
            assert res["edge_detected"] == expect_edge
            assert res["verdict"] == (sg.VERDICT_EDGE if expect_edge else sg.VERDICT_BELOW_GATE)

    def test_legacy_perm_passed_is_bool(self):
        res = sg.evaluate_signal_gate(_make_pairs(n=200, seed=34), gate_mode="legacy", n_perm=60)
        assert isinstance(res["perm"]["p_perm"], float)
        assert isinstance(res["perm"]["perm_passed"], bool)


# ----------------------------------------------------------------------
# 确定性
# ----------------------------------------------------------------------
class TestDeterminism:
    def test_two_runs_identical_fields(self):
        pairs = _make_pairs(n=200, seed=41, delta=0.08, planted=("wan",))
        a = sg.evaluate_signal_gate(pairs, n_sim=500)
        b = sg.evaluate_signal_gate(pairs, n_sim=500)
        for key in ("verdict", "best_cell", "p_max", "max_stat", "null_q95", "n_sim", "mde_pp"):
            assert a[key] == b[key], f"{key} 不可复现"

    def test_seed_only_moves_the_null_distribution(self):
        """种子只影响零分布，不影响统计量本身。

        注意：**不能**断言 ``null_q95`` 随种子变化 —— 当格子 n 较小（如 64）时，
        z 的取值是 1/sqrt(n*p0*q0) 的整数倍，null_max 高度离散（大量并列），
        95% 分位的线性插值会落在同一对并列值上，不同种子给出同一个数。
        因此这里直接比对零分布**数组**。
        """
        pairs = _make_pairs(n=200, seed=42)
        a = sg.evaluate_signal_gate(pairs, n_sim=500, seed=1)
        b = sg.evaluate_signal_gate(pairs, n_sim=500, seed=2)
        assert a["max_stat"] == b["max_stat"], "统计量只依赖数据，不应随种子变"
        pos_data = sg._build_pos_data(pairs)
        cells, _pv, _grid = sg._resolve_cells(pos_data, [0.55, 0.60, 0.65, 0.70, 0.75], 50, 0.8)
        na = sg._max_stat_null(cells, pos_data, 0.8, 500, 1)
        nb = sg._max_stat_null(cells, pos_data, 0.8, 500, 2)
        assert not np.array_equal(na, nb), "不同种子应产生不同零分布"


# ----------------------------------------------------------------------
# NO_DATA 路径
# ----------------------------------------------------------------------
class TestNoData:
    def test_no_data_is_structured(self):
        # 期数 60，min_n=50 ⇒ 分位网格最低档只有 ~24 期 ⇒ 所有格被过滤
        res = sg.evaluate_signal_gate(_make_pairs(n=60, seed=51), min_n=50, n_sim=200)
        assert res["verdict"] == "NO_DATA"
        assert res["best_cell"] is None
        assert res["p_max"] is None
        assert res["max_stat"] is None
        assert res["edge_detected"] is False
        assert res["n_cells"] == 0
        assert res["n_periods"] == 60
        for key in NEW_FIELDS:
            assert key in res

    def test_no_data_legacy_n_sim_zero(self):
        res = sg.evaluate_signal_gate(_make_pairs(n=60, seed=52), min_n=50, gate_mode="legacy")
        assert res["n_sim"] == 0
        assert res["gate_mode"] == sg.GATE_MODE_LEGACY


# ----------------------------------------------------------------------
# 兼容性
# ----------------------------------------------------------------------
class TestBackwardCompat:
    def test_positional_signature_unchanged(self):
        # 旧调用方式（7 个位置参数）必须仍然可用，且落到新默认口径
        pairs = _make_pairs(n=160, seed=61)
        res = sg.run_signal_gate_evaluation(pairs, 0.8, [0.55, 0.60, 0.65, 0.70, 0.75], 0.05, 50, 50, 1)
        assert res["gate_mode"] == sg.GATE_MODE_MAX
        assert res["n_periods"] == 160
        assert "verdict" in res

    def test_verdict_constants_exported(self):
        assert sg.VERDICT_EDGE == "EDGE_DETECTED"
        assert sg.VERDICT_BELOW_GATE == "BELOW_GATE"
        assert sg.normalize_verdict("NO_EDGE") == sg.VERDICT_BELOW_GATE
