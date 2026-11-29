"""``src.core.evaluation.strict_scoring`` 的单元测试。

覆盖四层：
1. **数学性质**：均匀基准（``ln10`` / ``0.9``）、形状广播、名次平分、PIT/ECE 边界。
2. **冻结锚点（62 期去重口径）**：在真实 ``prediction_history.json`` + ``pl5_processed.csv``
   上复现 5 个硬指标 + 期级差分统计；同时保留 86 条未去重的「伪重复对照」锚点。
3. **对照实验**：阴性对照（尺子不在纯噪声上谎报信号）与阳性对照（尺子抓得住真实偏差）。
4. **边界与隔离**：n=0 / n=1 / 行和≠1 / y 越界；CLI 只写 ``tmp``，严禁写生产 ``logs/``。

口径说明（务必与团队基线一致）：生产 ``prediction_history.json`` 存在同期重复追加
（86 条记录仅覆盖 62 个期号，重复内容逐位相同），故所有推断口径必须按期去重。
本文件的 CLI 用例一律把 ``PL5_SCORING_OUT_DIR`` 指向 ``tmp_path``。
"""

from __future__ import annotations

import ast
import csv
import json
import math
import os
from pathlib import Path

import numpy as np
import pytest

from src.core.evaluation import strict_scoring as ss

REPO_ROOT = Path(__file__).resolve().parents[2]
HISTORY_PATH = REPO_ROOT / "models" / "prediction_history.json"
DRAWS_PATH = REPO_ROOT / "data" / "processed" / "pl5_processed.csv"

# [2026-11-11 冻结锚点根治] 62 期锚定窗口固化为静态基线，禁喂活生产滚动数据。
# 根因：models/prediction_history.json 是 100 条滚动窗口，主链每轮追加一期即挤出
#   最早一期；旧 fixture 取「前 62 个不同期号」⇒ 窗口整体平移一期（2026222 被
#   2026287 取代）⇒ 22 项冻结锚点确定性误报（全量 pytest 22 failed）。
# 基线含 86 条预测记录 + <=2026286 的 7761 行开奖行，测试不再读取任何活生产文件。
# ⛔ 锚点常量 / 判据 / 去重口径一字未改；反向用例见 test_strict_scoring_anchor_freeze.py。
ANCHOR_BASELINE_PATH = (
    REPO_ROOT / "deliverables" / "engineering-assurance"
    / "baselines" / "strict_scoring_anchor62.json"
)

# ═══════════════════════════════════════════════════════════════
# 冻结锚点 A：62 期去重口径（团队基线，禁止修改以迁就实现）
# ═══════════════════════════════════════════════════════════════
ANCHOR_N_RECORDS_RAW = 86
ANCHOR_N_PERIODS = 62
ANCHOR_N_OBS = 310
ANCHOR_MEAN_LOG_SCORE = 2.318924
ANCHOR_MEAN_BRIER = 0.903034
ANCHOR_RANK_HISTOGRAM = [31, 34, 35, 24, 42, 25, 21, 24, 40, 34]
ANCHOR_CHI2 = 15.161
ANCHOR_CHI2_DF = 9
ANCHOR_CHI2_P = 0.0865998
ANCHOR_RANK_LE_8_RATIO = 0.7613
ANCHOR_RANK1_RATIO = 0.1000
ANCHOR_POSITION_LOG_SCORE = {
    "wan": 2.325931,
    "qian": 2.316391,
    "bai": 2.326207,
    "shi": 2.320471,
    "ge": 2.305618,
}
ANCHOR_DUPLICATE_PERIODS = {
    "2026223": 4,
    "2026225": 2,
    "2026226": 14,
    "2026231": 2,
    "2026232": 3,
    "2026234": 2,
    "2026235": 2,
    "2026236": 3,
}
ANCHOR_DELTA_MEAN = 0.016338
ANCHOR_DELTA_SD = 0.0868
ANCHOR_DELTA_SE = 0.011021
ANCHOR_DELTA_T = 1.4825
ANCHOR_DELTA_P = 0.1434
ANCHOR_DELTA_CI = (-0.005217, 0.037604)
ANCHOR_POST_DRAW_N = 22
ANCHOR_POST_DRAW_IN_CLUSTERS = 18

# ═══════════════════════════════════════════════════════════════
# 冻结锚点 B：86 条未去重的伪重复口径（只作对照，不得用于推断）
# ═══════════════════════════════════════════════════════════════
PSEUDO_N_PERIODS = 86
PSEUDO_N_OBS = 430
PSEUDO_MEAN_LOG_SCORE = 2.301180
PSEUDO_MEAN_BRIER = 0.899690
PSEUDO_RANK_HISTOGRAM = [53, 39, 55, 27, 84, 33, 22, 28, 45, 44]
PSEUDO_CHI2 = 69.023

# ═══════════════════════════════════════════════════════════════
# 冻结锚点 C：锐化偏置分解与收缩指数（62 期去重，团队核算值）
# ═══════════════════════════════════════════════════════════════
ANCHOR_JENSEN_BIAS = 0.019243
ANCHOR_OBSERVED_EXCESS = 0.016338
ANCHOR_CONDITIONAL_GAIN = 0.002904
ANCHOR_GAIN_RATIO = 0.1509
ANCHOR_ALPHA_STAR = 0.08
ANCHOR_ALPHA_STAR_ANALYTIC = 0.076
ANCHOR_ALPHA_STAR_CI = (0.00, 0.66)
ANCHOR_FIXED_ALPHA_LOG_SCORE = {
    0.0: 2.302585,
    0.25: 2.303048,
    0.5: 2.305909,
    0.75: 2.311195,
    1.0: 2.318923,
}
ANCHOR_FIXED_ALPHA_DELTA = {
    0.0: -0.016338,
    0.25: -0.015875,
    0.5: -0.013014,
    0.75: -0.007728,
    1.0: 0.0,
}
ANCHOR_FIXED_ALPHA_T = {0.0: None, 0.25: -1.92, 0.5: -2.36, 0.75: -2.80, 1.0: None}
ANCHOR_POSITION_CONDITIONAL_GAIN = {
    "wan": -0.0064,
    "qian": 0.0049,
    "bai": -0.0051,
    "shi": 0.0036,
    "ge": 0.0174,
}
# 逐位置 Jensen 偏置：每个都在 1.7e-2 ~ 2.1e-2 量级，远大于逐位置 |G|（<=1.7e-2），
# 说明「该不该单独压平」的信号淹没在「压平本身带来的偏置」里。
ANCHOR_POSITION_JENSEN_BIAS = {
    "wan": 0.016980,
    "qian": 0.018751,
    "bai": 0.018532,
    "shi": 0.021482,
    "ge": 0.020469,
}
# 逐位置网格最优 alpha：wan/bai 的解析最优为负（不可行域），故落在边界 0.00。
ANCHOR_POSITION_ALPHA_STAR = {"wan": 0.00, "qian": 0.13, "bai": 0.00, "shi": 0.08, "ge": 0.43}
ANCHOR_POSITION_ALPHA_STAR_ANALYTIC = {
    "wan": -0.1875,
    "qian": 0.1319,
    "bai": -0.1373,
    "shi": 0.0837,
    "ge": 0.4259,
}
# 逐位置 alpha=0.08 相对 alpha=1 的期级配对结果：(delta, t, p)。
# 全部 |t| < 1.1、p > 0.30 ⇒ 逐位置分开压平在 n=62 下无法被数据支持。
ANCHOR_POSITION_FIXED_ALPHA_08 = {
    "wan": (-0.022729, -1.0284, 0.3078),
    "qian": (-0.014081, -0.6190, 0.5382),
    "bai": (-0.023097, -0.9190, 0.3617),
    "shi": (-0.018038, -0.8043, 0.4243),
    "ge": (-0.004302, -0.1568, 0.8759),
}

requires_real_data = pytest.mark.skipif(
    not ANCHOR_BASELINE_PATH.is_file() and not (
        HISTORY_PATH.is_file() and DRAWS_PATH.is_file()
    ),
    reason="冻结锚点静态基线与生产数据文件均缺失，跳过冻结锚点回归",
)


# ═══════════════════════════════════════════════════════════════
# O-115（2026-10-29）：冻结锚点的**输入窗口**必须钉死，不能喂活生产数据
# ═══════════════════════════════════════════════════════════════
# 生产 `prediction_history.json` 每周期追加 1 期。下面的冻结锚点是
# 「62 期去重口径」的团队基线（86 条原始记录 / 62 期 / 310 观测）。
# 若直接把活生产文件喂给 build_report，每追加一期所有锚点就整体偏一次：
# 2026-10-29 实测生产已 63 期 / 87 条 / 315 观测 ⇒ 24 例恒红，
# 且会污染 scripts/daily_check.py 的「Pytest 测试」全量项（P0）。
# 正确修法：**锚点一字不改**，把输入窗口钉回锚定口径（前 62 个不同期号）。
def _anchor_window_records(records: list[dict], n_periods: int) -> list[dict]:
    """按首次出现顺序取前 n_periods 个不同期号的全部记录（含同期重复追加）。"""
    seen: list[str] = []
    for rec in records:
        p = str(rec.get("period"))
        if p not in seen:
            seen.append(p)
    keep = set(seen[:n_periods])
    return [rec for rec in records if str(rec.get("period")) in keep]


