"""在线遗憾权重 · 非对称收缩语义锁（2026-11-14）。

锁什么
------
`update_from_archive` 里 `regret = max(0.0, ref - rates[m])` 是**单边** clamp：
只计落后量、不计领先量。它容易被误读成「丢弃奖励的 bug」而被改成双侧
`abs(ref - rates[m])` 或去掉 clamp —— 两种改法都有实测反证：

  真实 archive（n=60，copula 最优 rate=0.8133，ref(mean)=0.7900，eta=0.10，
  shrink=0.30，floor=0.05，cur=logs/regret_weights.json 当日值）：

    形态                      copula Δw        L∞(Δw)       后果
    单边 clamp（现状）        +9.838e-06       7.721e-05    决策盲区，不写盘
    去掉 clamp（允许负）      +1.900e-04       1.900e-04    越 floor 写盘（19.3 倍）
    双侧 abs                  -1.701e-04       1.701e-04    **符号翻转：最优模型被降权**

所以单边 clamp 是「把上行奖励压成下行惩罚的 1/19」，属于隐性多样性保护
（与 2026-09-29 实测的噪声容忍悖论同向），不是待修的缺陷。

本测试用两组数据：
  - 合成 archive（_make_archive，精确控制命中率）→ 测方向与非对称性质
  - 真实锚点硬编码（VERIFIED_*）→ 数值回归锁，实现一改立刻红
"""
import json
import math

import pytest

from src.core.models import online_regret_weights as rw


# ── 2026-11-14 实测锚点（真实 archive + 当日 regret state）──────────────
# 用途：数值回归。实现或默认参数被改动时这里先红，避免「悄悄变了也没人知道」。
VERIFIED_RATES = {"stacking": 0.7967, "hmm": 0.7967, "copula": 0.8133,
                  "bsts": 0.79, "mamba": 0.76, "itransformer": 0.7833}
VERIFIED_CUR = {"stacking": 0.250082, "hmm": 0.15017, "copula": 0.150171,
                "bsts": 0.100092, "mamba": 0.149283, "itransformer": 0.200202}
VERIFIED_REF = 0.7900
VERIFIED_BEST = "copula"
VERIFIED_BEST_DW_SINGLE = 9.838e-06     # 单边 clamp
VERIFIED_BEST_DW_NOCLAMP = 1.900e-04    # 去掉 clamp
VERIFIED_BEST_DW_ABS = -1.701e-04       # 双侧 abs（符号翻转）


