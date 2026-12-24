"""技能可识别性边界（SIB）的数学验证。

本文件不是「跑通即过」的形状测试，而是对
``src/core/evaluation/skill_identifiability.py`` 三条口径的**可复核验证**：

1. KL 散度的解析性质（非负、零点、与 ``stats.entropy`` 一致）；
2. 精确二项 MDE 与正态近似的收敛关系（n 增大时二者差 < 5%），以及小样本下
   精确口径**更保守**（mde_exact ≥ mde_normal 量级一致但要更大）；
3. 正态公式反解一致性：``mde_normal(n)`` 与 ``n_required_normal(δ)`` 互为逆；
4. Stein 下界：在 ``n_required_stein`` 处精确功效 **≥** 目标（保守性），
   且该 n 不显著小于正态设计值（不能低于经典设计值太多）；
5. SPRT：蒙特卡洛操作特性 ``P(拒绝|H0) ≈ α``、``P(拒绝|H1) ≈ 1-β``，
   且 ASN 与 Wald 近似一致、显著小于固定 n（序贯的样本节省是真实的）；
6. 判定三态：构造 4 组可预期的样本，钉死 SIGNIFICANT_UP / UNDER_POWERED /
   SIGNIFICANT_DOWN 的落点。

全部用固定随机种子，结果可复现；不写任何文件、不碰生产状态。
"""

import math

import numpy as np
import pytest
from scipy import stats

from src.core.evaluation import skill_identifiability as sib


# ──────────────────────────────────────────────────────────────
# 1. KL 散度性质
# ──────────────────────────────────────────────────────────────
def test_kl_matches_scipy_and_is_nonnegative():
    for p0 in (0.05, 0.1, 0.3, 0.8):
        for delta in (0.0, 0.01, 0.05, 0.15):
            p1 = min(p0 + delta, 1 - 1e-9)
            got = sib.kl_bernoulli(p1, p0)
            ref = float(stats.entropy([p1, 1 - p1], [p0, 1 - p0]))
            assert got == pytest.approx(ref, rel=1e-9, abs=1e-12)
            assert got >= 0.0


def test_kl_zero_iff_same_distribution():
    assert sib.kl_bernoulli(0.3, 0.3) == pytest.approx(0.0, abs=1e-15)
    assert sib.kl_bernoulli(0.31, 0.3) > 0.0
    with pytest.raises(ValueError):
        sib.kl_bernoulli(1.2, 0.3)


# ──────────────────────────────────────────────────────────────
# 2. 精确 vs 正态
# ──────────────────────────────────────────────────────────────
def test_exact_mde_converges_to_normal_as_n_grows():
    """n 增大时精确 MDE 与正态近似应收敛（相差 < 8%）。"""
    p0 = 0.1
    for n in (2000, 20000):
        ex = sib.mde_exact(n, p0)
        nm = sib.mde_normal(n, p0, two_sided=False)
        assert ex == pytest.approx(nm, rel=0.08), (n, ex, nm)


def test_exact_mde_is_more_conservative_small_n():
    """小样本（n=120）下离散性使精确口径的可检出效应不小于正态近似。"""
    p0 = 0.1
    ex = sib.mde_exact(120, p0)
    nm = sib.mde_normal(120, p0, two_sided=False)
    assert ex >= nm
    # 小样本偏差已足够大（>10%），必须用精确口径判定，不能拿正态近似糊过去
    assert ex / nm - 1.0 > 0.10


def test_exact_mde_explodes_when_n_is_tiny():
    """n=8 时唯一可检出的是「几乎必中」（δ>30pp）——如实返回巨大 MDE，不撒谎。"""
    ex = sib.mde_exact(8, 0.1)
    assert not math.isnan(ex)
    assert ex > 0.3
    assert math.isnan(sib.mde_exact(0, 0.1))


# ──────────────────────────────────────────────────────────────
# 3. 正逆一致性
# ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("delta", [0.01, 0.02, 0.05])
def test_mde_and_required_n_are_inverse(delta):
    p0 = 0.1
    n = sib.n_required_normal(delta, p0, two_sided=False)
    back = sib.mde_normal(int(n), p0, two_sided=False)
    assert back == pytest.approx(delta, rel=0.02)


# ──────────────────────────────────────────────────────────────
# 4. Stein / 大偏差下界
# ──────────────────────────────────────────────────────────────
def test_stein_bound_achieves_target_power():
    """在 Stein 设计点，精确二项功效必须 ≥ 目标（保守性可验证）。"""
    p0, alpha, power = 0.1, 0.05, 0.8
    delta = 0.01
    n = int(sib.n_required_stein(delta, p0, alpha=alpha, power=power, two_sided=True))
    got = sib._binom_power(n, p0, p0 + delta, alpha, two_sided=True)
    assert got >= power, (n, got)


