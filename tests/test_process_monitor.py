"""过程监控核心模块单元测试。

全部使用合成 i.i.d. 数据（固定 seed）与 tmp_path / 内存数据，
不读写任何生产台账 / 状态文件 / 生产历史文件。
"""

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.core.monitoring.process_monitor import (
    _ewma_z,
    audit_input_data,
    calibrate_kl_max_null,
    calibrate_kl_thresholds,
    calibrate_scan_null,
    chi2_scan_max,
    compute_derived_stats,
    cusum_alarms,
    dirichlet_kl_series,
    ewma_alarms,
    load_history,
    local_scan_section,
    min_detectable_effect,
    run_process_monitor,
)


# ---- compute_derived_stats ---------------------------------------------
class TestComputeDerivedStats:
    """衍生统计量已知值校验（手工计算对照）。"""

    def test_known_values(self):
        # 2026253 期: 8 9 3 5 1
        stats = compute_derived_stats([8, 9, 3, 5, 1])
        assert stats["sum"] == 26.0
        assert stats["span"] == 8.0
        assert stats["odd_count"] == 4.0  # 9,3,5,1
        # 两两差: 1,5,3,7,6,4,8,2,2,4 -> 去重 {1,2,3,4,5,6,7,8} = 8
        assert stats["ac_value"] == 8.0

    def test_all_same_digits(self):
        stats = compute_derived_stats([3, 3, 3, 3, 3])
        assert stats["span"] == 0.0
        assert stats["ac_value"] == 1.0  # 唯一差值 0
        assert stats["odd_count"] == 5.0

    def test_rejects_wrong_length(self):
        with pytest.raises(ValueError):
            compute_derived_stats([1, 2, 3])

    def test_rejects_out_of_range(self):
        with pytest.raises(ValueError):
            compute_derived_stats([1, 2, 3, 4, 10])


# ---- CUSUM / EWMA 在纯随机下的误报标定 -----------------------------------
class TestSpcFalseAlarmCalibration:
    def test_cusum_false_alarm_rate_iid(self):
        rng = np.random.default_rng(12345)
        n_runs, seq_len, baseline_n, eval_len = 40, 2000, 1000, 1000
        total_episodes = 0
        for _ in range(n_runs):
            series = rng.normal(0.0, 1.0, size=seq_len)
            alarms = cusum_alarms(series, baseline_n)
            assert all(i >= baseline_n for i in alarms)
            total_episodes += len(alarms)
        rate_per_point = total_episodes / (n_runs * eval_len)
        # CUSUM(h=5,k=0.5) 对 N(0,1) 零假设 ARL>>1000，每点误报率应远小于 0.002
        assert rate_per_point < 0.002

    def test_ewma_false_alarm_rate_iid(self):
        rng = np.random.default_rng(54321)
        n_runs, seq_len, baseline_n, eval_len = 40, 2000, 1000, 1000
        total_episodes = 0
        for _ in range(n_runs):
            series = rng.normal(0.0, 1.0, size=seq_len)
            alarms = ewma_alarms(series, baseline_n)
            assert all(i >= baseline_n for i in alarms)
            total_episodes += len(alarms)
        rate_per_point = total_episodes / (n_runs * eval_len)
        # EWMA(lam=0.2, 3σ) 零假设下实测每点误报率约 0.0026（本 seed 确定性复现），
        # 断言其量级远小于 0.005（即每千点少于 5 个告警回合）
        assert rate_per_point < 0.005

    def test_cusum_detects_mean_shift(self):
        rng = np.random.default_rng(999)
        baseline = rng.normal(0.0, 1.0, size=2000)
        drifted = rng.normal(1.5, 1.0, size=500)  # 1.5σ 持续漂移
        alarms = cusum_alarms(np.concatenate([baseline, drifted]), 2000)
        assert any(i >= 2000 for i in alarms)

    def test_ewma_detects_mean_shift(self):
        rng = np.random.default_rng(888)
        baseline = rng.normal(0.0, 1.0, size=2000)
        drifted = rng.normal(1.5, 1.0, size=500)
        alarms = ewma_alarms(np.concatenate([baseline, drifted]), 2000)
        assert any(i >= 2000 for i in alarms)


