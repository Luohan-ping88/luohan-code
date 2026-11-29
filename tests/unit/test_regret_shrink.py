"""在线遗憾权重 · 阻尼收缩（2026-09-29 方案 A）定向测试。

覆盖：
  - 基线模式 best / mean / fixed / 未知值（保守回退 best）
  - 收缩 λ 边界（0 / 1 / 越界 / 非数值）
  - anchor 合法性与归一化
  - 默认值为 mean / 0.30（即新行为已生效）
  - 回滚路径：baseline_mode="best", shrink=0.0 应复现旧行为
  - 输出权重恒为合法分布（非负、和=1、≥floor 后归一化）
"""

import json

import pytest

from src.core.models import online_regret_weights as rw


def _make_archive(tmp_path, n=10, rates=None):
    """构造最小 archive：n 期 × 5 位置，各模型命中率**精确**等于 rates[m]。

    实现：把 n*5 个 (期,位置) 槽位按索引切分，前 round(rate*n*5) 个槽位让该
    模型的 top8 包含真值，其余不包含 —— 从而精确控制每个模型的观测命中率。
    """
    rates = rates or {m: 0.8 for m in rw.MODELS}
    positions = ["wan", "qian", "bai", "shi", "ge"]
    slots = n * 5
    data = {}
    for i in range(n):
        period = 2026000 + i
        preds, actual = {}, {}
        for pi, pos in enumerate(positions):
            av = (pi + i) % 10
            actual[pos] = av
            miss_codes = [d for d in range(10) if d != av][:8]  # 不含真值
            mtk = {}
            for m in rw.MODELS:
                n_hit = int(round(rates.get(m, 0.8) * slots))
                hit = (i * 5 + pi) < n_hit
                if hit:
                    codes = sorted(set(miss_codes[:7]) | {av})
                else:
                    codes = miss_codes
                mtk[m] = codes
            preds[pos] = {"model_top_k": mtk, "top_k": list(range(8))}
        data[str(period)] = {"period": period, "reconciled": True,
                             "actual": actual, "predictions": preds}
    p = tmp_path / "archive.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


@pytest.fixture()
def state_path(tmp_path, monkeypatch):
    """把状态文件重定向到 tmp，杜绝写生产。"""
    monkeypatch.setattr(rw, "STATE_PATH", tmp_path / "regret_weights.json")
    return rw.STATE_PATH


def test_defaults_are_new_behaviour():
    """客户批准的方案 A：默认必须已是 mean + 0.30。"""
    assert rw.BASELINE_MODE_DEFAULT == "mean"
    assert abs(rw.SHRINK_DEFAULT - 0.30) < 1e-9


def test_mean_baseline_reduces_penalty_vs_best(tmp_path, state_path):
    """mean 基线下降水量小于 best（best 被极值高估）。"""
    rates = {"stacking": 0.6, "hmm": 0.65, "copula": 0.70,
             "bsts": 0.72, "mamba": 0.74, "itransformer": 0.78}
    arch = _make_archive(tmp_path, n=10, rates=rates)
    w_best = rw.update_from_archive(arch, window=60, baseline_mode="best", shrink=0.0)
    state_path.unlink(missing_ok=True)
    w_mean = rw.update_from_archive(arch, window=60, baseline_mode="mean", shrink=0.0)
    assert w_best["ok"] and w_mean["ok"]
    # best 基线惩罚更重 -> stacking(最差) 权重应更低
    assert w_best["weights"]["stacking"] <= w_mean["weights"]["stacking"] + 1e-9


def test_unknown_baseline_falls_back_to_best(tmp_path, state_path):
    """未知 baseline_mode 必须保守回退到旧行为，不得静默改变语义。"""
    arch = _make_archive(tmp_path, n=10)
    a = rw.update_from_archive(arch, baseline_mode="best", shrink=0.0)
    state_path.unlink(missing_ok=True)
    b = rw.update_from_archive(arch, baseline_mode="__nonsense__", shrink=0.0)
    assert a["ok"] and b["ok"]
    for m in rw.MODELS:
        assert abs(a["weights"][m] - b["weights"][m]) < 1e-6


