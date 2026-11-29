"""回归锁：智能自学习「数据模式」检测器的零假设基准不得退化（2026-10-06）。

背景
----
客户质疑：「数据变化的模式和形态特征这类比较简单的总应该多多少少学到一点点」。
零假设验伪实测（scripts/verify_selflearn_pattern_null.py，纯均匀随机数字喂真实生产函数）：

  A. changepoint_ledger._post_verify 的 continue 判据
     旧阈值 0.12（拍脑袋）→ 纯随机下 continue 率 **34.83%**
     新阈值 0.20（零分布 P95）→ 纯随机下 continue 率 **1.23%**

  B. local_state_kinetics 的延续条件
     名义 25.00%（=1-continuation_pct），纯随机实测 **47.37%**（离散并列膨胀）

本锁固定这两条，防止日后有人把阈值调回去、或把噪声当「学到的模式」。

设计纪律（结构性，不硬编码期望清单）：
  - 期望值由**零假设实测**推导，不是抄当前值；
  - test_has_teeth 反证：若把阈值退回旧值，锁必须失败 ⇒ 证明锁非空转。
"""

from __future__ import annotations

import collections
import random

import numpy as np
import pytest

from src.core.analysis import changepoint_ledger as cpl
from src.core.analysis import local_state_kinetics as lsk

POST_K = cpl._POST_VERIFY_K
OLD_CONTINUE_THRESHOLD = 0.12  # 被本锁淘汰的旧值（仅供 teeth 反证使用）


def _null_continue_rate(threshold: float, trials: int = 700, seed: int = 20261006) -> float:
    """在纯均匀随机数字上实测 _post_verify 的 continue 率。

    完整复现生产流程：窗口内挑「超频数字」→ 关闭后 K 期回测 → 判 verdict。
    """
    rng = np.random.default_rng(seed)
    n = 1200
    win = 20
    verdicts = collections.Counter()

    orig = cpl._CONTINUE_THRESHOLD
    cpl._CONTINUE_THRESHOLD = threshold
    try:
        for _ in range(trials):
            col = rng.integers(0, 10, size=n).tolist()
            close_idx = int(rng.integers(win, n - POST_K - 1))
            cnt = collections.Counter(col[close_idx - win: close_idx])
            over = sorted(d for d, c in cnt.items() if c / win > 0.10)
            if not over:
                continue
            res = cpl._post_verify(
                {"position": "wan", "over_digits": over, "close_index": close_idx},
                list(range(n)),
                {"wan": col},
            )
            verdicts[res.get("verdict", "?")] += 1
    finally:
        cpl._CONTINUE_THRESHOLD = orig

    tot = sum(verdicts.values())
    if tot == 0:
        pytest.skip("零假设抽样未产生任何有效事件")
    return verdicts.get("continue", 0) / tot


# ── 锁 1：continue 阈值必须对齐零分布 P95 ──────────────────────────────────────
def test_continue_threshold_at_or_above_null_p95():
    """continue 阈值不得低于冻结的零分布 P95。"""
    assert cpl._CONTINUE_THRESHOLD >= cpl._NULL_P95_OVER_FREQ, (
        f"continue 阈值 {cpl._CONTINUE_THRESHOLD} 低于零分布 P95 "
        f"{cpl._NULL_P95_OVER_FREQ}：将重新引入 ~35% 的纯噪声误报"
    )


def test_null_continue_rate_is_low():
    """【核心】纯随机下 continue 率必须 < 5%（旧阈值下为 ~35%）。"""
    rate = _null_continue_rate(cpl._CONTINUE_THRESHOLD)
    assert rate < 0.05, (
        f"纯随机下 continue 率 {rate:.2%} 过高 —— 判据正在把抽样噪声记为「疑似真结构」"
    )


def test_has_teeth():
    """反证：旧阈值 0.12 下 continue 率必须显著更高，否则上一条是空转的。"""
    old_rate = _null_continue_rate(OLD_CONTINUE_THRESHOLD)
    new_rate = _null_continue_rate(cpl._CONTINUE_THRESHOLD)
    assert old_rate > 0.20, (
        f"旧阈值 0.12 实测 continue 率仅 {old_rate:.2%}（预期 ~35%）"
        "—— 蒙特卡洛构造可能有问题，上一条锁可能空转"
    )
    assert old_rate > new_rate + 0.10, (
        f"新旧阈值误报率差异过小（{old_rate:.2%} vs {new_rate:.2%}）⇒ 阈值修正可能无效"
    )