# ---- KL 均匀性 ----------------------------------------------------------
class TestDirichletKL:
    def test_uniform_calibration_over99_fraction(self):
        # 合成 i.i.d. 序列在 99 分位阈下的超阈比例应约 1%（容差内）
        seq_len, window, n_mc = 5000, 200, 50
        thr = calibrate_kl_thresholds(seq_len, window, n_mc=n_mc, seed=20260921)
        rng = np.random.default_rng(424242)
        kl = np.asarray(dirichlet_kl_series(rng.integers(0, 10, size=seq_len), window))
        frac = float(np.mean(kl > thr["p99"]))
        assert 0.0 <= frac <= 0.03

    def test_kl_series_length_and_nonnegative(self):
        rng = np.random.default_rng(1)
        seq = rng.integers(0, 10, size=1500)
        kl = dirichlet_kl_series(seq, window=300)
        assert len(kl) == 1500 - 300 + 1
        assert all(v >= 0.0 for v in kl)

    def test_kl_rejects_bad_window(self):
        seq = [1, 2, 3, 4, 5]
        with pytest.raises(ValueError):
            dirichlet_kl_series(seq, window=10)

    def test_kl_rejects_out_of_range_digits(self):
        with pytest.raises(ValueError):
            dirichlet_kl_series([0, 1, 2, 3, 11], window=3)


# ---- 漂移注入：cusum / ewma / KL 三者必须全部检出 --------------------------
class TestDriftDetection:
    def test_digit9_weight_drift_detected_by_all_three(self):
        """位 0 数字 9 权重漂移（0.10 -> 0.40，+30 个百分点）持续 500 期。

        功效说明（数学事实）：若按相对 +30%（0.10 -> 0.13）注入，500 期
        样本的 KL 总证据仅约 2.3 nats（0.0046 nats/期 × 500），低于 1% 显
        著性所需的 ln(1/0.01)≈4.6 nats，KL 检验功效仅约 15%，无法稳定检
        出；故本测试按 +30 个百分点注入以保证三个检测器均具备充分功效。
        """
        rng = np.random.default_rng(20260921)
        n_base, n_drift = 5500, 500
        base_digits = rng.integers(0, 10, size=n_base)
        drift_p = np.asarray([0.6 / 9] * 9 + [0.4], dtype=float)
        drift_p = drift_p / drift_p.sum()  # 数字 9 权重 0.10 -> 0.40，消除浮点求和误差
        drift_digits = rng.choice(10, size=n_drift, p=drift_p)
        digits = np.concatenate([base_digits, drift_digits])
        n_total = n_base + n_drift

        # 1) KL（window=1000）：末段窗口应显著超过合成 99 分位阈值
        thr = calibrate_kl_thresholds(n_total, 1000, n_mc=50, seed=314159)
        kl = np.asarray(dirichlet_kl_series(digits, window=1000))
        drift_region = kl[n_base - 1000:]  # 含漂移数字的窗口
        assert float(drift_region.max()) > thr["p99"]
        assert int(np.sum(drift_region > thr["p99"])) > 50

        # 1b) 新判据（判定主据）：整序列 kl_max 应达到 null kl_max 分布 p99 → anomaly
        kl_max_null = calibrate_kl_max_null(n_total, 1000, n_mc=50, seed=271828)
        assert float(kl.max()) >= kl_max_null["p99"]

        # 2) CUSUM：对数字 9 的滑窗(200)计数序列应告警于漂移段
        count_win = 200
        is_nine = (digits == 9).astype(float)
        cum = np.concatenate([[0.0], np.cumsum(is_nine)])
        count_series = cum[count_win:] - cum[:-count_win]  # (n_total-200+1,)
        baseline_n_counts = n_base - count_win + 1
        cusum_idx = cusum_alarms(count_series, baseline_n_counts)
        assert any(i >= baseline_n_counts for i in cusum_idx)

        # 3) EWMA：同一计数序列应告警于漂移段
        ewma_idx = ewma_alarms(count_series, baseline_n_counts)
        assert any(i >= baseline_n_counts for i in ewma_idx)


