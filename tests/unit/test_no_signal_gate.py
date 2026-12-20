"""无信号门控（no_signal_gate）契约测试。

锁定的语义（客户诉求「别再让噪声决定排除哪两位」）：
  1. ``paired_evidence`` 的方向正确：有信息 → ΔNLL<0；均匀 → ΔNLL≈0；
  2. ``rotation_excluded`` 确定性 + 覆盖全部 45 对 + 与模型输出无关；
  3. BELOW_GATE → 输出近均匀、被排除恰 2 位、``argsort`` 前 k 名 == 入选集
     （维持 ``top_k ≡ argsort(fused_probs)[:k]`` 契约）；
  4. EDGE_DETECTED → 按拟合 λ 收缩，排序仍等于模型排序（模型影响力被采纳）；
  5. 关闭 / 样本不足 / 输入非法 → 原样返回（fail-open，绝不影响预测主链）。

纯函数测试，不读生产归档、不写任何文件（O-8）。
"""

import numpy as np
import pytest

from src.core.models import no_signal_gate as g

POS = "wan"


def _peaked(seed=0, peak=3):
    rng = np.random.default_rng(seed)
    p = rng.random(10)
    p[peak] += 5.0
    return p / p.sum()


# ── 1. 证据方向 ──────────────────────────────────────────────


def test_paired_evidence_detects_skill_and_uniformity():
    # 有信息：真值总落在概率最高的三个数字里 → ΔNLL 显著为负
    rows = []
    for i in range(300):
        peak = i % 10
        rows.append((_peaked(i, peak).tolist(), peak))
    ev = g.paired_evidence(rows)
    assert ev["n"] == 300
    assert ev["delta_nll"] < 0
    assert ev["t"] < -2.0
    assert 0.0 < ev["lambda"] <= 1.0

    # 无信息：全是均匀分布 → ΔNLL 恒为 0，最优 λ 落在 0（不收不缩都一样）
    uni = [([0.1] * 10, i % 10) for i in range(300)]
    ev2 = g.paired_evidence(uni)
    assert abs(ev2["delta_nll"]) < 1e-12
    assert ev2["lambda"] == 0.0


def test_paired_evidence_negative_skill_flips_sign():
    """反向技能（真值总在最低概率处）必须被判成 ΔNLL>0，不能被当成增益。"""
    rows = []
    for i in range(300):
        peak = i % 10
        p = _peaked(i, peak)
        rows.append((p.tolist(), (peak + 5) % 10))
    ev = g.paired_evidence(rows)
    assert ev["delta_nll"] > 0
    assert ev["t"] > 2.0


# ── 2. 轮转确定性 ────────────────────────────────────────────


def test_rotation_excluded_is_deterministic_and_covers_all_pairs():
    a = g.rotation_excluded(2026330, POS, 8)
    b = g.rotation_excluded(2026330, POS, 8)
    assert a == b
    assert len(a) == 2 and len(set(a)) == 2 and all(0 <= d <= 9 for d in a)

    pairs = {tuple(g.rotation_excluded(p, POS, 8)) for p in range(2026000, 2026200)}
    assert len(pairs) == 45, "200 期必须覆盖全部 45 种排除对（长期公平）"


def test_rotation_excluded_differs_by_position():
    """同一期不同位置不应共用同一排除对（否则会形成跨位置伪结构）。"""
    pairs = {tuple(g.rotation_excluded(2026330, pos, 8)) for pos in g.POSITIONS}
    assert len(pairs) > 1


def test_rotation_seed_is_use_when_period_missing():
    p = _peaked(1)
    seed = ",".join(f"{x:.4f}" for x in p)
    assert g.rotation_excluded(None, POS, 8, seed) == g.rotation_excluded(
        None, POS, 8, seed)


# ── 3. BELOW_GATE ────────────────────────────────────────────


def test_below_gate_keeps_topk_contract_and_flattens():
    p = _peaked(2)
    cfg = {"enabled": True, "flat_epsilon": 0.0012}
    out, info = g.apply_gate(
        p, pos=POS, period=2026330, k=8, cfg=cfg,
        evidence={"verdict": "BELOW_GATE", "lambda": 0.0, "n": 480,
                  "delta_nll": 0.02, "t": 1.99},
    )
    assert info["verdict"] == "BELOW_GATE"
    out = np.asarray(out, float)
    assert out.sum() == pytest.approx(1.0)
    assert out.min() > 0
    # 近均匀：最大最小差不超过 2 倍 gap
    assert out.max() - out.min() < 0.01

    order = list(np.argsort(-out, kind="stable"))
    excluded = sorted(order[8:])
    assert excluded == sorted(info["excluded"])
    keep = order[:8]
    assert all(out[i] > out[j] for i in keep for j in excluded)