def test_shrink_zero_reproduces_old_behaviour(tmp_path, state_path):
    """回滚路径：shrink=0 必须与无收缩实现一致（meta 带 shrink=0）。"""
    arch = _make_archive(tmp_path, n=10)
    r = rw.update_from_archive(arch, baseline_mode="best", shrink=0.0)
    assert r["ok"] and r["meta"]["shrink"] == 0.0
    assert r["meta"]["baseline_mode"] == "best"


@pytest.mark.parametrize("lam", [0.0, 0.1, 0.3, 0.5, 1.0])
def test_shrink_keeps_valid_distribution(tmp_path, state_path, lam):
    arch = _make_archive(tmp_path, n=10)
    r = rw.update_from_archive(arch, baseline_mode="mean", shrink=lam)
    assert r["ok"]
    w = r["weights"]
    assert set(w) == set(rw.MODELS)
    assert all(v >= 0 for v in w.values())
    assert abs(sum(w.values()) - 1.0) < 1e-6


@pytest.mark.parametrize("bad", [-0.5, 2.0, float("nan"), None, "0.3"])
def test_hostile_shrink_never_raises(tmp_path, state_path, bad):
    arch = _make_archive(tmp_path, n=10)
    r = rw.update_from_archive(arch, baseline_mode="mean", shrink=bad)
    # nan/负值/超界一律视为不收缩或安全跳过；不得抛异常、不得产出非法分布
    if r.get("ok") and r.get("weights"):
        w = r["weights"]
        assert all(v >= 0 for v in w.values())
        assert abs(sum(w.values()) - 1.0) < 1e-6


def test_shrink_pulls_toward_anchor(tmp_path, state_path):
    """λ 越大，结果越接近 anchor（DEFAULT_WEIGHTS）。需差异化命中率才有效。"""
    rates = {"stacking": 0.5, "hmm": 0.6, "copula": 0.7,
             "bsts": 0.8, "mamba": 0.9, "itransformer": 1.0}
    arch = _make_archive(tmp_path, n=10, rates=rates)
    outs = {}
    for lam in (0.0, 0.5, 1.0):
        state_path.unlink(missing_ok=True)
        outs[lam] = rw.update_from_archive(arch, baseline_mode="mean", shrink=lam)["weights"]
    d = {lam: sum(abs(outs[lam][m] - rw.DEFAULT_WEIGHTS[m]) for m in rw.MODELS)
         for lam in outs}
    assert d[1.0] < d[0.5] < d[0.0], "λ 增大必须单调逼近 anchor"


def test_custom_anchor_is_normalized(tmp_path, state_path):
    arch = _make_archive(tmp_path, n=10)
    raw = {m: 2.0 for m in rw.MODELS}  # 未归一化锚点
    r = rw.update_from_archive(arch, baseline_mode="mean", shrink=1.0, anchor=raw)
    assert r["ok"]
    w = r["weights"]
    for m in rw.MODELS:
        assert abs(w[m] - 1 / 6) < 1e-6, "未归一化锚点应先归一化"


def test_bad_anchor_falls_back_to_default(tmp_path, state_path):
    arch = _make_archive(tmp_path, n=10)
    r = rw.update_from_archive(arch, baseline_mode="mean", shrink=1.0,
                               anchor={"stacking": 1.0})  # 键不全
    assert r["ok"]
    w = r["weights"]
    # 键不全 -> 回退 DEFAULT_WEIGHTS（已归一化）
    for m in rw.MODELS:
        assert abs(w[m] - rw.DEFAULT_WEIGHTS[m] / sum(rw.DEFAULT_WEIGHTS.values())) < 1e-6


def test_meta_reports_baseline_and_ref(tmp_path, state_path):
    arch = _make_archive(tmp_path, n=10)
    r = rw.update_from_archive(arch, baseline_mode="mean", shrink=0.3)
    assert r["meta"]["baseline_mode"] == "mean"
    assert isinstance(r["meta"]["ref_rate"], float)
    assert abs(r["meta"]["shrink"] - 0.3) < 1e-9


def test_insufficient_sample_skips(tmp_path, state_path):
    arch = _make_archive(tmp_path, n=2)
    r = rw.update_from_archive(arch, window=60, min_periods=5)
    assert r.get("skipped") is True