# ---- audit_input_data ---------------------------------------------------
class TestAuditInputData:
    @staticmethod
    def _rec(period, digits=(1, 2, 3, 4, 5)):
        return {
            "period": period,
            "date": "2004-11-%02d" % (period % 100),
            "digits": list(digits),
            "sales": 1000,
            "winners": 1,
            "pool": 100000,
        }

    def test_clean_data(self):
        records = [self._rec(2004001 + i) for i in range(5)]
        result = audit_input_data(records)
        assert result["is_clean"] is True
        assert result["n_gaps"] == 0
        assert result["n_duplicates"] == 0

    def test_gap_detected(self):
        records = [self._rec(2004001), self._rec(2004002), self._rec(2004005)]
        result = audit_input_data(records)
        assert result["n_gaps"] == 1
        assert result["gaps"][0]["after_period"] == 2004002
        assert result["gaps"][0]["missing_estimate"] == 2
        assert result["is_clean"] is False

    def test_duplicate_detected(self):
        records = [self._rec(2004001), self._rec(2004002), self._rec(2004002)]
        result = audit_input_data(records)
        assert result["n_duplicates"] == 1
        assert result["duplicates"][0]["period"] == 2004002
        assert result["is_clean"] is False

    def test_digit_out_of_range_detected(self):
        records = [self._rec(2004001, digits=(10, 1, 2, 3, 4))]
        result = audit_input_data(records)
        assert result["n_digit_violations"] == 1
        assert result["is_clean"] is False

    def test_missing_field_detected(self):
        rec = self._rec(2004001)
        del rec["sales"]
        result = audit_input_data([rec])
        assert result["n_missing_fields"] == 1
        assert result["missing_fields"][0]["missing"] == ["sales"]
        assert result["is_clean"] is False

    def test_year_rollover_not_a_gap(self):
        records = [self._rec(2004366), self._rec(2005001)]
        result = audit_input_data(records)
        assert result["n_gaps"] == 0


# ---- load_history -------------------------------------------------------
class TestLoadHistory:
    def _write(self, tmp_path, lines):
        path = tmp_path / "history.txt"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return str(path)

    def test_valid_parse(self, tmp_path):
        path = self._write(
            tmp_path,
            [
                "2004001 2004-11-14 9 2 8 8 2 271814 1 100000",
                "2004002 2004-11-16 1 7 3 8 7 241496 3 100000",
            ],
        )
        records = load_history(path)
        assert len(records) == 2
        assert records[0]["period"] == 2004001
        assert records[0]["date"] == "2004-11-14"
        assert records[0]["digits"] == [9, 2, 8, 8, 2]
        assert records[0]["sales"] == 271814
        assert records[0]["winners"] == 1
        assert records[0]["pool"] == 100000

    def test_corrupt_line_raises(self, tmp_path):
        path = self._write(
            tmp_path,
            [
                "2004001 2004-11-14 9 2 8 8 2 271814 1 100000",
                "badline",
            ],
        )
        with pytest.raises(ValueError):
            load_history(path)

    def test_non_increasing_period_raises(self, tmp_path):
        path = self._write(
            tmp_path,
            [
                "2004002 2004-11-14 9 2 8 8 2 271814 1 100000",
                "2004001 2004-11-15 1 7 3 8 7 241496 3 100000",
            ],
        )
        with pytest.raises(ValueError):
            load_history(path)

    def test_digit_out_of_range_raises(self, tmp_path):
        path = self._write(
            tmp_path,
            ["2004001 2004-11-14 9 2 8 8 12 271814 1 100000"],
        )
        with pytest.raises(ValueError):
            load_history(path)

    def test_duplicate_period_raises(self, tmp_path):
        path = self._write(
            tmp_path,
            [
                "2004001 2004-11-14 9 2 8 8 2 271814 1 100000",
                "2004001 2004-11-15 1 7 3 8 7 241496 3 100000",
            ],
        )
        with pytest.raises(ValueError):
            load_history(path)