def _make_archive(tmp_path, n=10, rates=None):
    """构造最小 archive：n 期 × 5 位置，各模型命中率精确等于 rates[m]。

    与 test_regret_shrink._make_archive 同构（此处独立实现，避免测试间耦合）。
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
            miss_codes = [d for d in range(10) if d != av][:8]
            mtk = {}
            for m in rw.MODELS:
                n_hit = int(round(rates.get(m, 0.8) * slots))
                if (i * 5 + pi) < n_hit:
                    mtk[m] = sorted(set(miss_codes[:7]) | {av})
                else:
                    mtk[m] = miss_codes
            preds[pos] = {"model_top_k": mtk, "top_k": list(range(8))}
        data[str(period)] = {"period": period, "reconciled": True,
                             "actual": actual, "predictions": preds}
    p = tmp_path / "archive.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


@pytest.fixture()
def state_path(tmp_path, monkeypatch):
    monkeypatch.setattr(rw, "STATE_PATH", tmp_path / "regret_weights.json")
    return rw.STATE_PATH


def _recompute(mode, rates, cur, ref, eta=0.10, shrink=0.30, floor=0.05):
    """三种 clamp 形态的纯计算对照（本测试自带的反例，不参与生产校验）。

    mode: "single"（现状）/ "none"（去掉 clamp）/ "abs"（双侧）
    """
    anc = {m: rw.DEFAULT_WEIGHTS[m] for m in rw.MODELS}
    s0 = sum(anc.values())
    anc = {m: anc[m] / s0 for m in rw.MODELS}

    new_w = {}
    for m in rw.MODELS:
        r = rates[m]
        if mode == "single":
            reg = max(0.0, ref - r)
        elif mode == "none":
            reg = ref - r
        else:
            reg = abs(ref - r)
        new_w[m] = cur[m] * math.exp(-eta * reg)
    s = sum(new_w.values())
    new_w = {m: v / s for m, v in new_w.items()}
    for m in rw.MODELS:
        new_w[m] = max(new_w[m], floor)
    s = sum(new_w.values())
    new_w = {m: v / s for m, v in new_w.items()}
    new_w = {m: (1 - shrink) * new_w[m] + shrink * anc[m] for m in rw.MODELS}
    s = sum(new_w.values())
    return {m: v / s for m, v in new_w.items()}


# ── 数值回归锁（真实锚点）────────────────────────────────────────────
def test_real_archive_single_clamp_rewards_best():
    """单边 clamp 下最优模型 Δw 必须为正（奖励经归一化传递，未被惩罚）。"""
    out = _recompute("single", VERIFIED_RATES, VERIFIED_CUR, VERIFIED_REF)
    dw = out[VERIFIED_BEST] - VERIFIED_CUR[VERIFIED_BEST]
    assert dw > 0, "单边 clamp 下最优模型被降权了: Δw=%.3e" % dw
    assert abs(dw - VERIFIED_BEST_DW_SINGLE) < 1e-8, (
        "最优模型 Δw 偏离实测锚点 %.3e（实得 %.3e）——若改了 eta/shrink/floor "
        "或 DEFAULT_WEIGHTS 请同步更新锚点" % (VERIFIED_BEST_DW_SINGLE, dw)
    )


def test_real_archive_unclamped_is_same_sign_larger():
    """去掉 clamp 后同号且约 19 倍 ⇒ 单边 clamp 是「衰减奖励」而非「丢弃奖励」。"""
    out_s = _recompute("single", VERIFIED_RATES, VERIFIED_CUR, VERIFIED_REF)
    out_n = _recompute("none", VERIFIED_RATES, VERIFIED_CUR, VERIFIED_REF)
    dw_s = out_s[VERIFIED_BEST] - VERIFIED_CUR[VERIFIED_BEST]
    dw_n = out_n[VERIFIED_BEST] - VERIFIED_CUR[VERIFIED_BEST]
    assert dw_s * dw_n > 0, "单边与无 clamp 的 Δw 应同号，实得 %+.3e / %+.3e" % (dw_s, dw_n)
    ratio = abs(dw_n) / abs(dw_s)
    assert 15.0 < ratio < 25.0, "压缩比应约 19 倍，实得 %.1f 倍" % ratio
    assert abs(dw_n - VERIFIED_BEST_DW_NOCLAMP) < 1e-6


@pytest.mark.parametrize("mode", ["single", "none", "abs"])
def test_real_archive_within_or_beyond_deadzone(mode):
    """只有单边 clamp 让真实分差落在决策盲区（不写盘）；另两种都会越 floor。"""
    out = _recompute(mode, VERIFIED_RATES, VERIFIED_CUR, VERIFIED_REF)
    linf = max(abs(out[m] - VERIFIED_CUR[m]) for m in rw.MODELS)
    if mode == "single":
        assert linf < rw.DECISION_FLOOR_DEFAULT, (
            "单边 clamp 应留在决策盲区内，实得 L∞=%.3e >= floor=%.1e"
            % (linf, rw.DECISION_FLOOR_DEFAULT)
        )
    else:
        assert linf > rw.DECISION_FLOOR_DEFAULT, (
            "%s 形态应越过决策盲区（这是它不可采用的实证依据之一），实得 L∞=%.3e" % (mode, linf)
        )


def test_abs_clamp_inverts_best_direction():
    """双侧 abs 会把最优模型降权（符号翻转）——这是禁止改成 abs 的直接依据。

    若有人把 `max(0.0, ref - rates[m])` 改成 `abs(ref - rates[m])`，本测试与
    test_real_archive_single_clamp_rewards_best 会同时红。
    """
    out = _recompute("abs", VERIFIED_RATES, VERIFIED_CUR, VERIFIED_REF)
    dw = out[VERIFIED_BEST] - VERIFIED_CUR[VERIFIED_BEST]
    assert dw < 0, "双侧 abs 下最优模型应被降权（反例成立性检查），实得 Δw=%+.3e" % dw
    assert abs(dw - VERIFIED_BEST_DW_ABS) < 1e-6


# ── 行为性质（合成 archive，精确控制命中率）──────────────────────────
def test_synthetic_best_up_worst_down(tmp_path, state_path):
    """强分差下：最优模型权重上升、最差模型权重下降（方向正确性）。"""
    rates = {"stacking": 0.80, "hmm": 0.75, "copula": 0.70,
             "bsts": 0.65, "mamba": 0.60, "itransformer": 0.55}
    arch = _make_archive(tmp_path, n=20, rates=rates)
    before = rw.load_weights() or dict(rw.DEFAULT_WEIGHTS)
    r = rw.update_from_archive(arch, window=20, eta=1.0)
    after = r["weights"]
    assert after["stacking"] > before["stacking"], "最优模型应升权"
    assert after["itransformer"] < before["itransformer"], "最差模型应降权"


def test_synthetic_asymmetric_attenuation(tmp_path, state_path):
    """上行奖励必须弱于下行惩罚（非对称），即 |Δw_best| < |Δw_worst|。"""
    rates = {"stacking": 0.80, "hmm": 0.75, "copula": 0.70,
             "bsts": 0.65, "mamba": 0.60, "itransformer": 0.55}
    arch = _make_archive(tmp_path, n=20, rates=rates)
    before = rw.load_weights() or dict(rw.DEFAULT_WEIGHTS)
    r = rw.update_from_archive(arch, window=20, eta=1.0)
    after = r["weights"]
    dw_best = after["stacking"] - before["stacking"]
    dw_worst = after["itransformer"] - before["itransformer"]
    assert dw_best > 0 > dw_worst
    assert abs(dw_best) < abs(dw_worst), (
        "非对称性丢失：|Δw_best|=%.3e 应小于 |Δw_worst|=%.3e" % (abs(dw_best), abs(dw_worst))
    )


def test_synthetic_equal_rates_no_change(tmp_path, state_path):
    """所有模型命中率相同 ⇒ regret 全 0 ⇒ 权重不经乘法更新改变（只受 shrink 影响）。"""
    rw.update_from_archive(_make_archive(tmp_path, n=10, rates={m: 0.8 for m in rw.MODELS}),
                           window=10, eta=1.0)
    arch2 = _make_archive(tmp_path, n=10, rates={m: 0.8 for m in rw.MODELS})
    before = rw.load_weights()
    r = rw.update_from_archive(arch2, window=10, eta=1.0)
    after = r["weights"]
    linf = max(abs(after[m] - before[m]) for m in rw.MODELS)
    assert linf < 1e-9, "等命中率下不应产生权重位移，实得 L∞=%.3e" % linf