@pytest.fixture(scope="module", autouse=True)
def _frozen_anchor_window(tmp_path_factory):
    """把模块级 HISTORY_PATH / DRAWS_PATH 指向 62 期冻结基线的只读副本。

    ⛔ 冻结锚点禁喂活生产数据（客户铁律）。2026-11-11 根治：旧实现从
    ``models/prediction_history.json`` 取「前 62 个不同期号」，而该文件是
    100 条滚动窗口，主链每轮追加一期即挤出最早一期 ⇒ 锚点窗口整体平移
    ⇒ 22 项冻结锚点确定性误报。改为读取静态基线快照（62 期 / 86 条 /
    <=2026286 开奖行），测试运行期间不读取任何活生产数据文件。

    只在本模块内生效（module 作用域）；不写任何生产文件。
    基线缺失时 fail loudly，绝不静默回退到活生产数据（回退即重引入误报）。
    """
    global HISTORY_PATH, DRAWS_PATH
    if not ANCHOR_BASELINE_PATH.is_file():
        pytest.fail(
            "冻结锚点静态基线缺失，禁止回退活生产滚动数据: "
            f"{ANCHOR_BASELINE_PATH}"
        )
    payload = json.loads(ANCHOR_BASELINE_PATH.read_text(encoding="utf-8"))
    records = payload["records"]
    # 基线自洽校验：62 期 / 86 条 / 窗口上界固定，锚点数值与判据一字未改
    assert len(records) == ANCHOR_N_RECORDS_RAW, "基线原始记录数不等于 86"
    seen: list[str] = []
    for rec in records:
        p = str(rec.get("period"))
        if p not in seen:
            seen.append(p)
    assert len(seen) == ANCHOR_N_PERIODS, "基期号数不等于 62"
    assert payload["last_period"] == max(seen) == "2026286", "基线窗口上界漂移"
    out = tmp_path_factory.mktemp("strict_scoring_anchor")
    hist = out / "prediction_history_anchor.json"
    hist.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    draws = out / "pl5_processed_anchor.csv"
    with draws.open("w", encoding="utf-8", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(payload["draw_header"])
        writer.writerows(payload["draw_rows"])
    HISTORY_PATH, DRAWS_PATH = hist, draws
    yield


# ═══════════════════════════════════════════════════════════════
# 夹具
# ═══════════════════════════════════════════════════════════════


@pytest.fixture(scope="module")
def real_report() -> dict:
    """62 期去重口径的报告（默认 dedup=first，只读，不落盘）。"""
    return ss.build_report(HISTORY_PATH, DRAWS_PATH)


@pytest.fixture(scope="module")
def pseudo_report() -> dict:
    """86 条未去重的伪重复对照报告。"""
    return ss.build_report(HISTORY_PATH, DRAWS_PATH, dedup="none")


@pytest.fixture(scope="module")
def last_report() -> dict:
    """每期取末条的去重报告（应与取首条完全一致）。"""
    return ss.build_report(HISTORY_PATH, DRAWS_PATH, dedup="last")


def _synthetic_history(
    periods: list[int],
    probs_value: float = 0.1,
    timestamps: list[str] | None = None,
) -> list[dict]:
    """构造最小可用的预测历史（每期 5 个位置，融合概率为常数）。"""
    entries = []
    for index, period in enumerate(periods):
        predictions = {
            position: {"fused_probs": [probs_value] * 10, "top_k": [0, 1, 2]}
            for position in ss.POSITIONS
        }
        timestamp = (
            timestamps[index]
            if timestamps is not None and index < len(timestamps)
            else "2026-10-28T22:00:00"
        )
        entries.append(
            {
                "timestamp": timestamp,
                "period": str(period),
                "predictions": predictions,
            }
        )
    return entries


def _write_synthetic_dataset(tmp_path: Path) -> tuple[Path, Path]:
    """把 ``_synthetic_history`` 落成临时 JSON + CSV，返回 ``(history, draws)``。

    时间戳与开奖日同日（22:00 预测、当日开奖），因此不产生 post-draw 记录。
    """
    history_path = tmp_path / "history.json"
    draws_path = tmp_path / "draws.csv"
    history_path.write_text(
        json.dumps(
            _synthetic_history(
                [1000001, 1000002],
                timestamps=["2026-10-27T22:00:00", "2026-10-28T22:00:00"],
            ),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    with open(draws_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["period", "date", "wan", "qian", "bai", "shi", "ge", "parse_line"])
        writer.writerow([1000001, "2026-10-27", 0, 1, 2, 3, 4, 1])
        writer.writerow([1000002, "2026-10-28", 5, 6, 7, 8, 9, 2])
    return history_path, draws_path


def _selected_arrays(report_history: list[dict], draws: dict) -> tuple[np.ndarray, np.ndarray]:
    """按「每期首条」重建 ``(probs, y)``，用于对照实验。"""
    seen: dict[int, dict] = {}
    for entry in report_history:
        period = int(entry["period"])
        if period in draws and period not in seen:
            seen[period] = entry
    probs, actual = [], []
    for period in sorted(seen):
        entry = seen[period]
        for position in ss.POSITIONS:
            probs.append(np.asarray(entry["predictions"][position]["fused_probs"], dtype=float))
            actual.append(draws[period][position])
    return np.vstack(probs), np.asarray(actual, dtype=np.int64)


def _split_by_position(
    probs: np.ndarray, y: np.ndarray
) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """把「按期优先、位置次序」的池化数组拆成逐位置的 ``(probs, y)``。

    Args:
        probs: 形状 ``(n_periods * 5, 10)`` 的池化概率矩阵。
        y: 形状 ``(n_periods * 5,)`` 的池化真实号码。

    Returns:
        以位置名为键、``(子矩阵, 子标签)`` 为值的字典，顺序与 ``ss.POSITIONS`` 一致。
    """
    n_positions = len(ss.POSITIONS)
    return {
        position: (probs[index::n_positions], y[index::n_positions])
        for index, position in enumerate(ss.POSITIONS)
    }


@pytest.fixture(scope="module")
def pooled_arrays() -> tuple[np.ndarray, np.ndarray]:
    """62 期 × 5 位置的 ``(probs, y)``，按期优先、位置次序排列（与生产评分口径一致）。"""
    history = ss.load_history(HISTORY_PATH)
    draws = ss.load_draws(DRAWS_PATH)
    return _selected_arrays(history, draws)


@pytest.fixture(scope="module")
def shrink_diag(pooled_arrays: tuple[np.ndarray, np.ndarray]) -> dict:
    """真实数据上的收缩诊断（模块级缓存，避免重复跑 151 点网格）。"""
    probs, y = pooled_arrays
    return ss.shrink_diagnostic(probs, y)


# ═══════════════════════════════════════════════════════════════
# 1. log_score —— 数学性质
# ═══════════════════════════════════════════════════════════════


def test_log_score_uniform_equals_ln10() -> None:
    """均匀预测下每个观测的 log score 恒为 ln10。"""
    probs = np.full((7, 10), 0.1)
    y = np.arange(7) % 10
    scores = ss.log_score(probs, y)
    assert scores.shape == (7,)
    np.testing.assert_allclose(scores, math.log(10.0), rtol=1e-15)
    assert ss.LOG10_REFERENCE == math.log(10.0)


def test_log_score_matches_manual_negative_log() -> None:
    """log score 必须等于手算的 ``-log p_true``。"""
    probs = np.array([[0.5, 0.2, 0.1, 0.1, 0.05, 0.05, 0.0, 0.0, 0.0, 0.0]])
    assert ss.log_score(probs, np.array([0]))[0] == pytest.approx(-math.log(0.5))
    assert ss.log_score(probs, np.array([1]))[0] == pytest.approx(-math.log(0.2))
    assert math.isinf(ss.log_score(probs, np.array([9]))[0])


def test_log_score_broadcasts_over_leading_dims() -> None:
    """``(..., 10)`` 输入返回与 ``y`` 同形状的结果。"""
    probs = np.full((3, 5, 10), 0.1)
    y = np.arange(15).reshape(3, 5) % 10
    assert ss.log_score(probs, y).shape == (3, 5)
    assert ss.brier_score(probs, y).shape == (3, 5)
    assert ss.rps(probs, y).shape == (3, 5)
    assert ss.pit_values(probs, y).shape == (3, 5)
    assert ss.rank_histogram(probs, y).shape == (10,)


# ═══════════════════════════════════════════════════════════════
# 2. brier_score —— 数学性质
# ═══════════════════════════════════════════════════════════════


def test_brier_uniform_equals_point_nine() -> None:
    """均匀预测下每观测 Brier 恒为 ``(K-1)/K = 0.9``。"""
    probs = np.full((11, 10), 0.1)
    y = np.arange(11) % 10
    np.testing.assert_allclose(ss.brier_score(probs, y), 0.9, rtol=1e-14)


def test_brier_matches_manual_sum_of_squares() -> None:
    """Brier 等于逐类平方差之和。"""
    probs = np.array([[0.7, 0.1, 0.05, 0.05, 0.02, 0.02, 0.02, 0.02, 0.01, 0.01]])
    assert float(probs.sum()) == pytest.approx(1.0)
    onehot = np.zeros(10)
    onehot[0] = 1.0
    expected = float(np.sum((probs[0] - onehot) ** 2))
    assert ss.brier_score(probs, np.array([0]))[0] == pytest.approx(expected)


# ═══════════════════════════════════════════════════════════════
# 3. Brier 分解恒等式
# ═══════════════════════════════════════════════════════════════


def test_brier_identity_four_terms_on_random_data() -> None:
    """四分量恒等式 ``brier = rel - res + unc + residual``（20 组随机数据，<1e-12）。

    ``residual`` 是分箱抹平的锐度项；箱内存在不同预测值时它必不为 0，
    这是 Murphy 分解的数学性质（实现口径见 ``brier_decomposition`` 文档）。
    """
    rng = np.random.default_rng(20261028)
    for _ in range(20):
        n = int(rng.integers(1, 400))
        probs = rng.dirichlet(np.full(10, 0.7), size=n)
        y = rng.integers(0, 10, size=n)
        mean_brier = float(np.mean(ss.brier_score(probs, y)))
        decomposition = ss.brier_decomposition(probs, y, n_bins=int(rng.integers(2, 21)))
        assert decomposition.total_brier() == pytest.approx(mean_brier, abs=1e-12)


def test_brier_identity_three_terms_when_bins_homogeneous() -> None:
    """箱内预测同质时 ``residual == 0``，三分量恒等式精确成立（<1e-12）。"""
    values = np.arange(1, 11, dtype=np.float64) / 55.0
    assert float(values.sum()) == pytest.approx(1.0)
    probs = np.tile(values, (40, 1))
    y = np.random.default_rng(11).integers(0, 10, size=40)
    decomposition = ss.brier_decomposition(probs, y, n_bins=100)
    assert decomposition.residual == pytest.approx(0.0, abs=1e-15)
    mean_brier = float(np.mean(ss.brier_score(probs, y)))
    assert decomposition.binned_brier() == pytest.approx(mean_brier, abs=1e-12)


def test_brier_decomposition_components_are_consistent() -> None:
    """三分量数值合理：uncertainty 上限内、reliability/resolution 非负。"""
    rng = np.random.default_rng(7)
    probs = rng.dirichlet(np.full(10, 0.8), size=300)
    y = rng.integers(0, 10, size=300)
    decomposition = ss.brier_decomposition(probs, y, n_bins=10)
    assert decomposition.reliability >= 0.0
    assert decomposition.resolution >= 0.0
    assert 0.0 <= decomposition.uncertainty <= 10.0
    payload = decomposition.as_dict()
    assert set(payload) == {"reliability", "resolution", "uncertainty", "residual"}
    assert "BrierDecomposition" in repr(decomposition)


@requires_real_data
def test_brier_identity_holds_on_real_report(real_report: dict) -> None:
    """真实数据报告里 ``mean_brier`` 与分解自洽（残差 <1e-12）。"""
    pooled = real_report["pooled"]
    assert pooled["brier_identity_residual"] == pytest.approx(0.0, abs=1e-12)
    components = pooled["brier_decomposition"]
    reconstructed = (
        components["reliability"]
        - components["resolution"]
        + components["uncertainty"]
        + components["residual"]
    )
    assert reconstructed == pytest.approx(pooled["mean_brier"], abs=1e-12)
    assert pooled["brier_binned"] == pytest.approx(
        components["reliability"] - components["resolution"] + components["uncertainty"],
        abs=1e-15,
    )


# ═══════════════════════════════════════════════════════════════
# 4. RPS
# ═══════════════════════════════════════════════════════════════


def test_rps_bounds_and_extremes() -> None:
    """RPS 上界 1（最坏）、下界 0（完美），且对有序距离单调。"""
    assert ss.rps(np.eye(10)[[3]], np.array([3]))[0] == pytest.approx(0.0)
    assert ss.rps(np.full((1, 10), 0.1), np.array([9]))[0] == pytest.approx(0.31666666666666665)

    point_mass_zero = np.zeros((1, 10))
    point_mass_zero[0, 0] = 1.0
    far = ss.rps(point_mass_zero, np.array([9]))[0]
    near = ss.rps(point_mass_zero, np.array([1]))[0]
    assert far == pytest.approx(1.0)
    assert far > near > 0.0


# ═══════════════════════════════════════════════════════════════
# 5. rank_histogram
# ═══════════════════════════════════════════════════════════════


def test_rank_histogram_ties_take_average_rank() -> None:
    """并列第一的两个号码各得平均名次 1.5（落到名次 2 的桶）。"""
    probs = np.array([[0.4, 0.4] + [0.025] * 8])
    assert float(probs.sum()) == pytest.approx(1.0)
    histogram = ss.rank_histogram(probs, np.array([0]))
    assert histogram.sum() == 1
    assert histogram[1] == 1


def test_rank_histogram_counts_top_and_bottom_ranks() -> None:
    """最高概率命中 → 名次 1；最低概率命中 → 名次 10。"""
    probs = np.array([[0.55, 0.1, 0.1, 0.05, 0.05, 0.05, 0.04, 0.03, 0.02, 0.01]])
    assert float(probs.sum()) == pytest.approx(1.0)
    assert ss.rank_histogram(probs, np.array([0]))[0] == 1
    assert ss.rank_histogram(probs, np.array([9]))[9] == 1


def test_rank_histogram_uniform_noise_chi2_rejection_rate() -> None:
    """均匀真值下 rank 直方图卡方检验拒绝率应接近 α（固定种子 200 次抽样）。"""
    rng = np.random.default_rng(2026)
    rejections = 0
    trials = 200
    for _ in range(trials):
        n = 200
        probs = rng.dirichlet(np.ones(10) * 1.5, size=n)
        y = rng.integers(0, 10, size=n)
        histogram = ss.rank_histogram(probs, y)
        assert histogram.sum() == n
        _, _, p_value = ss.chi2_uniform_test(histogram)
        if p_value < 0.05:
            rejections += 1
    rate = rejections / trials
    assert 1 <= rejections <= 25, f"拒绝率 {rate:.3f} 偏离 α=0.05 过远"


# ═══════════════════════════════════════════════════════════════
# 6. PIT 与 ECE
# ═══════════════════════════════════════════════════════════════


def test_pit_values_are_within_unit_interval() -> None:
    """PIT 落在 [0, 1]，且在标定良好的数据上均值接近 0.5。"""
    rng = np.random.default_rng(3)
    probs = rng.dirichlet(np.full(10, 0.5), size=2000)
    y = np.array([rng.choice(10, p=row) for row in probs])
    pit = ss.pit_values(probs, y)
    assert pit.shape == y.shape
    assert float(pit.min()) >= 0.0
    assert float(pit.max()) <= 1.0
    assert 0.4 <= float(np.mean(pit)) <= 0.6


def test_pit_degenerate_cases() -> None:
    """确定性命中（one-hot）PIT = 0.5；均匀分布下 PIT 落在箱中点。"""
    assert ss.pit_values(np.eye(10)[[4]], np.array([4]))[0] == pytest.approx(0.5)
    uniform = np.full((1, 10), 0.1)
    assert ss.pit_values(uniform, np.array([0]))[0] == pytest.approx(0.05)
    assert ss.pit_values(uniform, np.array([9]))[0] == pytest.approx(0.95)


def test_ece_zero_for_perfect_predictions() -> None:
    """确定性且全对的预测 ECE = 0。"""
    probs = np.eye(10)[[0, 3, 9]]
    y = np.array([0, 3, 9])
    assert ss.ece(probs, y, n_bins=10) == pytest.approx(0.0, abs=1e-15)


def test_ece_matches_manual_binning() -> None:
    """ECE 等于按置信度分箱的加权偏差（手算双箱样例）。"""
    probs = np.full((4, 10), 0.1)
    probs[0, 0] = 0.55
    probs[0, 1:] = 0.05
    probs[1, 0] = 0.55
    probs[1, 1:] = 0.05
    y = np.array([0, 0, 1, 2])
    expected = (2 / 4) * abs(1.0 - 0.55) + (2 / 4) * abs(0.0 - 0.1)
    assert ss.ece(probs, y, n_bins=10) == pytest.approx(expected)


# ═══════════════════════════════════════════════════════════════
# 7. 卡方上尾与 Student-t（纯标准库实现）
# ═══════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("statistic", "df", "expected"),
    [
        (69.02325581395347, 9, 2.3658664950752155e-11),
        (15.161290322580644, 9, 0.086599821),
        (1.0, 1, 0.31731050786291415),
        (0.5, 9, 0.999969566258839),
        (100.0, 4, 9.836624224616148e-21),
        (3.5, 15, 0.998969807387863),
        (0.0, 5, 1.0),
    ],
)
def test_chi2_upper_tail_matches_reference(statistic: float, df: int, expected: float) -> None:
    """``chi2_upper_tail`` 与 scipy 参考值一致（相对误差 <1e-9）。"""
    assert ss.chi2_upper_tail(statistic, df) == pytest.approx(expected, rel=1e-9)


@pytest.mark.parametrize(
    ("statistic", "df", "expected"),
    [
        (1.482488789, 61, 0.143358397723503),
        (0.0, 10, 1.0),
        (2.0, 5, 0.101939478829858),
        (5.0, 100, 2.4501734135038e-06),
        (-3.1, 30, 0.00418448486055075),
    ],
)
def test_student_t_two_sided_p_matches_reference(
    statistic: float, df: int, expected: float
) -> None:
    """``student_t_two_sided_p`` 与 scipy ``2*t.sf`` 一致（相对误差 <1e-9）。"""
    assert ss.student_t_two_sided_p(statistic, df) == pytest.approx(expected, rel=1e-9)


def test_chi2_uniform_test_reports_df_and_degenerate_input() -> None:
    """计数为 0 时返回 nan；正常输入返回长度 - 1 的自由度。"""
    statistic, df, p_value = ss.chi2_uniform_test([0, 0, 0])
    assert math.isnan(statistic)
    assert df == 2
    assert math.isnan(p_value)

    statistic2, df2, p_value2 = ss.chi2_uniform_test([43] * 10)
    assert statistic2 == pytest.approx(0.0)
    assert df2 == 9
    assert p_value2 == pytest.approx(1.0)


# ═══════════════════════════════════════════════════════════════
# 8. 冻结锚点 A：62 期去重口径（团队基线）
# ═══════════════════════════════════════════════════════════════


@requires_real_data
def test_anchor_dedup_and_record_accounting(real_report: dict) -> None:
    """去重账本：86 条原始记录 → 62 期；重复期与条数逐项相等。"""
    assert real_report["dedup"] == "first"
    assert real_report["n_records_raw"] == ANCHOR_N_RECORDS_RAW
    assert real_report["n_periods_unique"] == ANCHOR_N_PERIODS
    assert real_report["n_periods"] == ANCHOR_N_PERIODS
    assert real_report["n_observations"] == ANCHOR_N_OBS
    assert real_report["duplicate_periods"] == ANCHOR_DUPLICATE_PERIODS
    assert real_report["bit_identical_duplicates"] is True
    assert real_report["inference_valid"] is True
    assert real_report["pooled"]["inference_valid"] is True
    assert real_report["pooled"]["inference_note"] is None
    assert ss.POSITIONS == ("wan", "qian", "bai", "shi", "ge")


@requires_real_data
def test_anchor_pooled_log_score(real_report: dict) -> None:
    """pooled mean log score = 2.318924（±1e-6），比 ln10 差 +0.0163。"""
    pooled = real_report["pooled"]
    assert pooled["mean_log_score"] == pytest.approx(ANCHOR_MEAN_LOG_SCORE, abs=1e-6)
    assert pooled["mean_log_score"] - ss.LOG10_REFERENCE == pytest.approx(
        ANCHOR_DELTA_MEAN, abs=1e-6
    )


@requires_real_data
def test_anchor_pooled_brier(real_report: dict) -> None:
    """pooled mean Brier = 0.903034（±1e-6）。"""
    assert real_report["pooled"]["mean_brier"] == pytest.approx(ANCHOR_MEAN_BRIER, abs=1e-6)


@requires_real_data
def test_anchor_rank_histogram_exact_counts(real_report: dict) -> None:
    """rank 直方图计数必须逐位相等（合计 310）。"""
    assert real_report["pooled"]["rank_histogram"] == ANCHOR_RANK_HISTOGRAM
    assert sum(ANCHOR_RANK_HISTOGRAM) == ANCHOR_N_OBS


@requires_real_data
def test_anchor_rank_ratios(real_report: dict) -> None:
    """rank<=8 比例 = 0.7613（±1e-4）、rank1 比例 = 0.1000（±1e-4）。"""
    pooled = real_report["pooled"]
    assert pooled["rank_le_8_ratio"] == pytest.approx(ANCHOR_RANK_LE_8_RATIO, abs=1e-4)
    assert pooled["rank1_ratio"] == pytest.approx(ANCHOR_RANK1_RATIO, abs=1e-4)
    assert pooled["rank_le_threshold"] == 8


@requires_real_data
def test_anchor_chi2_and_p_value(real_report: dict) -> None:
    """秩卡方 = 15.161（df=9）、p = 0.0865998（不拒绝均匀）。"""
    pooled = real_report["pooled"]
    assert pooled["chi2"] == pytest.approx(ANCHOR_CHI2, abs=1e-3)
    assert pooled["chi2_df"] == ANCHOR_CHI2_DF
    assert pooled["p_value"] == pytest.approx(ANCHOR_CHI2_P, rel=1e-4)
    assert pooled["p_value"] == pytest.approx(
        ss.chi2_upper_tail(pooled["chi2"], ANCHOR_CHI2_DF), rel=1e-12
    )
    assert pooled["p_value"] > 0.05, "62 期口径下秩直方图不显著偏离均匀"


@requires_real_data
@pytest.mark.parametrize("position", list(ss.POSITIONS))
def test_anchor_per_position_log_score(real_report: dict, position: str) -> None:
    """逐位置 mean log score 与基线表一致（±1e-6）。"""
    assert real_report["per_position"][position]["mean_log_score"] == pytest.approx(
        ANCHOR_POSITION_LOG_SCORE[position], abs=1e-6
    )
    assert real_report["per_position"][position]["n_observations"] == ANCHOR_N_PERIODS


@requires_real_data
def test_anchor_period_delta_statistics(real_report: dict) -> None:
    """期级差分：mean/sd/se/t/p 与 bootstrap CI 逐项对齐团队核算值。"""
    delta = real_report["period_delta"]
    assert delta["reference"] == "ln10"
    assert delta["reference_value"] == pytest.approx(ss.LOG10_REFERENCE, rel=1e-15)
    assert delta["n_periods"] == ANCHOR_N_PERIODS
    assert delta["mean"] == pytest.approx(ANCHOR_DELTA_MEAN, abs=1e-6)
    assert delta["sd"] == pytest.approx(ANCHOR_DELTA_SD, abs=1e-4)
    assert delta["se"] == pytest.approx(ANCHOR_DELTA_SE, abs=1e-6)
    assert delta["t"] == pytest.approx(ANCHOR_DELTA_T, abs=1e-4)
    assert delta["p_value"] == pytest.approx(ANCHOR_DELTA_P, abs=1e-4)
    assert delta["df"] == ANCHOR_N_PERIODS - 1
    assert delta["ci95_low"] == pytest.approx(ANCHOR_DELTA_CI[0], abs=1e-4)
    assert delta["ci95_high"] == pytest.approx(ANCHOR_DELTA_CI[1], abs=1e-4)
    assert len(delta["per_period"]) == ANCHOR_N_PERIODS


@requires_real_data
def test_anchor_period_delta_bootstrap_is_reproducible(
    real_report: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同一 seed 的 bootstrap 必须逐位复现（报告可重放）。"""
    rebuilt = ss.build_report(
        HISTORY_PATH,
        DRAWS_PATH,
        bootstrap_iterations=4000,
        bootstrap_seed=ss.BOOTSTRAP_SEED,
    )
    assert rebuilt["period_delta"]["ci95_low"] == real_report["period_delta"]["ci95_low"]
    assert rebuilt["period_delta"]["ci95_high"] == real_report["period_delta"]["ci95_high"]
    other = ss.build_report(HISTORY_PATH, DRAWS_PATH, bootstrap_iterations=500)
    assert other["period_delta"]["bootstrap"]["iterations"] == 500
    monkeypatch.setenv("PL5_SCORING_KEEP", "1")


@requires_real_data
def test_report_schema_contains_required_fields(real_report: dict) -> None:
    """报告结构完整、可 JSON 序列化，逐位置与 pooled 使用同一套键。"""
    for key in (
        "generated_at",
        "cycle",
        "dedup",
        "inference_valid",
        "n_records_raw",
        "n_periods_unique",
        "n_periods",
        "n_observations",
        "duplicate_periods",
        "bit_identical_duplicates",
        "period_delta",
        "post_draw_records",
        "pooled",
        "per_position",
    ):
        assert key in real_report
    payload = json.dumps(real_report, ensure_ascii=False)
    assert len(payload) > 2000
    reloaded = json.loads(payload)
    required = {
        "n_observations",
        "mean_log_score",
        "mean_brier",
        "brier_decomposition",
        "rank_histogram",
        "rank1_ratio",
        "chi2",
        "p_value",
        "rank_le_8_ratio",
        "inference_valid",
    }
    assert required.issubset(reloaded["pooled"])
    assert set(reloaded["per_position"]) == set(ss.POSITIONS)
    per_position_required = required - {"inference_valid"}
    for position in ss.POSITIONS:
        assert per_position_required.issubset(reloaded["per_position"][position])


# ═══════════════════════════════════════════════════════════════
# 9. 冻结锚点 B：伪重复对照（86 条未去重）
# ═══════════════════════════════════════════════════════════════


@requires_real_data
def test_pseudo_replication_reproduces_old_numbers(pseudo_report: dict) -> None:
    """``dedup="none"`` 必须复现旧口径数字，作为「伪重复对照」长期留存。"""
    assert pseudo_report["dedup"] == "none"
    assert pseudo_report["n_periods"] == PSEUDO_N_PERIODS
    assert pseudo_report["n_observations"] == PSEUDO_N_OBS
    pooled = pseudo_report["pooled"]
    assert pooled["mean_log_score"] == pytest.approx(PSEUDO_MEAN_LOG_SCORE, abs=1e-6)
    assert pooled["mean_brier"] == pytest.approx(PSEUDO_MEAN_BRIER, abs=1e-6)
    assert pooled["rank_histogram"] == PSEUDO_RANK_HISTOGRAM
    assert pooled["chi2"] == pytest.approx(PSEUDO_CHI2, abs=1e-3)


@requires_real_data
def test_pseudo_replication_is_flagged_not_inferable(pseudo_report: dict) -> None:
    """伪重复口径必须显式标注不可用于推断，并给出 PSEUDO_REPLICATION 警告。"""
    assert pseudo_report["inference_valid"] is False
    assert pseudo_report["pooled"]["inference_valid"] is False
    assert "PSEUDO_REPLICATION" in (pseudo_report["pooled"]["inference_note"] or "")
    assert any(w.startswith("PSEUDO_REPLICATION") for w in pseudo_report["warnings"])


@requires_real_data
def test_pseudo_replication_inflates_significance(real_report: dict, pseudo_report: dict) -> None:
    """伪重复把「不显著」推成「极显著」——这就是默认必须去重的原因。"""
    assert real_report["pooled"]["p_value"] > 0.05
    assert pseudo_report["pooled"]["p_value"] < 1e-6
    assert pseudo_report["pooled"]["chi2"] > 3.0 * real_report["pooled"]["chi2"]


@requires_real_data
def test_dedup_first_and_last_agree_on_real_data(real_report: dict, last_report: dict) -> None:
    """重复记录逐位相同 ⇒ 取首条与取末条结果完全一致。"""
    assert last_report["dedup"] == "last"
    assert last_report["n_periods"] == real_report["n_periods"]
    for key in ("mean_log_score", "mean_brier", "chi2", "rank_le_8_ratio", "rank1_ratio"):
        assert last_report["pooled"][key] == pytest.approx(real_report["pooled"][key], rel=0, abs=0)
    assert last_report["pooled"]["rank_histogram"] == real_report["pooled"]["rank_histogram"]


# ═══════════════════════════════════════════════════════════════
# 10. post-draw 审计
# ═══════════════════════════════════════════════════════════════


@requires_real_data
def test_post_draw_records_section(real_report: dict) -> None:
    """post-draw 段：22 条晚于开奖日，其中 18 条属同期重复追加。"""
    section = real_report["post_draw_records"]
    assert section["available"] is True
    assert section["n"] == ANCHOR_POST_DRAW_N
    assert section["n_in_duplicate_clusters"] == ANCHOR_POST_DRAW_IN_CLUSTERS
    assert section["by_period"] == {
        "2026223": 3,
        "2026226": 13,
        "2026232": 2,
        "2026263": 1,
        "2026276": 1,
        "2026278": 1,
        "2026280": 1,
    }
    assert len(section["records"]) == ANCHOR_POST_DRAW_N
    for item in section["records"]:
        assert item["record_date"] > item["draw_date"]
        assert item["days_after_draw"] >= 1
        assert item["identical_to_first"] is True
        assert set(item) == {
            "period",
            "draw_date",
            "timestamp",
            "record_date",
            "days_after_draw",
            "is_first_record",
            "identical_to_first",
        }
    assert any(w.startswith("POST_DRAW_RECORDS") for w in real_report["warnings"])


def test_post_draw_audit_on_synthetic_data() -> None:
    """合成数据：晚于开奖日的记录被列出，同期早于开奖日的记录不计入。"""
    history = _synthetic_history(
        [1000001, 1000001],
        timestamps=["2026-10-27T22:00:00", "2026-10-28T08:00:00"],
    )
    draws = {1000001: {"wan": 0, "qian": 1, "bai": 2, "shi": 3, "ge": 4, "date": "2026-10-27"}}
    report = ss.score_history(history, draws)
    section = report["post_draw_records"]
    assert section["available"] is True
    assert section["n"] == 1
    assert section["n_in_duplicate_clusters"] == 1
    entry = section["records"][0]
    assert entry["period"] == 1000001
    assert entry["draw_date"] == "2026-10-27"
    assert entry["record_date"] == "2026-10-28"
    assert entry["days_after_draw"] == 1
    assert entry["is_first_record"] is False
    assert entry["identical_to_first"] is True


def test_post_draw_audit_unavailable_without_date_column() -> None:
    """开奖数据无 ``date`` 时该段标记不可用，且不影响评分。"""
    history = _synthetic_history([1000001], timestamps=["2026-10-28T08:00:00"])
    draws = {1000001: {"wan": 0, "qian": 1, "bai": 2, "shi": 3, "ge": 4}}
    report = ss.score_history(history, draws)
    assert report["post_draw_records"]["available"] is False
    assert report["post_draw_records"]["n"] == 0
    assert report["n_periods"] == 1


# ═══════════════════════════════════════════════════════════════
# 11. 阴性 / 阳性对照（尺子既不自欺也要有功效）
# ═══════════════════════════════════════════════════════════════


def test_negative_control_no_signal_on_pure_noise() -> None:
    """阴性对照：已知无信息（10 维均匀 + 小噪声）不得被判为偏离 ln10。

    200 次独立试验，每次 400 观测；t 检验拒绝率须 <= 0.10，秩卡方拒绝率 1..20/200。

    注意口径：均匀分布**加噪声再归一化**并不是「对 ``y`` 无信息」的严格零假设——
    噪声让它比均匀更尖锐（Jensen 不等式），期望 log score 会略高于 ``ln10``。
    故噪声幅度必须小到「该偏置 << 检验标准误」（实测 σ=0.002 时偏置 1.7e-4，
    标准误约 5e-4），否则尺子会正确地拒绝掉这个假零假设（σ=0.01 时拒绝率 0.115），
    那不是尺子失灵而是零假设选错。
    """
    rng = np.random.default_rng(424242)
    trials = 200
    n = 400
    noise_sd = 0.002
    score_rejections = 0
    rank_rejections = 0
    biases = []
    for _ in range(trials):
        probs = 0.1 + rng.normal(0.0, noise_sd, size=(n, 10))
        probs = np.clip(probs, 1e-12, None)
        probs /= probs.sum(axis=1, keepdims=True)
        y = rng.integers(0, 10, size=n)
        scores = ss.log_score(probs, y)
        se = float(scores.std(ddof=1)) / math.sqrt(n)
        bias = float(scores.mean()) - ss.LOG10_REFERENCE
        biases.append(bias)
        if ss.student_t_two_sided_p(bias / se, n - 1) < 0.05:
            score_rejections += 1
        _, _, p_chi = ss.chi2_uniform_test(ss.rank_histogram(probs, y))
        if p_chi < 0.05:
            rank_rejections += 1

    score_rate = score_rejections / trials
    assert abs(float(np.mean(biases))) < 5e-4, "零假设偏置未控制到标准误以下"
    assert score_rate <= 0.10, f"阴性对照 log score 拒绝率 {score_rate:.3f} 过高（谎报信号）"
    assert 1 <= rank_rejections <= 20, f"阴性对照秩卡方拒绝率 {rank_rejections}/200 越界"


@requires_real_data
def test_positive_control_detects_planted_bias() -> None:
    """阳性对照：把真实号码的概率抬高 +0.02（重归一化）后必须被判为显著变好。

    配对 t 检验 p < 1e-6，且秩直方图卡方拒绝均匀 —— 证明尺子有功效。
    """
    history = ss.load_history(HISTORY_PATH)
    draws = ss.load_draws(DRAWS_PATH)
    probs, y = _selected_arrays(history, draws)
    assert probs.shape == (ANCHOR_N_OBS, 10)

    base = ss.log_score(probs, y)
    boosted = probs.copy()
    boosted[np.arange(y.size), y] += 0.02
    boosted /= boosted.sum(axis=1, keepdims=True)
    shifted = ss.log_score(boosted, y)

    improvement = base - shifted
    assert float(improvement.mean()) > 0.0
    se = float(improvement.std(ddof=1)) / math.sqrt(improvement.size)
    t_value = float(improvement.mean()) / se
    assert ss.student_t_two_sided_p(t_value, improvement.size - 1) < 1e-6

    histogram = ss.rank_histogram(boosted, y)
    _, _, p_chi = ss.chi2_uniform_test(histogram)
    assert p_chi < 0.05, "阳性对照下秩直方图应显著偏离均匀"
    assert histogram[0] > 62, "抬高真实号码后 rank1 计数应明显上升"


# ═══════════════════════════════════════════════════════════════
# 12. 边界条件
# ═══════════════════════════════════════════════════════════════


def test_empty_input_is_safe() -> None:
    """n=0 不崩：返回空数组 / nan / 全零计数。"""
    probs = np.zeros((0, 10))
    y = np.zeros(0, dtype=np.int64)
    assert ss.log_score(probs, y).shape == (0,)
    assert ss.brier_score(probs, y).shape == (0,)
    assert ss.rps(probs, y).shape == (0,)
    assert ss.pit_values(probs, y).shape == (0,)
    assert ss.rank_histogram(probs, y).tolist() == [0] * 10
    assert math.isnan(ss.ece(probs, y))
    decomposition = ss.brier_decomposition(probs, y)
    assert (decomposition.reliability, decomposition.resolution) == (0.0, 0.0)
    assert (decomposition.uncertainty, decomposition.residual) == (0.0, 0.0)

    summary = ss.summarize(probs, y)
    assert summary["n_observations"] == 0
    assert math.isnan(summary["mean_log_score"])
    assert math.isnan(summary["mean_brier"])
    assert summary["rank_histogram"] == [0] * 10
    assert len(summary["pit_histogram"]) == 10

    empty_report = ss.score_history([], {})
    assert empty_report["n_periods"] == 0
    assert empty_report["n_observations"] == 0
    assert empty_report["cycle"] == "empty"
    assert empty_report["n_records_raw"] == 0
    assert empty_report["duplicate_periods"] == {}
    assert math.isnan(empty_report["period_delta"]["mean"])


def test_single_observation_is_safe() -> None:
    """n=1 不崩，各指标给出可计算结果。"""
    probs = np.full((1, 10), 0.1)
    y = np.array([3])
    assert ss.log_score(probs, y)[0] == pytest.approx(math.log(10.0))
    assert ss.brier_score(probs, y)[0] == pytest.approx(0.9)
    assert ss.rank_histogram(probs, y).sum() == 1
    summary = ss.summarize(probs, y)
    assert summary["n_observations"] == 1
    assert summary["chi2_df"] == 9


def test_row_sum_violation_raises() -> None:
    """行和偏离 1 超过容差必须抛 ValueError（不静默归一化）。"""
    with pytest.raises(ValueError, match="行和"):
        ss.log_score(np.full((2, 10), 0.2), np.array([1, 2]))
    with pytest.raises(ValueError, match="行和"):
        ss.brier_score(np.full((2, 10), 0.05), np.array([1, 2]))


def test_small_row_sum_deviation_is_tolerated() -> None:
    """生产 ``fused_probs`` 级偏差（~2e-5）必须被接受，不做归一化。"""
    probs = np.full((2, 10), 0.1)
    probs[0, 0] += 2e-5
    probs[1, 0] -= 2e-5
    assert ss.log_score(probs, np.array([0, 0])).shape == (2,)


def test_y_out_of_range_raises() -> None:
    """``y`` 越界必须抛 ValueError。"""
    probs = np.full((3, 10), 0.1)
    with pytest.raises(ValueError, match="越界"):
        ss.log_score(probs, np.array([1, 2, 10]))
    with pytest.raises(ValueError, match="越界"):
        ss.rank_histogram(probs, np.array([-1, 2, 3]))


def test_shape_mismatch_raises() -> None:
    """``y`` 形状与 ``probs.shape[:-1]`` 不一致必须抛 ValueError。"""
    with pytest.raises(ValueError, match="形状"):
        ss.log_score(np.full((2, 10), 0.1), np.array([1, 2, 3]))


def test_invalid_probabilities_raise() -> None:
    """nan / 负概率 / 非整数 y 均须明确报错。"""
    with pytest.raises(ValueError, match="非有限值"):
        ss.log_score(np.full((2, 10), np.nan), np.array([1, 2]))
    with pytest.raises(ValueError, match="负概率"):
        bad = np.full((1, 10), 0.1)
        bad[0, 0] = -0.1
        bad[0, 1] = 0.3
        ss.log_score(bad, np.array([1]))
    with pytest.raises(ValueError, match="非整数"):
        ss.log_score(np.full((1, 10), 0.1), np.array([1.5]))


def test_invalid_dedup_mode_raises() -> None:
    """非法 dedup 模式必须抛 ValueError。"""
    with pytest.raises(ValueError, match="dedup"):
        ss.score_history(_synthetic_history([1000001]), {1000001: [0, 1, 2, 3, 4]}, dedup="median")


# ═══════════════════════════════════════════════════════════════
# 13. score_history 匹配与去重语义
# ═══════════════════════════════════════════════════════════════


def test_score_history_skips_periods_without_draws() -> None:
    """只在 history 与 draws 同时存在的期上计分。"""
    history = _synthetic_history([1000001, 1000002, 1000003])
    draws = {
        1000001: {"wan": 0, "qian": 1, "bai": 2, "shi": 3, "ge": 4},
        1000003: {"wan": 5, "qian": 6, "bai": 7, "shi": 8, "ge": 9},
    }
    report = ss.score_history(history, draws)
    assert report["n_periods"] == 2
    assert report["n_observations"] == 10
    assert report["skipped"][0]["reason"] == "missing_draw"
    assert report["skipped"][0]["period"] == 1000002


def test_score_history_default_dedups_duplicate_periods() -> None:
    """默认 first 去重：同期两条记录只算一期（防伪重复）。"""
    history = _synthetic_history([1000001]) + _synthetic_history([1000001])
    draws = {1000001: {"wan": 0, "qian": 1, "bai": 2, "shi": 3, "ge": 4}}
    report = ss.score_history(history, draws)
    assert report["n_records_raw"] == 2
    assert report["n_periods_unique"] == 1
    assert report["n_periods"] == 1
    assert report["n_observations"] == 5
    assert report["duplicate_periods"] == {"1000001": 2}
    assert report["bit_identical_duplicates"] is True
    assert report["inference_valid"] is True
    assert not any(w.startswith("PSEUDO_REPLICATION") for w in report["warnings"])


def test_score_history_dedup_none_keeps_pseudo_replicas() -> None:
    """``dedup="none"`` 保留全部记录，并标注不可推断。"""
    history = _synthetic_history([1000001]) + _synthetic_history([1000001])
    draws = {1000001: {"wan": 0, "qian": 1, "bai": 2, "shi": 3, "ge": 4}}
    report = ss.score_history(history, draws, dedup="none")
    assert report["n_periods"] == 2
    assert report["n_observations"] == 10
    assert report["inference_valid"] is False
    assert report["pooled"]["inference_valid"] is False
    assert any(w.startswith("PSEUDO_REPLICATION") for w in report["warnings"])


def test_score_history_flags_non_identical_duplicates() -> None:
    """同期重复记录内容不同 ⇒ bit_identical_duplicates=False + NON_IDENTICAL_DUPLICATE。"""
    first = _synthetic_history([1000001])
    second = json.loads(json.dumps(first))
    second[0]["predictions"]["wan"]["fused_probs"] = [
        0.2,
        0.1,
        0.1,
        0.1,
        0.1,
        0.1,
        0.1,
        0.1,
        0.05,
        0.05,
    ]
    history = first + second
    draws = {1000001: {"wan": 0, "qian": 1, "bai": 2, "shi": 3, "ge": 4}}
    report = ss.score_history(history, draws)
    assert report["bit_identical_duplicates"] is False
    assert any(w.startswith("NON_IDENTICAL_DUPLICATE") for w in report["warnings"])
    assert report["duplicate_periods"] == {"1000001": 2}
    # 去重仍取首条（first），首条 wan 对 0 号位命中 ⇒ log score 为 ln10
    assert report["per_position"]["wan"]["mean_log_score"] == pytest.approx(math.log(10.0))


def test_score_history_dedup_last_uses_last_record() -> None:
    """``dedup="last"`` 取末条内容计分。"""
    first = _synthetic_history([1000001])
    second = json.loads(json.dumps(first))
    second[0]["predictions"]["wan"]["fused_probs"] = [
        0.2,
        0.1,
        0.1,
        0.1,
        0.1,
        0.1,
        0.1,
        0.1,
        0.05,
        0.05,
    ]
    draws = {1000001: {"wan": 0, "qian": 1, "bai": 2, "shi": 3, "ge": 4}}
    report = ss.score_history(first + second, draws, dedup="last")
    assert report["n_periods"] == 1
    assert report["per_position"]["wan"]["mean_log_score"] == pytest.approx(-math.log(0.2))


def test_score_history_skips_malformed_predictions() -> None:
    """缺位置 / 概率长度错误 / 行和超差的记录被跳过而非崩溃。"""
    history = _synthetic_history([1000001])
    history[0]["predictions"].pop("ge")
    history.append(
        {
            "period": "1000002",
            "predictions": {position: {"fused_probs": [0.1] * 9} for position in ss.POSITIONS},
        }
    )
    history.append(
        {
            "period": "1000003",
            "predictions": {position: {"fused_probs": [0.5] * 10} for position in ss.POSITIONS},
        }
    )
    draws = {
        1000001: {"wan": 0, "qian": 1, "bai": 2, "shi": 3, "ge": 4},
        1000002: {"wan": 0, "qian": 1, "bai": 2, "shi": 3, "ge": 4},
        1000003: {"wan": 0, "qian": 1, "bai": 2, "shi": 3, "ge": 4},
    }
    report = ss.score_history(history, draws)
    assert report["n_periods"] == 0
    reasons = " ".join(item["reason"] for item in report["skipped"])
    assert "missing_fused_probs" in reasons
    assert "bad_fused_shape" in reasons
    assert "invalid_fused_probs" in reasons


def test_score_history_handles_bad_rows_gracefully() -> None:
    """非法期号 / 非法开奖号码被跳过，不影响其它记录。"""
    history = _synthetic_history([1000001]) + [{"period": "不是期号", "predictions": {}}]
    draws = {
        1000001: {"wan": 0, "qian": 1, "bai": 2, "shi": 3, "ge": 4},
        1000002: {"wan": 0, "qian": 1, "bai": 2, "shi": 3, "ge": 99},
    }
    history.append({"period": "1000002", "predictions": {}})
    report = ss.score_history(history, draws)
    assert report["n_periods"] == 1
    reasons = " ".join(item["reason"] for item in report["skipped"])
    assert "bad_period" in reasons
    assert "bad_draw" in reasons


def test_summarize_reports_rank_threshold_metadata() -> None:
    """summary 携带 rank<=8 / rank1 元数据，便于下游解释口径。"""
    probs = np.full((5, 10), 0.1)
    summary = ss.summarize(probs, np.arange(5))
    assert summary["rank_le_threshold"] == 8
    assert 0.0 <= summary["rank_le_8_ratio"] <= 1.0
    assert 0.0 <= summary["rank1_ratio"] <= 1.0
    assert len(summary["pit_histogram"]) == 10
    assert sum(summary["pit_histogram"]) == 5


# ═══════════════════════════════════════════════════════════════
# 14. CLI（输出目录必须可被环境变量重定向到沙箱）
# ═══════════════════════════════════════════════════════════════


def test_resolve_out_path_precedence(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """显式 ``--out`` > 环境变量目录 > 默认 ``logs/``。"""
    monkeypatch.delenv(ss.OUT_DIR_ENV, raising=False)
    assert ss.resolve_out_path(None, "2026222-2026286") == Path("logs") / (
        "scoring_2026222-2026286.json"
    )
    monkeypatch.setenv(ss.OUT_DIR_ENV, str(tmp_path / "envdir"))
    assert ss.resolve_out_path(None, "c") == tmp_path / "envdir" / "scoring_c.json"
    assert ss.resolve_out_path(tmp_path / "explicit.json", "c") == tmp_path / "explicit.json"


def test_cli_honours_env_out_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI 必须把结果写进 ``PL5_SCORING_OUT_DIR``，绝不写仓库 ``logs/``。"""
    history_path, draws_path = _write_synthetic_dataset(tmp_path)
    out_dir = tmp_path / "scoring_sandbox"
    monkeypatch.setenv(ss.OUT_DIR_ENV, str(out_dir))
    monkeypatch.chdir(tmp_path)

    exit_code = ss.main(["--history", str(history_path), "--draws", str(draws_path)])
    assert exit_code == 0

    written = sorted(out_dir.glob("scoring_*.json"))
    assert len(written) == 1
    payload = json.loads(written[0].read_text(encoding="utf-8"))
    assert payload["n_periods"] == 2
    assert payload["n_observations"] == 10
    assert payload["cycle"] == "1000001-1000002"
    assert payload["dedup"] == "first"
    assert payload["post_draw_records"]["n"] == 0
    assert not (tmp_path / "logs").exists(), "严禁在沙箱 cwd 下创建 logs/"
    assert capsys.readouterr().out.count("strict_scoring") >= 1


def test_cli_dedup_flag(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """``--dedup none`` 报告里 inference_valid=False，且记录全部保留。"""
    history_path, draws_path = _write_synthetic_dataset(tmp_path)
    explicit = tmp_path / "pseudo.json"
    monkeypatch.setenv(ss.OUT_DIR_ENV, str(tmp_path / "envdir"))
    assert (
        ss.main(
            [
                "--history",
                str(history_path),
                "--draws",
                str(draws_path),
                "--out",
                str(explicit),
                "--dedup",
                "none",
                "--quiet",
            ]
        )
        == 0
    )
    payload = json.loads(explicit.read_text(encoding="utf-8"))
    assert payload["dedup"] == "none"
    assert payload["inference_valid"] is True  # 合成数据无重复期 ⇒ 无伪重复
    assert payload["period_delta"]["bootstrap"]["iterations"] == ss.BOOTSTRAP_ITERATIONS


def test_cli_explicit_out_wins_over_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """显式 ``--out`` 优先于环境变量目录。"""
    history_path, draws_path = _write_synthetic_dataset(tmp_path)
    monkeypatch.setenv(ss.OUT_DIR_ENV, str(tmp_path / "envdir"))
    explicit = tmp_path / "explicit" / "report.json"
    exit_code = ss.main(
        [
            "--history",
            str(history_path),
            "--draws",
            str(draws_path),
            "--out",
            str(explicit),
            "--quiet",
        ]
    )
    assert exit_code == 0
    assert explicit.is_file()
    assert not (tmp_path / "envdir").exists()


def test_cli_missing_inputs_return_two(tmp_path: Path) -> None:
    """输入缺失时返回退出码 2（不抛异常）。"""
    missing = tmp_path / "nope.json"
    assert ss.main(["--history", str(missing), "--draws", str(missing)]) == 2


def test_cli_invalid_csv_returns_two(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """CSV 列缺失时返回退出码 2。"""
    history_path, _ = _write_synthetic_dataset(tmp_path)
    bad_csv = tmp_path / "bad.csv"
    bad_csv.write_text("period,date\n1000001,2026-10-27\n", encoding="utf-8")
    monkeypatch.setenv(ss.OUT_DIR_ENV, str(tmp_path / "out"))
    assert ss.main(["--history", str(history_path), "--draws", str(bad_csv)]) == 2


def test_loaders_roundtrip(tmp_path: Path) -> None:
    """``load_history`` / ``load_draws`` 的读取语义（含 date 列透传）。"""
    history_path, draws_path = _write_synthetic_dataset(tmp_path)
    assert len(ss.load_history(history_path)) == 2
    draws = ss.load_draws(draws_path)
    assert draws[1000002]["ge"] == 9
    assert draws[1000002]["date"] == "2026-10-28"
    with pytest.raises(ValueError, match="顶层"):
        bad = tmp_path / "bad.json"
        bad.write_text('{"not": "a list"}', encoding="utf-8")
        ss.load_history(bad)


# ═══════════════════════════════════════════════════════════════
# 16. 幂收缩 power_shrink
# ═══════════════════════════════════════════════════════════════


def test_power_shrink_alpha_one_is_bitwise_identity(
    pooled_arrays: tuple[np.ndarray, np.ndarray],
) -> None:
    """``alpha=1`` 必须逐位恒等（``np.array_equal``，不许 ``allclose``）。"""
    probs, _ = pooled_arrays
    assert np.array_equal(ss.power_shrink(probs, 1.0), probs)
    assert ss.power_shrink(probs, 1.0) is not probs, "必须返回副本而非同一对象"

    rng = np.random.default_rng(5)
    random_probs = rng.dirichlet(np.full(10, 0.4), size=37)
    assert np.array_equal(ss.power_shrink(random_probs, 1.0), random_probs)
    # 行和偏离 1 的输入（生产 fused_probs 级偏差）在 alpha=1 下也须原样返回
    skewed = random_probs.copy()
    skewed[0, 0] += 2e-5
    assert np.array_equal(ss.power_shrink(skewed, 1.0), skewed)


def test_power_shrink_alpha_zero_is_uniform() -> None:
    """``alpha=0`` 每行恰好 0.1（±1e-15）。"""
    rng = np.random.default_rng(9)
    probs = rng.dirichlet(np.full(10, 0.3), size=25)
    shrunk = ss.power_shrink(probs, 0.0)
    np.testing.assert_allclose(shrunk, 0.1, atol=1e-15, rtol=0)
    np.testing.assert_allclose(shrunk.sum(axis=1), 1.0, atol=1e-15, rtol=0)


def test_power_shrink_does_not_mutate_input() -> None:
    """输出独立：调用前后入参逐位不变。"""
    rng = np.random.default_rng(13)
    probs = rng.dirichlet(np.full(10, 0.5), size=11)
    snapshot = probs.copy()
    for alpha in (0.0, 0.25, 0.5, 1.0, 2.0):
        ss.power_shrink(probs, alpha)
    assert np.array_equal(probs, snapshot)


def test_power_shrink_preserves_top_k_order(
    pooled_arrays: tuple[np.ndarray, np.ndarray],
) -> None:
    """严格单调 ⇒ 任意 ``alpha > 0`` 保持完整排序（含 top-8），真实数据与随机数据各测一遍。"""
    probs, _ = pooled_arrays
    base_order = np.argsort(-probs, axis=1)
    for alpha in (0.05, 0.1, 0.25, 0.5, 0.75, 1.0):
        shrunk = ss.power_shrink(probs, alpha)
        order = np.argsort(-shrunk, axis=1)
        assert np.array_equal(order[:, :8], base_order[:, :8]), f"alpha={alpha} 破坏了 top-8"
        assert np.array_equal(order, base_order), f"alpha={alpha} 破坏了完整排序"

    rng = np.random.default_rng(17)
    random_probs = rng.dirichlet(np.full(10, 0.6), size=200)
    random_order = np.argsort(-random_probs, axis=1)
    for alpha in (0.05, 0.1, 0.25, 0.5, 0.75, 1.0):
        order = np.argsort(-ss.power_shrink(random_probs, alpha), axis=1)
        assert np.array_equal(order[:, :8], random_order[:, :8])


def test_power_shrink_rejects_invalid_alpha_and_probs() -> None:
    """非法 alpha（负/非有限/非数值）与非法 probs 均须抛 ValueError。"""
    probs = np.full((2, 10), 0.1)
    for bad in (-0.01, float("nan"), float("inf"), -float("inf")):
        with pytest.raises(ValueError, match="alpha"):
            ss.power_shrink(probs, bad)
    with pytest.raises(ValueError, match="alpha"):
        ss.power_shrink(probs, "0.5")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="非有限值"):
        ss.power_shrink(np.full((2, 10), np.nan), 0.5)
    with pytest.raises(ValueError, match="行和"):
        ss.power_shrink(np.full((2, 10), 0.2), 0.5)
    negative = np.full((1, 10), 0.1)
    negative[0, 0] = -0.05
    negative[0, 1] = 0.25
    with pytest.raises(ValueError, match="负概率"):
        ss.power_shrink(negative, 0.5)


def test_power_shrink_handles_leading_dims() -> None:
    """``(..., 10)`` 输入逐行归一化，形状保持不变。"""
    probs = np.full((3, 4, 10), 0.1)
    probs[0, 0] = [0.5] + [0.5 / 9] * 9
    shrunk = ss.power_shrink(probs, 0.5)
    assert shrunk.shape == probs.shape
    np.testing.assert_allclose(shrunk.sum(axis=-1), 1.0, atol=1e-15)


def test_power_shrink_handles_zero_probability() -> None:
    """含 0 概率的行不产生 nan（由 1e-12 下限保护），且排序仍保持。"""
    probs = np.array([[0.55, 0.45] + [0.0] * 8])
    shrunk = ss.power_shrink(probs, 0.5)
    assert np.all(np.isfinite(shrunk))
    assert float(shrunk.sum()) == pytest.approx(1.0)
    assert np.array_equal(np.argsort(-shrunk, axis=1), np.argsort(-probs, axis=1))


# ═══════════════════════════════════════════════════════════════
# 17. 锐化偏置分解 shrink_diagnostic
# ═══════════════════════════════════════════════════════════════


def test_jensen_bias_is_nonnegative() -> None:
    """Jensen 下界：任意正概率矩阵上 ``jensen_bias >= 0``（模块的数学地基）。"""
    rng = np.random.default_rng(20261028)
    worst = np.inf
    for _ in range(200):
        size = int(rng.integers(1, 60))
        concentration = np.full(10, rng.uniform(0.1, 5.0))
        probs = rng.dirichlet(concentration, size=size)
        y = rng.integers(0, 10, size=size)
        diagnostic = ss.shrink_diagnostic(probs, y)
        worst = min(worst, float(diagnostic["jensen_bias"]))
        assert diagnostic["jensen_bias"] >= -1e-12
    assert worst >= -1e-12


@requires_real_data
def test_shrink_diagnostic_anchors(shrink_diag: dict) -> None:
    """B / O / G / gain_ratio / alpha_star / 解析近似全部对齐团队核算值。"""
    assert shrink_diag["base_ln10"] == pytest.approx(ss.LOG10_REFERENCE, rel=1e-15)
    assert shrink_diag["n_observations"] == ANCHOR_N_OBS
    assert shrink_diag["jensen_bias"] == pytest.approx(ANCHOR_JENSEN_BIAS, abs=1e-6)
    assert shrink_diag["observed_excess"] == pytest.approx(ANCHOR_OBSERVED_EXCESS, abs=1e-6)
    assert shrink_diag["conditional_gain"] == pytest.approx(ANCHOR_CONDITIONAL_GAIN, abs=1e-6)
    assert shrink_diag["gain_ratio"] == pytest.approx(ANCHOR_GAIN_RATIO, abs=1e-3)
    assert shrink_diag["alpha_star"] == pytest.approx(ANCHOR_ALPHA_STAR, abs=1e-9)
    assert shrink_diag["alpha_star_analytic"] == pytest.approx(ANCHOR_ALPHA_STAR_ANALYTIC, abs=1e-3)
    assert len(shrink_diag["grid"]) == 151
    assert len(shrink_diag["curve"]) == len(shrink_diag["grid"])
    assert shrink_diag["grid"] == [round(v * 0.01, 4) for v in range(151)]
    # 曲线两端：alpha=0 恰为 ln10，alpha=1 为现状均值
    assert shrink_diag["curve"][0] == pytest.approx(ss.LOG10_REFERENCE, abs=1e-15)
    assert shrink_diag["curve"][100] == pytest.approx(ANCHOR_MEAN_LOG_SCORE, abs=1e-6)
    assert min(shrink_diag["curve"]) == pytest.approx(shrink_diag["curve"][8], abs=1e-12)


@requires_real_data
def test_shrink_diagnostic_observed_excess_matches_period_delta(
    shrink_diag: dict, real_report: dict
) -> None:
    """``observed_excess`` 必须与 ``period_delta.mean`` 是同一个量（两条路径互相校验）。"""
    assert shrink_diag["observed_excess"] == pytest.approx(
        real_report["period_delta"]["mean"], abs=1e-12
    )
    assert shrink_diag["conditional_gain"] == pytest.approx(
        shrink_diag["jensen_bias"] - shrink_diag["observed_excess"], abs=1e-15
    )


@requires_real_data
def test_shrink_diagnostic_alpha_star_matches_analytic(shrink_diag: dict) -> None:
    """同号且 G 较小时，网格最优与 ``G/(2B)`` 应相差 ≤0.02；否则跳过并说明。"""
    bias = float(shrink_diag["jensen_bias"])
    gain = float(shrink_diag["conditional_gain"])
    if bias <= 0.0 or gain <= 0.0 or gain > bias / 2.0:
        pytest.skip(f"B={bias:.6f}, G={gain:.6f} 不满足解析近似的适用条件（G>0 且 G<=B/2）")
    assert abs(shrink_diag["alpha_star"] - shrink_diag["alpha_star_analytic"]) <= 0.02


@requires_real_data
def test_shrink_diagnostic_per_position_gains(pooled_arrays: tuple[np.ndarray, np.ndarray]) -> None:
    """逐位置条件增益：wan/bai 为负（越压越好）、ge 为正且最大。"""
    probs, y = pooled_arrays
    by_position: dict[str, tuple[list, list]] = {p: ([], []) for p in ss.POSITIONS}
    for index, position in enumerate(ss.POSITIONS * ANCHOR_N_PERIODS):
        by_position[position][0].append(probs[index])
        by_position[position][1].append(int(y[index]))

    gains = {}
    for position in ss.POSITIONS:
        rows, actual = by_position[position]
        diagnostic = ss.shrink_diagnostic(np.vstack(rows), np.asarray(actual, dtype=np.int64))
        gains[position] = diagnostic["conditional_gain"]
        assert diagnostic["jensen_bias"] >= 0.0
        assert gains[position] == pytest.approx(
            ANCHOR_POSITION_CONDITIONAL_GAIN[position], abs=1e-3
        )
    assert gains["wan"] < 0.0 and gains["bai"] < 0.0
    assert gains["ge"] > 0.0 and gains["ge"] > gains["qian"]


@requires_real_data
def test_per_position_jensen_bias_hides_the_gain(
    pooled_arrays: tuple[np.ndarray, np.ndarray],
) -> None:
    """逐位置 ``jensen_bias`` 冻结：每个位置都在 1.7e-2 ~ 2.1e-2 量级。

    这一条是「wan/bai 该不该单独压平」这个问题的**否定性证据**：逐位置
    ``jensen_bias`` 全部显著为正且量级相近（0.0170~0.0215），而逐位置
    ``conditional_gain`` 只有 ±0.017 且正负混杂 —— 即「该压多少」的可用信号
    比「压平本身造成的偏置」还小，逐位置单独定 ``alpha`` 是在拟合噪声。
    """
    probs, y = pooled_arrays
    by_position = _split_by_position(probs, y)

    for position in ss.POSITIONS:
        rows, actual = by_position[position]
        diagnostic = ss.shrink_diagnostic(rows, actual)
        assert diagnostic["jensen_bias"] == pytest.approx(
            ANCHOR_POSITION_JENSEN_BIAS[position], abs=1e-6
        )
        assert diagnostic["alpha_star"] == pytest.approx(
            ANCHOR_POSITION_ALPHA_STAR[position], abs=1e-9
        )
        analytic = diagnostic["alpha_star_analytic"]
        assert analytic == pytest.approx(ANCHOR_POSITION_ALPHA_STAR_ANALYTIC[position], abs=1e-3)
        # 解析最优为负 ⇒ 不可行 ⇒ 网格最优必然落在 0.00 边界。
        assert (analytic < 0.0) == (diagnostic["alpha_star"] == 0.0)


@requires_real_data
def test_per_position_shrink_not_separable_at_this_sample_size(
    pooled_arrays: tuple[np.ndarray, np.ndarray],
) -> None:
    """逐位置 alpha=0.08 的期级配对检验：全部不显著 ⇒ 不支持逐位置单独压平。

    ``n=62`` 下逐位置配对的 ``se`` 约为 0.02，而效应量本身只有 0.004~0.023，
    所以即便 ``wan``/``bai`` 的点估计看起来「越压越好」，也无法与 0 区分。
    """
    probs, y = pooled_arrays
    by_position = _split_by_position(probs, y)

    for position in ss.POSITIONS:
        rows, actual = by_position[position]
        result = ss.evaluate_fixed_alpha(rows, actual, alphas=(0.08,), n_positions_per_period=1)[
            "results"
        ]["0.08"]
        expected_delta, expected_t, expected_p = ANCHOR_POSITION_FIXED_ALPHA_08[position]
        assert result["delta_vs_alpha1"] == pytest.approx(expected_delta, abs=1e-6)
        assert result["t"] == pytest.approx(expected_t, abs=1e-3)
        assert result["p_value"] == pytest.approx(expected_p, abs=1e-3)
        # 关键断言：无一显著。
        assert result["p_value"] > 0.05


def test_shrink_diagnostic_empty_input() -> None:
    """n=0 不崩：标量为 nan，curve 为空。"""
    diagnostic = ss.shrink_diagnostic(np.zeros((0, 10)), np.zeros(0, dtype=np.int64))
    assert math.isnan(diagnostic["jensen_bias"])
    assert math.isnan(diagnostic["alpha_star"])
    assert diagnostic["curve"] == []
    assert diagnostic["n_observations"] == 0


def test_shrink_diagnostic_rejects_bad_grid() -> None:
    """非法 alpha 网格必须抛 ValueError。"""
    probs = np.full((3, 10), 0.1)
    y = np.arange(3)
    for bad in ([], [-0.1, 0.5], [float("nan")]):
        with pytest.raises(ValueError, match="alphas"):
            ss.shrink_diagnostic(probs, y, alphas=bad)


# ═══════════════════════════════════════════════════════════════
# 18. 固定常数 alpha 评估 evaluate_fixed_alpha
# ═══════════════════════════════════════════════════════════════


@requires_real_data
def test_evaluate_fixed_alpha_anchors(pooled_arrays: tuple[np.ndarray, np.ndarray]) -> None:
    """固定 alpha 的 log score / 配对差 / t / p 全部对齐团队核算值。"""
    probs, y = pooled_arrays
    report = ss.evaluate_fixed_alpha(probs, y)
    assert report["baseline_alpha"] == 1.0
    assert report["n_periods"] == ANCHOR_N_PERIODS
    assert report["n_observations"] == ANCHOR_N_OBS
    assert report["n_positions_per_period"] == 5
    assert report["alphas"] == [0.0, 0.25, 0.5, 0.75, 1.0]
    for alpha, expected in ANCHOR_FIXED_ALPHA_LOG_SCORE.items():
        entry = report["results"][str(alpha)]
        assert entry["mean_log_score"] == pytest.approx(expected, abs=1e-6)
        assert entry["delta_vs_alpha1"] == pytest.approx(ANCHOR_FIXED_ALPHA_DELTA[alpha], abs=1e-6)
        assert len(entry["per_period_delta"]) == ANCHOR_N_PERIODS
        expected_t = ANCHOR_FIXED_ALPHA_T[alpha]
        if expected_t is None:
            assert entry["t"] is None
            assert entry["p_value"] is None
            assert entry["degenerate_reason"] is not None
        else:
            assert entry["t"] == pytest.approx(expected_t, abs=0.02)
            assert 0.0 <= entry["p_value"] <= 0.06


@requires_real_data
def test_evaluate_fixed_alpha_degenerate_t_is_none(
    pooled_arrays: tuple[np.ndarray, np.ndarray],
) -> None:
    """``alpha=0``（每期恰为 ln10）与 ``alpha=1``（配对差恒 0）的 t/p 必须是 ``None``。

    注意：``alpha=0`` 的配对差序列本身有波动（基准逐期变化），硬算配对 t 会得到
    ``-period_delta.t``；本模块按「该 arm 零方差 ⇒ 无可检验配对差」口径返回 ``None``。
    """
    probs, y = pooled_arrays
    report = ss.evaluate_fixed_alpha(probs, y, alphas=(0.0, 1.0))
    zero = report["results"]["0.0"]
    one = report["results"]["1.0"]
    assert zero["t"] is None and zero["p_value"] is None
    assert zero["degenerate_reason"] == "arm_period_scores_constant"
    assert one["t"] is None and one["p_value"] is None
    assert one["degenerate_reason"] == "paired_delta_constant"
    assert zero["delta_vs_alpha1"] == pytest.approx(-ANCHOR_DELTA_MEAN, abs=1e-6)


def test_evaluate_fixed_alpha_requires_divisible_blocks() -> None:
    """观测数不能被每期位置数整除时必须明确报错。"""
    with pytest.raises(ValueError, match="整除"):
        ss.evaluate_fixed_alpha(np.full((7, 10), 0.1), np.arange(7), n_positions_per_period=5)
    with pytest.raises(ValueError, match="n_positions_per_period"):
        ss.evaluate_fixed_alpha(np.full((5, 10), 0.1), np.arange(5), n_positions_per_period=0)
    with pytest.raises(ValueError, match="alphas"):
        ss.evaluate_fixed_alpha(np.full((5, 10), 0.1), np.arange(5), alphas=())
    with pytest.raises(ValueError, match="非法 alpha"):
        ss.evaluate_fixed_alpha(np.full((5, 10), 0.1), np.arange(5), alphas=(-0.5,))


def test_evaluate_fixed_alpha_uses_alpha1_baseline_even_if_absent() -> None:
    """即使 alphas 不含 1.0，配对基准仍取 ``alpha=1``。"""
    rng = np.random.default_rng(23)
    probs = rng.dirichlet(np.full(10, 0.4), size=50)
    y = rng.integers(0, 10, size=50)
    report = ss.evaluate_fixed_alpha(probs, y, alphas=(0.5,), n_positions_per_period=5)
    baseline = float(np.mean(ss.log_score(probs, y)))
    half = float(np.mean(ss.log_score(ss.power_shrink(probs, 0.5), y)))
    entry = report["results"]["0.5"]
    assert entry["mean_log_score"] == pytest.approx(half, abs=1e-15)
    assert entry["delta_vs_alpha1"] == pytest.approx(half - baseline, abs=1e-15)
    assert report["n_periods"] == 10


def test_evaluate_fixed_alpha_empty() -> None:
    """n=0 不崩，per_period_delta 为空、t 为 None。"""
    report = ss.evaluate_fixed_alpha(np.zeros((0, 10)), np.zeros(0, dtype=np.int64))
    entry = report["results"]["0.5"]
    assert entry["t"] is None
    assert entry["degenerate_reason"] == "no_observations"
    assert entry["per_period_delta"] == []
    assert report["n_periods"] == 0


# ═══════════════════════════════════════════════════════════════
# 19. alpha_star 的 bootstrap 置信区间
# ═══════════════════════════════════════════════════════════════


@requires_real_data
def test_shrink_bootstrap_ci_anchor(pooled_arrays: tuple[np.ndarray, np.ndarray]) -> None:
    """1000 次期级 bootstrap（seed 20261028）的 95% CI = [0.00, 0.66]（±0.02）。"""
    probs, y = pooled_arrays
    payload = ss.shrink_bootstrap_ci(probs, y, iterations=1000, seed=ss.BOOTSTRAP_SEED)
    assert payload["iterations"] == 1000
    assert payload["seed"] == ss.BOOTSTRAP_SEED
    assert payload["resample_unit"] == "period"
    assert payload["n_periods"] == ANCHOR_N_PERIODS
    assert payload["alpha_star"] == pytest.approx(ANCHOR_ALPHA_STAR, abs=1e-9)
    assert payload["median"] == pytest.approx(0.08, abs=1e-9)
    assert payload["ci_low"] == pytest.approx(ANCHOR_ALPHA_STAR_CI[0], abs=0.02)
    assert payload["ci_high"] == pytest.approx(ANCHOR_ALPHA_STAR_CI[1], abs=0.02)
    assert sum(payload["counts"].values()) == 1000
    assert all(float(key) <= 1.5 for key in payload["counts"])


@requires_real_data
def test_shrink_bootstrap_ci_is_reproducible(pooled_arrays: tuple[np.ndarray, np.ndarray]) -> None:
    """同一 seed 两次调用逐位相同；不同 seed 允许不同但仍在网格上。"""
    probs, y = pooled_arrays
    first = ss.shrink_bootstrap_ci(probs, y, iterations=200, seed=12345)
    second = ss.shrink_bootstrap_ci(probs, y, iterations=200, seed=12345)
    assert first["ci_low"] == second["ci_low"]
    assert first["ci_high"] == second["ci_high"]
    assert first["counts"] == second["counts"]
    other = ss.shrink_bootstrap_ci(probs, y, iterations=200, seed=999)
    assert set(other["counts"]).issubset({str(a) for a in np.round(np.arange(0.0, 1.501, 0.01), 4)})


@requires_real_data
def test_block_alpha_matrix_matches_direct_curve(
    pooled_arrays: tuple[np.ndarray, np.ndarray],
) -> None:
    """bootstrap 用的「期块充分统计量」与直接重算的曲线必须一致（内部一致性）。"""
    probs, y = pooled_arrays
    grid = ss._alpha_grid(None)
    blocks = ss._period_blocks(probs.shape[0], 5)
    matrix = ss._block_alpha_matrix(probs, y, grid, blocks)
    direct = np.asarray(ss._alpha_curve(probs, y, grid))
    assert matrix.shape == (ANCHOR_N_PERIODS, grid.size)
    assert float(np.max(np.abs(matrix.mean(axis=0) - direct))) < 1e-12
    assert float(np.max(np.abs(matrix.sum(axis=0) / ANCHOR_N_PERIODS - direct))) < 1e-12


def test_shrink_bootstrap_ci_rejects_bad_arguments() -> None:
    """非法 iterations / level / 不可整除的块大小必须抛 ValueError。"""
    probs = np.full((10, 10), 0.1)
    y = np.arange(10)
    with pytest.raises(ValueError, match="iterations"):
        ss.shrink_bootstrap_ci(probs, y, iterations=0)
    with pytest.raises(ValueError, match="level"):
        ss.shrink_bootstrap_ci(probs, y, iterations=5, level=1.5)
    with pytest.raises(ValueError, match="整除"):
        ss.shrink_bootstrap_ci(np.full((7, 10), 0.1), np.arange(7), iterations=5)
    empty = ss.shrink_bootstrap_ci(np.zeros((0, 10)), np.zeros(0, dtype=np.int64), iterations=5)
    assert math.isnan(empty["alpha_star"])
    assert empty["counts"] == {}


# ═══════════════════════════════════════════════════════════════
# 20. 报告集成：shrink 扩展块（可选、默认不附加）
# ═══════════════════════════════════════════════════════════════


@requires_real_data
def test_report_omits_shrink_block_by_default(real_report: dict) -> None:
    """默认报告不含 ``shrink`` 键，保证既有口径的字节内容不变。"""
    assert "shrink" not in real_report


@requires_real_data
def test_report_shrink_block_matches_frozen_anchors() -> None:
    """``--shrink`` 附加的块必须逐项复现第三节的冻结锚点。

    这条同时是 ``_period_major_arrays`` 的**顺序正确性**回归：若把
    ``score_history`` 内部的位置优先池化数组直接喂给定点评估，期级配对
    会被切成错误的时间块，``t`` 就会明显偏离 -1.92 / -2.36 / -2.80。
    """
    report = ss.build_report(HISTORY_PATH, DRAWS_PATH, with_shrink=True)
    shrink = report["shrink"]

    assert shrink["n_periods"] == ANCHOR_N_PERIODS
    assert shrink["n_observations"] == ANCHOR_N_OBS
    assert shrink["alpha_grid"]["size"] == 151

    pooled = shrink["pooled"]
    assert pooled["jensen_bias"] == pytest.approx(ANCHOR_JENSEN_BIAS, abs=1e-6)
    assert pooled["observed_excess"] == pytest.approx(ANCHOR_OBSERVED_EXCESS, abs=1e-6)
    assert pooled["conditional_gain"] == pytest.approx(ANCHOR_CONDITIONAL_GAIN, abs=1e-6)
    assert pooled["alpha_star"] == pytest.approx(ANCHOR_ALPHA_STAR, abs=1e-9)
    assert len(pooled["curve"]) == 151

    fixed = shrink["fixed_alpha"]["results"]
    for alpha, expected in ANCHOR_FIXED_ALPHA_LOG_SCORE.items():
        assert fixed[str(alpha)]["mean_log_score"] == pytest.approx(expected, abs=1e-6)
        assert fixed[str(alpha)]["delta_vs_alpha1"] == pytest.approx(
            ANCHOR_FIXED_ALPHA_DELTA[alpha], abs=1e-6
        )
        expected_t = ANCHOR_FIXED_ALPHA_T[alpha]
        if expected_t is None:
            assert fixed[str(alpha)]["t"] is None
        else:
            assert fixed[str(alpha)]["t"] == pytest.approx(expected_t, abs=0.02)

    bootstrap = shrink["bootstrap"]
    assert bootstrap["seed"] == ss.BOOTSTRAP_SEED
    assert bootstrap["iterations"] == ss.SHRINK_BOOTSTRAP_ITERATIONS
    assert bootstrap["ci_low"] == pytest.approx(ANCHOR_ALPHA_STAR_CI[0], abs=0.02)
    assert bootstrap["ci_high"] == pytest.approx(ANCHOR_ALPHA_STAR_CI[1], abs=0.02)

    for position in ss.POSITIONS:
        block = shrink["per_position"][position]
        assert block["jensen_bias"] == pytest.approx(
            ANCHOR_POSITION_JENSEN_BIAS[position], abs=1e-6
        )
        assert block["conditional_gain"] == pytest.approx(
            ANCHOR_POSITION_CONDITIONAL_GAIN[position], abs=1e-3
        )
        assert "curve" not in block


@requires_real_data
def test_report_with_shrink_is_json_serialisable() -> None:
    """扩展块必须是纯 JSON 原生类型（``None`` 而非 nan，列表而非 ndarray）。"""
    report = ss.build_report(
        HISTORY_PATH,
        DRAWS_PATH,
        bootstrap_iterations=200,
        with_shrink=True,
    )
    text = json.dumps(report, ensure_ascii=False, allow_nan=False)
    restored = json.loads(text)
    assert restored["shrink"]["pooled"]["jensen_bias"] == pytest.approx(
        ANCHOR_JENSEN_BIAS, abs=1e-6
    )
    assert restored["shrink"]["fixed_alpha"]["results"]["0.0"]["t"] is None


@requires_real_data
def test_cli_shrink_flag_writes_extension_block(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``--shrink`` 必须把扩展块写进 JSON，并打印一行收缩摘要。"""
    out_dir = tmp_path / "scoring_sandbox"
    monkeypatch.setenv(ss.OUT_DIR_ENV, str(out_dir))

    exit_code = ss.main(
        [
            "--history",
            str(HISTORY_PATH),
            "--draws",
            str(DRAWS_PATH),
            "--cycle",
            "2026286",
            "--shrink",
            "--bootstrap-iterations",
            "200",
        ]
    )
    assert exit_code == 0

    written = sorted(out_dir.glob("scoring_2026286.json"))
    assert len(written) == 1
    payload = json.loads(written[0].read_text(encoding="utf-8"))
    assert "shrink" in payload
    assert payload["shrink"]["pooled"]["jensen_bias"] == pytest.approx(ANCHOR_JENSEN_BIAS, abs=1e-6)


# ═══════════════════════════════════════════════════════════════
# 21. 红线：零生产依赖、零 IO 副作用
# ═══════════════════════════════════════════════════════════════


def _module_imports(path: Path) -> set[str]:
    """收集模块的全部 import 目标（含相对导入，用点前缀表示）。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                imported.add("." * node.level + (node.module or ""))
            elif node.module:
                imported.add(node.module)
    return imported


def test_module_has_no_project_internal_imports() -> None:
    """模块不得依赖项目内其它模块（零生产依赖红线，AST 级校验）。"""
    imported = _module_imports(Path(ss.__file__))
    assert imported, "至少应有 stdlib / numpy 依赖"
    forbidden_roots = {"src", "pl5_guard", "pl5_keepalive"}
    offenders = {name for name in imported if name.split(".")[0] in forbidden_roots}
    assert not offenders, f"strict_scoring 引用了项目内部模块: {offenders}"
    assert any(name.split(".")[0] == "numpy" for name in imported)


def test_pure_functions_contain_no_io_calls() -> None:
    """纯函数体内不得出现落盘调用（``open`` / ``mkdir`` / ``write_text`` / ``json.dump``）。"""
    pure_functions = {
        "log_score",
        "brier_score",
        "brier_decomposition",
        "rps",
        "rank_histogram",
        "pit_values",
        "ece",
        "summarize",
        "score_history",
        "chi2_uniform_test",
        "chi2_upper_tail",
        "student_t_two_sided_p",
        "beta_regularized",
        "power_shrink",
        "shrink_diagnostic",
        "evaluate_fixed_alpha",
        "shrink_bootstrap_ci",
        "_dedup_records",
        "_period_delta_stats",
        "_post_draw_audit",
        "_validate_probs",
        "_block_alpha_matrix",
        "_alpha_curve",
    }
    tree = ast.parse(Path(ss.__file__).read_text(encoding="utf-8"))
    io_names = {
        "open",
        "write",
        "write_text",
        "write_bytes",
        "mkdir",
        "makedirs",
        "dump",
        "dump_json",
    }
    checked = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef) or node.name not in pure_functions:
            continue
        checked += 1
        for inner in ast.walk(node):
            if not isinstance(inner, ast.Call):
                continue
            func = inner.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
            assert name not in io_names, f"{node.name} 内出现 IO 调用: {name}"
    assert checked == len(pure_functions), f"未检查到全部纯函数（实际 {checked}）"


def test_pure_functions_do_not_touch_filesystem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """纯函数调用前后目录内容不变（零 IO 副作用）。"""
    monkeypatch.chdir(tmp_path)
    before = sorted(os.listdir(tmp_path))
    probs = np.full((6, 10), 0.1)
    y = np.arange(6) % 10
    ss.summarize(probs, y)
    ss.score_history(_synthetic_history([1000001]), {1000001: [0, 1, 2, 3, 4]})
    assert sorted(os.listdir(tmp_path)) == before