# ---- run_process_monitor 冒烟 -------------------------------------------
class TestRunProcessMonitor:
    def test_smoke_small_synthetic(self):
        rng = np.random.default_rng(777)
        n = 800
        records = []
        for i in range(n):
            records.append(
                {
                    "period": 2004001 + i,
                    "date": "2004-01-01",
                    "digits": [int(d) for d in rng.integers(0, 10, size=5)],
                    "sales": 100000,
                    "winners": 1,
                    "pool": 100000,
                }
            )
        result = run_process_monitor(
            records, baseline_n=400, window=100, n_mc_spc=5, n_mc_kl=10, seed=42
        )
        assert result["process_status"] in ("normal", "watch", "anomaly")
        assert result["data_audit"]["is_clean"] is True
        assert result["n_records"] == n
        for stat in ("sum", "span", "odd_count", "ac_value"):
            assert "cusum" in result["spc_charts"][stat]
            assert "ewma" in result["spc_charts"][stat]
        for pos in ("wan", "qian", "bai", "shi", "ge"):
            assert "n_over_p99" in result["uniformity_kl"][pos]
        assert "overall_conclusion" in result

    def test_empty_history_raises(self):
        with pytest.raises(ValueError):
            run_process_monitor([])


# ---- 判定判据回归（QA 复审后新增） ---------------------------------------
class TestVerdictRegression:
    """分位数判定规则端到端回归（判据先于数据固定）。"""

    @staticmethod
    def _make_history(digits_matrix, start_period=2004001):
        return [
            {
                "period": start_period + i,
                "date": "2004-01-01",
                "digits": [int(d) for d in row],
                "sales": 100000,
                "winners": 1,
                "pool": 100000,
            }
            for i, row in enumerate(digits_matrix)
        ]

    def test_ewma_z_matches_naive_recursion(self):
        """向量化 _ewma_z 必须与逐点递推等价（重构保护）。"""
        rng = np.random.default_rng(2)
        scores = rng.normal(size=1500)
        lam = 0.2
        z_naive = np.empty(1500)
        z_prev = 0.0
        for i in range(1500):
            z_prev = lam * scores[i] + (1.0 - lam) * z_prev
            z_naive[i] = z_prev
        assert np.allclose(_ewma_z(scores, lam), z_naive, atol=1e-10)

    def test_calibrate_kl_max_null_ordering(self):
        null_info = calibrate_kl_max_null(2000, 200, n_mc=20, seed=11)
        assert 0.0 < null_info["mean"] < null_info["p95"] < null_info["p99"]
        assert null_info["n_samples"] == 20 * 5

    def test_qa_scenario_drift_6300_not_normal(self):
        """QA 场景回归：6300 期 = 6000 i.i.d. + 末 300 期位 0 数字 9 权重 0.4 → 非 normal。"""
        rng = np.random.default_rng(20260921)
        digits = rng.integers(0, 10, size=(6300, 5))
        drift_p = np.asarray([0.6 / 9] * 9 + [0.4], dtype=float)
        drift_p = drift_p / drift_p.sum()
        digits[6000:, 0] = rng.choice(10, size=300, p=drift_p)
        records = self._make_history(digits)
        result = run_process_monitor(
            records, n_mc_spc=100, n_mc_kl=100, seed=20260921
        )
        assert result["process_status"] in ("watch", "anomaly")

    def test_pure_iid_6300_is_normal(self):
        """纯 i.i.d. 合成序列（固定 seed，n_mc=100）→ normal。"""
        rng = np.random.default_rng(1234)
        digits = rng.integers(0, 10, size=(6300, 5))
        records = self._make_history(digits)
        result = run_process_monitor(
            records, n_mc_spc=100, n_mc_kl=100, seed=20260921
        )
        assert result["process_status"] == "normal"

    def test_audit_violation_is_anomaly(self):
        """数据审计硬事实（越界）→ 直接 anomaly。"""
        rng = np.random.default_rng(7)
        digits = rng.integers(0, 10, size=(800, 5))
        records = self._make_history(digits)
        records[700]["digits"] = [10, 1, 2, 3, 4]
        result = run_process_monitor(
            records, baseline_n=400, window=100, n_mc_spc=5, n_mc_kl=5, seed=1
        )
        assert result["process_status"] == "anomaly"


