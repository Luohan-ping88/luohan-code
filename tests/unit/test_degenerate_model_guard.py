"""degenerate_model_guard 单元测试：退化判定 / min_active / 权重归一 / fail-open。"""
from __future__ import annotations

from src.core.models import degenerate_model_guard as dg

UNIFORM = [0.1] * 10
SHARP = [0.5] + [0.5 / 9] * 9


def _recs(counts: dict[str, int]) -> list[dict]:
    """counts: model -> 'u'(uniform) or 's'(sharp); 生成 count 条记录。"""
    out = []
    for _ in range(3):
        mp = {m: (UNIFORM if v == "u" else SHARP) for m, v in counts.items()}
        out.append({"model_probs": mp})
    return out


def test_assess_excludes_near_uniform():
    a = dg.assess(
        _recs({"stacking": "u", "hmm": "u", "copula": "s", "bsts": "u", "mamba": "s", "itransformer": "s"}),
        kl_threshold=0.01,
        min_active=2,
    )
    assert set(a["excluded"]) == {"stacking", "hmm", "bsts"}
    assert set(a["active"]) == {"copula", "mamba", "itransformer"}


def test_min_active_respected_when_all_degenerate():
    # 全部近均匀：仍保留 min_active 个（KL 最高的，此处全为 0，按顺序取前 min_active）
    a = dg.assess(
        _recs({m: "u" for m in dg.MODEL_NAMES}),
        kl_threshold=0.01,
        min_active=2,
    )
    assert len(a["active"]) == 2
    assert len(a["excluded"]) == 4


def test_apply_guard_renormalizes_weights():
    a = dg.assess(
        _recs({"stacking": "u", "hmm": "u", "copula": "s", "bsts": "u", "mamba": "s", "itransformer": "s"}),
        kl_threshold=0.01,
        min_active=2,
    )
    w = {m: 1 / 6 for m in dg.MODEL_NAMES}
    out = dg.apply_guard_to_weights(w, a)
    for m in a["excluded"]:
        assert out[m] == 0.0
    assert abs(sum(out.values()) - 1.0) < 1e-9
    for m in a["active"]:
        assert abs(out[m] - 1 / 3) < 1e-9


def test_kl_uniform_computation():
    assert abs(dg._kl_uniform(UNIFORM)) < 1e-9
    kl = dg._kl_uniform(SHARP)
    assert kl > 0.3  # 0.5*log(5) + 0.5*log(0.5/9/0.1)... >0


def test_observe_shadow_fail_open(monkeypatch, tmp_path):
    monkeypatch.setenv("PL5_DEGENERATE_GUARD_DIR", str(tmp_path))
    monkeypatch.setenv("PL5_DEGENERATE_GUARD", "1")
    monkeypatch.setenv("PL5_DEGENERATE_GUARD_ALL", "1")
    # 正常观测不应抛异常
    for i in range(6):
        dg.observe(
            period=2026001 + i // 5,
            position="wan",
            model_probs={m: UNIFORM for m in dg.MODEL_NAMES},
            config={"enabled": True, "mode": "shadow", "report_every": 5},
        )
    # 缺 model_probs 键不应抛
    dg.observe(period=1, position="wan", model_probs={}, config={"enabled": True})
    # 报告文件应被写出（report_every=5，6 次调用触发一次）
    files = list(tmp_path.glob("degenerate_*.jsonl"))
    assert files, "shadow report not written"


def test_observe_disabled_noop():
    # 未启用直接返回 False，不写盘
    assert dg.observe(period=1, position="wan", model_probs={}, config={"enabled": False}) is False
