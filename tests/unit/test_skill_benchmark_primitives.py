"""scripts/analysis/skill_benchmark.py 统计原语契约测试（2026-12-06）。

该脚本在 ec63287 新增，此前 0% 覆盖。这里锁定其可复现的具体数值行为：
- 概率裁剪/归一化、NLL/Brier/Top-k；
- Wilson 区间、Newey-West HAC 区间（含 n<3 的降级分支）；
- JSONL 半行快照降级（遇到不完整行即停止，只取完整行）；
- 开奖历史解析容错；
- 折内权重拟合与优化失败时的均匀降级。
"""

import importlib.util
import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "skill_benchmark", ROOT / "scripts" / "analysis" / "skill_benchmark.py"
)
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)


@pytest.mark.unit
def test_norm_clips_nonpositive_and_normalizes():
    out = sb.norm([0.0, -1.0, 4.0])
    assert out.shape == (3,)
    assert (out > 0).all()
    assert out.sum() == pytest.approx(1.0)
    assert int(np.argmax(out)) == 2
    # 裁剪到 EPS 后的具体分量可复现
    denom = 4.0 + 2 * sb.EPS
    assert out[0] == pytest.approx(sb.EPS / denom)
    assert out[2] == pytest.approx(4.0 / denom)


@pytest.mark.unit
def test_nll_and_brier_exact_values():
    probs = np.array([[0.5, 0.5], [0.25, 0.75]])
    y = np.array([0, 1])
    nll = sb.nll_vec(probs, y)
    assert nll[0] == pytest.approx(-math.log(0.5))
    assert nll[1] == pytest.approx(-math.log(0.75))
    brier = sb.brier_vec(probs, y)
    assert brier[0] == pytest.approx(0.5)
    assert brier[1] == pytest.approx(0.125)


@pytest.mark.unit
def test_topk_hit_exact_membership():
    probs = np.array([[0.7, 0.2, 0.1], [0.1, 0.6, 0.3]])
    y = np.array([0, 2])
    assert sb.topk_hit(probs, y, 1).tolist() == [1.0, 0.0]
    # 第二行真值 2 排在第 2 位：Top-2 命中、Top-1 未命中
    assert sb.topk_hit(probs, y, 2).tolist() == [1.0, 1.0]
    assert sb.topk_hit(probs, y, 3).tolist() == [1.0, 1.0]


@pytest.mark.unit
def test_wilson_known_interval_and_empty_sample():
    lo, hi = sb.wilson(5, 10)
    # 5/10 的 95% Wilson 区间标准值
    assert lo == pytest.approx(0.2366, abs=1e-3)
    assert hi == pytest.approx(0.7634, abs=1e-3)
    nan_lo, nan_hi = sb.wilson(0, 0)
    assert math.isnan(nan_lo) and math.isnan(nan_hi)


@pytest.mark.unit
def test_newey_west_degenerate_samples_return_nan_bounds():
    m, lo, hi = sb.newey_west_ci(np.array([]))
    assert math.isnan(m) and math.isnan(lo) and math.isnan(hi)
    m, lo, hi = sb.newey_west_ci(np.array([-0.3]))
    assert m == pytest.approx(-0.3)
    assert math.isnan(lo) and math.isnan(hi)


@pytest.mark.unit
def test_newey_west_constant_series_has_zero_width_and_negative_upper():
    m, lo, hi = sb.newey_west_ci(np.array([-0.2] * 6))
    assert m == pytest.approx(-0.2)
    assert lo == pytest.approx(-0.2)
    assert hi == pytest.approx(-0.2)
    # 结论契约：均值<0 且上界<0 ⇒ beats_uniform 的判定依据
    assert m < 0 and hi < 0


@pytest.mark.unit
def test_newey_west_negative_autocorrelation_shrinks_interval():
    d = np.array([1.0, -1.0, 1.0, -1.0, 1.0, -1.0])
    m, lo, hi = sb.newey_west_ci(d, lag=5)
    assert m == pytest.approx(0.0)
    # 负自协方差使 HAC 方差低于 iid 方差 ⇒ 区间宽度小于 2*1.96/sqrt(n)
    assert (hi - lo) < 2 * 1.959964 / math.sqrt(6)
    assert lo < 0 < hi


@pytest.mark.unit
def test_metrics_exact_and_empty_sample():
    assert sb.metrics(np.zeros((0, 10)), np.array([], dtype=int)) == {"n": 0}

    probs = np.array([[0.7, 0.3], [0.2, 0.8], [0.6, 0.4]])
    y = np.array([0, 1, 1])
    entry = sb.metrics(probs, y)
    expected_nll = (-math.log(0.7) - math.log(0.8) - math.log(0.4)) / 3
    expected_brier = (0.18 + 0.08 + 0.72) / 3
    assert entry["n"] == 3
    assert entry["nll"] == pytest.approx(expected_nll)
    assert entry["brier"] == pytest.approx(expected_brier)
    assert entry["top1"] == pytest.approx(2 / 3)
    assert entry["top3"] == pytest.approx(1.0)
    assert len(entry["top1_wilson"]) == 2


@pytest.mark.unit
def test_load_jsonl_stops_at_partial_line(tmp_path):
    path = tmp_path / "rows.jsonl"
    path.write_text(
        '{"a": 1}\n\n{"a": 2}\n{"a": 3',  # 末行为半行（运行中进程追加）
        encoding="utf-8",
    )
    rows = sb.load_jsonl(path)
    assert [r["a"] for r in rows] == [1, 2]


@pytest.mark.unit
def test_load_history_skips_invalid_lines(tmp_path, monkeypatch):
    raw = tmp_path / "data" / "raw" / "pl5_history.txt"
    raw.parent.mkdir(parents=True)
    raw.write_text(
        "\n".join(
            [
                "2026001 2026-12-01 1 2 3 4 5",
                "x 2026-12-01 1 2 3 4 5",  # 首列非数字 → 跳过
                "2026002 1 2 3",  # 字段不足 → 跳过
                "2026003 2026-12-01 9 8 7 6 5 4",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(sb, "ROOT", tmp_path)
    assert sb.load_history() == {
        2026001: [1, 2, 3, 4, 5],
        2026003: [9, 8, 7, 6, 5],
    }


@pytest.mark.unit
def test_fit_weights_prefers_accurate_model():
    rng = np.random.default_rng(7)
    n, m, k = 30, 6, 10
    y = rng.integers(0, k, size=n)
    probs = np.full((n, m, k), 1.0 / k)
    for i in range(n):
        probs[i, 0, :] = 0.01
        probs[i, 0, y[i]] = 0.9
        probs[i, 0, :] /= probs[i, 0, :].sum()

    w = sb.fit_weights(probs, y)
    assert w.sum() == pytest.approx(1.0)
    assert int(np.argmax(w)) == 0
    assert w[0] > 0.5


@pytest.mark.unit
def test_fit_weights_falls_back_to_uniform_when_optimizer_fails(monkeypatch):
    def _fail(*_args, **_kwargs):
        return SimpleNamespace(success=False, fun=float("inf"), x=np.zeros(len(sb.MODELS)))

    monkeypatch.setattr(sb, "minimize", _fail)
    probs = np.full((4, len(sb.MODELS), 10), 0.1)
    y = np.array([0, 1, 2, 3])
    w = sb.fit_weights(probs, y)
    assert np.allclose(w, np.full(len(sb.MODELS), 1 / len(sb.MODELS)))