class TestCliExitCodeMapping:
    """CLI 退出码契约：normal=0，watch/anomaly=1。"""

    @staticmethod
    def _write_history(path, digits_matrix, start_period=2004001):
        lines = []
        for i, row in enumerate(digits_matrix):
            lines.append(
                "%d 2004-01-01 %s 100000 1 100000"
                % (start_period + i, " ".join(str(int(d)) for d in row))
            )
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return str(path)

    def test_exit_code_normal_and_drift(self, tmp_path):
        from scripts.process_monitor_report import main as cli_main

        # normal 用例 seed 经扫描确定为纯 i.i.d. 下 rc=0 的确定性组合
        rng = np.random.default_rng(1234)
        normal_path = self._write_history(
            tmp_path / "history_normal.txt", rng.integers(0, 10, size=(800, 5))
        )
        rc_normal = cli_main(
            [
                "--history", normal_path,
                "--out-dir", str(tmp_path),
                "--window", "100",
                "--baseline-n", "400",
            ]
        )
        assert rc_normal == 0

        drift_p = np.asarray([0.6 / 9] * 9 + [0.4], dtype=float)
        drift_p = drift_p / drift_p.sum()
        rng2 = np.random.default_rng(20260921)
        drift_digits = rng2.integers(0, 10, size=(900, 5))
        drift_digits[600:, 0] = rng2.choice(10, size=300, p=drift_p)
        drift_path = self._write_history(
            tmp_path / "history_drift.txt", drift_digits, start_period=2005001
        )
        rc_drift = cli_main(
            [
                "--history", drift_path,
                "--out-dir", str(tmp_path),
                "--window", "100",
                "--baseline-n", "600",
            ]
        )
        assert rc_drift == 1


# ---- 多尺度局部漂移扫描（2026-09-21 补入）------------------------------
class TestLocalDriftScan:
    """短窗漂移的可检出性：长窗稀释效应 + 匹配窗检出 + MDE 单调性。"""

    def _drift_series(self, n=3000, burst=100, eps=0.35, seed=11):
        rng = np.random.default_rng(seed)
        digits = rng.integers(0, 10, size=(n, 5))
        start = n - burst - 50
        p = np.full(10, 0.1)
        p[9] += eps
        p[:9] -= eps / 9.0
        digits[start:start + burst, 0] = rng.choice(10, size=burst, p=p)
        return digits

    def test_dilution_long_window_weaker_than_matched_window(self):
        """同一段漂移：匹配窗(W=100)统计量显著高于长窗(W=1000)——稀释效应。"""
        d = self._drift_series(n=3000, burst=100, eps=0.35)
        stat_matched = float(chi2_scan_max(d, 100).max())
        stat_long = float(chi2_scan_max(d, 1000).max())
        assert stat_matched > stat_long, (stat_matched, stat_long)

    def test_short_drift_detected_at_matched_scale(self):
        """匹配窗局部扫描必须能检出 100 期、ε=0.35 的漂移（功效由 MDE 表保证）。"""
        d = self._drift_series(n=3000, burst=100, eps=0.35)
        section = local_scan_section(d, scales=(100,), n_mc=40, seed=20260921)
        assert section["items"][0]["verdict"] in ("watch", "anomaly")
        assert section["_flags"], "应产生非 ok 判定"

    def test_pure_iid_stays_ok(self):
        rng = np.random.default_rng(99)
        d = rng.integers(0, 10, size=(3000, 5))
        section = local_scan_section(d, scales=(100,), n_mc=40, seed=20260921)
        assert section["items"][0]["verdict"] == "ok"
        assert section["_flags"] == []

    def test_null_quantiles_ordered(self):
        nulls = calibrate_scan_null(1500, (50, 200), n_mc=30, seed=5)
        for w, q in nulls.items():
            assert q["p95"] <= q["p99"]
            assert q["n_windows"] > 0

    def test_mde_decreases_with_window(self):
        """窗越大 MDE 越小（更多样本 → 更弱漂移也可检出）。"""
        nulls = calibrate_scan_null(3000, (100, 500), n_mc=30, seed=5)
        eps_small, _ = min_detectable_effect(100, nulls[100]["p99"], n_mc=150, seed=7)
        eps_big, _ = min_detectable_effect(500, nulls[500]["p99"], n_mc=150, seed=7)
        assert eps_small is not None and eps_big is not None
        assert eps_big < eps_small, (eps_big, eps_small)