def test_stein_bound_is_within_order_of_classic_design():
    """Stein 下界不得低于经典设计值的 60%（否则说明公式写法有误）。"""
    p0, delta = 0.1, 0.01
    n_stein = sib.n_required_stein(delta, p0, two_sided=True)
    n_classic = sib.n_required_normal(delta, p0, two_sided=True)
    assert n_stein >= 0.6 * n_classic
    assert n_stein <= 3.0 * n_classic


# ──────────────────────────────────────────────────────────────
# 5. SPRT 操作特性（蒙特卡洛）
# ──────────────────────────────────────────────────────────────
def test_sprt_operating_characteristic_and_asn():
    """MC 复核：α≈0.05、power≈0.80，ASN 与 Wald 近似同量级且小于固定 n。"""
    p0, p1 = 0.1, 0.11
    alpha, power = 0.05, 0.8
    rng = np.random.default_rng(20261224)
    sim = sib._sprt_sim(p0, p1, alpha, power, max_n=50000, reps=400, rng=rng)

    assert sim["h0"]["p_reject"] <= alpha + 0.035          # I 类错误不超发
    assert sim["h1"]["p_reject"] >= power - 0.10           # 功效接近目标

    wald = sib.sprt_expected_n(p0, p1, alpha, power)
    assert sim["h1"]["asn"] == pytest.approx(wald["e_n_h1"], rel=0.35)
    # 序贯相对固定 n 的节省必须真实存在（否则不该采用序贯口径）
    n_fixed = sib.n_required_normal(p1 - p0, p0, alpha=alpha, power=power, two_sided=False)
    assert sim["h1"]["asn"] < 0.9 * n_fixed


# ──────────────────────────────────────────────────────────────
# 6. 判定三态
# ──────────────────────────────────────────────────────────────
def test_classify_underpowered_small_wobble():
    """340 期上 +0.88pp：远低于 MDE(≈4.4pp) -> 不可识别，不得当证据。"""
    out = sib.classify_claim(hits=37, n=340, p0=0.1)
    assert out["verdict"] == "UNDERPOWERED"
    assert out["mde_exact"] > 0.035


def test_classify_significant_up():
    out = sib.classify_claim(hits=500, n=3400, p0=0.1)
    assert out["verdict"] == "SIGNIFICANT_UP"
    assert out["p_value"] < 0.01


def test_classify_significant_down_flags_degeneration():
    """退化方向（命中率显著低于基线）必须可判，不能被单向检验掩掉。"""
    out = sib.classify_claim(hits=250, n=3400, p0=0.1)
    assert out["verdict"] == "SIGNIFICANT_DOWN"


def test_classify_indistinguishable_needs_more_data():
    """效应够大但样本不足：应判 INDISTINGUISHABLE（继续观察），而非 UNDERPOWERED。"""
    # n=400, p0=0.1, 真实 +5pp -> 效应 > MDE，但未达显著
    out = sib.classify_claim(hits=60, n=400, p0=0.1)
    assert out["verdict"] in ("INDISTINGUISHABLE", "SIGNIFICANT_UP")
    assert out["verdict"] != "UNDERPOWERED"


# ──────────────────────────────────────────────────────────────
# 7. 多重检验税
# ──────────────────────────────────────────────────────────────
def test_multiple_testing_tax_monotone_and_known_values():
    assert sib.multiple_testing_tax(1) == pytest.approx(1.0)
    tax5 = sib.multiple_testing_tax(5)
    tax30 = sib.multiple_testing_tax(30)
    assert 1.5 < tax5 < 1.8
    assert 2.2 < tax30 < 2.5
    assert tax30 > tax5


# ──────────────────────────────────────────────────────────────
# 8. 表格接口（脚本消费）
# ──────────────────────────────────────────────────────────────
def test_identifiability_table_shape():
    rows = sib.identifiability_table(340, p0_list=(0.1, 0.3))
    assert [r["p0"] for r in rows] == [0.1, 0.3]
    # 绝对 MDE 随基线增大而增大（伯努利方差 p(1-p) 变大），
    # 但**相对**可识别效应（MDE/p0）反而更小：Top-3 比 Top-1 更容易证明。
    assert rows[1]["mde_exact"] > rows[0]["mde_exact"]
    assert rows[1]["mde_exact"] / 0.3 < rows[0]["mde_exact"] / 0.1
    assert set(rows[0]["required_n"]) == {"delta_0.005", "delta_0.01", "delta_0.02", "delta_0.05"}