def test_post_verify_reports_null_baseline():
    """每条 verdict 必须自带零假设基准，使下游无法自欺。"""
    rng = np.random.default_rng(7)
    n = 600
    col = rng.integers(0, 10, size=n).tolist()
    res = cpl._post_verify(
        {"position": "wan", "over_digits": [3], "close_index": 100},
        list(range(n)),
        {"wan": col},
    )
    assert res.get("verdict") in {"continue", "revert", "neutral", "pending"}
    nb = res.get("null_baseline")
    assert isinstance(nb, dict), "post_verify 未返回 null_baseline 自证字段"
    assert nb.get("uniform_expect") == cpl._UNITY
    assert nb.get("p95_over_freq") == cpl._NULL_P95_OVER_FREQ


# ── 锁 2：LSK 延续条件必须暴露零假设基准 ───────────────────────────────────────
def test_lsk_null_rate_is_recorded_and_above_nominal():
    """零假设满足率必须被记录，且确实高于名义值（否则说明是名义值而非实测值）。"""
    nominal = 1.0 - lsk.DEFAULT_CFG["continuation_pct"]
    assert lsk.NULL_CONTINUATION_SATISFIED_RATE > nominal + 0.10, (
        f"零假设满足率 {lsk.NULL_CONTINUATION_SATISFIED_RATE:.4f} 未显著高于名义值 "
        f"{nominal:.4f} —— 可能填的是名义值而非实测值"
    )


def test_lsk_continuation_exposes_null_baseline():
    """延续条件读数必须附带零假设基准，且带防误读 note。"""
    rng = np.random.default_rng(11)
    n = 800
    b = rng.integers(0, 2, size=n).astype(float)
    cur_state = int(b[-1])
    run = 1
    for i in range(n - 2, -1, -1):
        if int(b[i]) == cur_state:
            run += 1
        else:
            break
    cfg = dict(lsk.DEFAULT_CFG)
    res = lsk.evaluate_signature(b, cur_state, run, int(min(cfg["min_run_options"])), cfg)
    cont = res.get("continuation") or {}
    if cont.get("satisfied") is None:
        pytest.skip("类比样本不足，本次未判定（不影响基准字段存在性）")
    assert cont.get("null_satisfied_rate") == lsk.NULL_CONTINUATION_SATISFIED_RATE
    note = cont.get("note") or ""
    assert "纯随机" in note and "学到模式" in note, (
        f"防误读 note 缺失或被改写: {note!r}"
    )
    # note 内的「名义」百分比必须是满足率(1-p)而非分位 p —— 曾写反成 75%
    nominal_txt = "%.1f%%" % ((1.0 - float(lsk.DEFAULT_CFG["continuation_pct"])) * 100)
    assert nominal_txt in note, (
        f"note 中名义满足率应为 {nominal_txt}（=1-continuation_pct），实际: {note!r}"
    )


# ── 锁 3：观察族硬隔离契约不变（学到的东西一律不进生产）────────────────────────
def test_observation_categories_still_isolated():
    """观察类仍须被硬隔离，不得混入 suggestion 通道。

    这是「自学习不直接改预测」的安全边界；若被打通，未经零假设校准的
    描述性读数会直接污染 Top-8。
    """
    from src.core.self_learning import OBSERVATION_CATEGORIES

    assert len(OBSERVATION_CATEGORIES) >= 7, (
        f"观察类数量 {len(OBSERVATION_CATEGORIES)} 异常减少，隔离契约可能已变更"
    )
    for c in ("changepoint_insight", "polarization_state", "local_state_kinetics"):
        assert c in OBSERVATION_CATEGORIES, f"{c} 从观察类真源中消失，隔离契约变更需复核"


def test_null_sampler_is_reproducible():
    """零假设抽样器必须可复现（同 seed 同结果），否则锁本身不可信。"""
    a = _null_continue_rate(cpl._CONTINUE_THRESHOLD, trials=200, seed=4242)
    b = _null_continue_rate(cpl._CONTINUE_THRESHOLD, trials=200, seed=4242)
    assert a == b, "零假设抽样器不可复现 ⇒ 本文件的误报率断言不可信"
    random.seed(0)