class TestDualFamilyScan:
    """2026-09-22 双族设计护栏：小窗为观测族，保留观测能力但剥离判定权。

    背景（experiments/s1_exp5_scale_extension.py 实测）：把 W=10/20 并入判定族
    会使 K 由 5 抬到 7、族系假阳率由 13.3% 抬到 23.3%，并使 W=10 的 anomaly
    阈值顶到零分布 MC 的最大观测值（近似死门）。故观测族只报告、不进 _flags。
    """

    def test_roles_and_family_split(self):
        rng = np.random.default_rng(7)
        d = rng.integers(0, 10, size=(300, 5))
        section = local_scan_section(d, scales=(10, 20, 50, 100), n_mc=40, seed=20260921)
        roles = {it["scale"]: it["role"] for it in section["items"]}
        assert roles[10] == "report_only"
        assert roles[20] == "report_only"
        assert roles[50] == "decision"
        assert roles[100] == "decision"
        assert section["report_only_scales"] == [10, 20]
        assert section["decision_scales"] == [50, 100]
        # 判定族的族内 Bonferroni K 只按判定族尺度数计
        assert section["family_k"] == 2

    def test_report_only_verdict_never_raises_flag(self):
        """同一份数据、同一个窗：判为 decision 会出 flag，判为 report_only 不出。

        用「同一 seed 两次调用、仅改 decision_scales」做对照，避免依赖
        「大窗恰好不超阈」这类随机性。
        """
        rng = np.random.default_rng(11)
        d = rng.integers(0, 10, size=(400, 5))
        d[200:210, 0] = 9  # 注入 10 期极端同号漂移
        # (a) 全部划为观测族 -> 任何超阈都不产生 flag
        sec_all_rep = local_scan_section(
            d, scales=(10, 50), n_mc=40, seed=20260921, decision_scales=()
        )
        assert all(i["role"] == "report_only" for i in sec_all_rep["items"])
        assert sec_all_rep["_flags"] == [], sec_all_rep["_flags"]
        # (b) 把 W=50 划回判定族 -> 同一份数据产生 flag（证明剥离的是判定权而非可见性）
        sec_dec = local_scan_section(
            d, scales=(10, 50), n_mc=40, seed=20260921, decision_scales=(50,)
        )
        roles = {i["scale"]: i["role"] for i in sec_dec["items"]}
        assert roles[10] == "report_only"
        assert roles[50] == "decision"
        assert sec_dec["_flags"] == ["anomaly"], sec_dec["_flags"]

    def test_mde_grid_covers_small_windows(self):
        """MDE 网格上限需覆盖 eps=0.90，否则 10 期窗会误报「不可检出」。"""
        eps, power = min_detectable_effect(10, p99_threshold=50.0, n_mc=200, seed=7)
        assert eps is not None, "W=10 在 eps 网格内应可检出（实测约 0.84）"
        assert power >= 0.8
        assert eps <= 0.90