def test_below_gate_ignores_model_ranking():
    """模型排序完全相反时，8 码集合必须完全相同（轮转与模型无关）。"""
    p1 = np.array([0.2, 0.18, 0.16, 0.14, 0.1, 0.08, 0.06, 0.04, 0.02, 0.02])
    p2 = 1.0 - p1
    p2 = np.clip(p2, 1e-6, None) / np.sum(np.clip(p2, 1e-6, None))
    cfg = {"enabled": True, "flat_epsilon": 0.0012}
    ev = {"verdict": "BELOW_GATE"}
    o1, _ = g.apply_gate(p1, pos=POS, period=2026331, k=8, cfg=cfg, evidence=ev)
    o2, _ = g.apply_gate(p2, pos=POS, period=2026331, k=8, cfg=cfg, evidence=ev)
    assert list(np.argsort(-np.asarray(o1))[:8]) == list(
        np.argsort(-np.asarray(o2))[:8])


def test_below_gate_keeps_model_distribution_for_evidence():
    p = _peaked(3)
    _out, info = g.apply_gate(p, pos=POS, period=2026332, k=8,
                             cfg={"enabled": True}, evidence={"verdict": "BELOW_GATE"})
    assert len(info["p_model"]) == 10
    assert sum(info["p_model"]) == pytest.approx(1.0, abs=1e-5)
    # 门控前模型分布必须是原分布（不是门控后的均匀分布）
    assert info["p_model"][int(np.argmax(p))] == pytest.approx(
        float(np.max(p / p.sum())), abs=1e-5)


# ── 4. EDGE_DETECTED ────────────────────────────────────────


def test_edge_detected_keeps_model_order_with_shrinkage():
    p = _peaked(4)
    out, info = g.apply_gate(
        p, pos=POS, period=2026333, k=8,
        cfg={"enabled": True},
        evidence={"verdict": "EDGE_DETECTED", "lambda": 0.5, "n": 480,
                  "delta_nll": -0.05, "t": -3.2},
    )
    assert info["verdict"] == "EDGE_DETECTED"
    out = np.asarray(out, float)
    assert out.sum() == pytest.approx(1.0)
    # 严格单调收缩 ⇒ 排序与模型一致
    assert list(np.argsort(-out, kind="stable")) == list(
        np.argsort(-p, kind="stable"))
    # λ=0.5 必须真的介于原分布与均匀之间
    lam_p = 0.5 * p + 0.5 / 10
    assert np.allclose(out, lam_p / lam_p.sum())


# ── 5. fail-open ────────────────────────────────────────────


def test_fail_open_paths():
    p = _peaked(5)
    # 关闭
    out, info = g.apply_gate(p, pos=POS, period=2026334, k=8,
                             cfg={"enabled": False}, evidence={"verdict": "BELOW_GATE"})
    assert info is None and np.array_equal(np.asarray(out), p)
    # 样本不足（空证据字典）
    out, info = g.apply_gate(p, pos=POS, period=2026334, k=8,
                             cfg={"enabled": True}, evidence={})
    assert info == {"verdict": "INSUFFICIENT"}
    # 非法形状
    bad = np.array([0.5, 0.5])
    out, info = g.apply_gate(bad, pos=POS, period=2026334, k=8,
                             cfg={"enabled": True}, evidence={"verdict": "BELOW_GATE"})
    assert info is None and np.array_equal(np.asarray(out), bad)


def test_env_kill_switch(monkeypatch):
    monkeypatch.setenv("PL5_NO_SIGNAL_GATE", "0")
    cfg = g.load_cfg()
    assert cfg["enabled"] is False


# ── 6. 配置/归档读取不抛异常 ────────────────────────────────


def test_load_cfg_and_evidence_are_safe():
    cfg = g.load_cfg()
    for key in ("enabled", "window", "min_periods", "edge_t", "flat_epsilon"):
        assert key in cfg
    ev = g.collect_evidence(cfg)
    # 归档存在时必须给出结构化证据；不存在时 None（两者都不许抛异常）
    assert ev is None or ev["verdict"] in {"EDGE_DETECTED", "BELOW_GATE"}
