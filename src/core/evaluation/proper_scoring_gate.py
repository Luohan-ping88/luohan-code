"""恰当评分裁决门：用 log loss（NLL）取代恒等式命中率来裁决学习与策略晋升。

## 死循环的机制（实测，2026-12-20）

``top8_accuracy`` 的分母是「位置-期」，分子是「真值落在该位置的 8 个候选里」。
每位固定取 8 个**互不相同**的号码，于是无论选哪 8 个，覆盖率期望恒等于
``8/10 = 0.80`` —— 这是组合恒等式，不是模型能力。实测：归档 26 期均值 0.8138、
极差 0.7733–0.8533，而 30 期窗口下单点标准差约 3.27pp，全部落在噪声带内。
以它为目标做「策略/参数选择」，每轮「提升」都是噪声、下一轮必然回退，这就是
「训练→评估→晋升→回退」死循环的机制本身。

## 替代指标

对数损失（log loss / NLL）是**严格恰当评分规则**（strictly proper scoring rule）：
期望由「预测分布与真实分布的接近程度」唯一决定，均匀分布给出恒定基线
``ln10 = 2.302585``。定义配对差

    ΔNLL = NLL(模型分布, 真值) − NLL(均匀分布, 真值)

无信息时它围绕 0 对称波动，**不会**因为换一组 8 码就系统性变化；有信息时它系统性
为负，并随样本累积逐步显著。它既不能被排序噪声刷分，也不存在「恒等式天花板」。

## 裁决口径（单侧，H1: ΔNLL < 0）

* ``ACCEPT`` —— n ≥ min_samples 且 ΔNLL < 0 且 p ≤ alpha：模型分布**赢得了**影响力
  （允许采用该策略 / 放开排序 / 允许晋升训练产物）。
* ``HOLD`` —— 其余情况：没有可证实的优势 → 保留当前策略，不切换。
* ``INSUFFICIENT`` —— 样本不足：不裁决，调用方按 fail-open 处理。

纯函数、无 I/O、无全局状态：评估、门控、学习契约三处共用同一口径，避免各写一套。

## 术语：这里的残差不是「噪声」

数字型彩票开奖是确定性过程（摇奖机物理状态 / 算法种子），不存在「真实规律 + 随机
噪声」的生成模型。我们观测到的、无法解释的偏差来自**信息缺口**：微观初始条件不可
观测。因此 ``ΔNLL > 0`` 只说明「在现有信息集 F 下，模型分布不优于均匀」，而不是
「信号被噪声淹没」；对应的动作是**扩展 F**（设备/球组/时间戳/算法版本等机制级
信息），而不是降噪或再加训练轮次。
"""

from __future__ import annotations

import math

import numpy as np

N_DIGITS = 10
UNIFORM_NLL = math.log(float(N_DIGITS))
_EPS = 1e-12

DEFAULT_ALPHA = 0.05
DEFAULT_MIN_SAMPLES = 30


def prob_vector(raw) -> np.ndarray | None:
    """把任意序列归一化为合法 10 维概率分布；非法/空/非有限 → ``None``。"""
    try:
        p = np.asarray(raw, dtype=float).ravel()
    except (TypeError, ValueError):
        return None
    if p.size != N_DIGITS or not np.all(np.isfinite(p)):
        return None
    total = float(p.sum())
    if total <= 0:
        return None
    p = np.clip(p / total, 0.0, None)
    total = float(p.sum())
    if total <= 0:
        return None
    return p / total


def nll_of(raw_probs, outcome) -> float | None:
    """单样本 NLL；输入非法 → ``None``（调用方跳过，不补 0，避免污染均值）。"""
    p = prob_vector(raw_probs)
    if p is None:
        return None
    try:
        y = int(outcome)
    except (TypeError, ValueError):
        return None
    if not 0 <= y < N_DIGITS:
        return None
    return float(-math.log(max(float(p[y]), _EPS)))


def delta_nll(raw_probs, outcome) -> float | None:
    """单样本配对差 ``NLL(模型) − NLL(均匀)``；负值 = 优于「一律 10%」。"""
    nll = nll_of(raw_probs, outcome)
    if nll is None:
        return None
    return float(nll - UNIFORM_NLL)


def _one_sided_p(t_stat: float, df: int) -> float:
    """H1: 均值 < 0 的单侧 p 值；优先 scipy 的 t 分布，缺失退回正态近似。"""
    if not math.isfinite(t_stat):
        return 0.5
    if t_stat >= 0:
        return 0.5
    try:
        from scipy import stats  # type: ignore

        if df > 0:
            return float(stats.t.cdf(t_stat, df))
    except Exception:  # 边界统一捕获：scipy 缺失/异常 → 正态近似，不影响裁决方向
        pass
    return float(0.5 * math.erfc(-t_stat / math.sqrt(2.0)))


def summarize(
    n: int,
    delta_sum: float,
    delta_sq_sum: float,
    alpha: float = DEFAULT_ALPHA,
    min_samples: int = DEFAULT_MIN_SAMPLES,
) -> dict:
    """由「样本数 + ΔNLL 一阶/二阶和」生成裁决摘要（评估链用它，无需保存逐样本数组）。"""
    n = int(n or 0)
    if n <= 0:
        return {
            "verdict": "INSUFFICIENT",
            "n": 0,
            "delta_nll": None,
            "logloss": None,
            "se": None,
            "t": 0.0,
            "p_value": 1.0,
            "p_worse": 1.0,
            "alpha": float(alpha),
            "min_samples": int(min_samples),
        }
    mean = float(delta_sum) / n
    var = max(float(delta_sq_sum) / n - mean * mean, 0.0)
    if n > 1:
        var *= n / (n - 1.0)
    sd = math.sqrt(var)
    se = sd / math.sqrt(n) if n > 1 else float("inf")
    t_stat = mean / se if (se > 0 and math.isfinite(se)) else 0.0
    p_value = _one_sided_p(t_stat, n - 1)
    # 反向单侧：H1: ΔNLL > 0（显著劣于均匀）——「该退场/切走」的证据
    p_worse = _one_sided_p(-t_stat, n - 1)
    if n < int(min_samples):
        verdict = "INSUFFICIENT"
    elif mean < 0 and p_value <= float(alpha):
        verdict = "ACCEPT"
    else:
        verdict = "HOLD"
    return {
        "verdict": verdict,
        "n": n,
        "delta_nll": round(mean, 6),
        "logloss": round(UNIFORM_NLL + mean, 6),
        "se": None if not math.isfinite(se) else round(se, 6),
        "t": round(float(t_stat), 4),
        "p_value": round(float(p_value), 6),
        "p_worse": round(float(p_worse), 6),
        "alpha": float(alpha),
        "min_samples": int(min_samples),
    }


def decision_from_deltas(
    deltas,
    alpha: float = DEFAULT_ALPHA,
    min_samples: int = DEFAULT_MIN_SAMPLES,
) -> dict:
    """直接由逐样本 ΔNLL 序列裁决（门控/离线审计用）。"""
    if deltas is None:
        raw = []
    elif isinstance(deltas, np.ndarray):
        raw = deltas.ravel().tolist()
    else:
        raw = list(deltas)
    vals: list[float] = []
    for x in raw:
        if x is None:
            continue
        try:
            v = float(x)
        except (TypeError, ValueError):
            continue
        if math.isfinite(v):
            vals.append(v)
    return summarize(len(vals), float(np.sum(vals)) if vals else 0.0,
                     float(np.sum(np.square(vals))) if vals else 0.0,
                     alpha=alpha, min_samples=min_samples)


def verdict_of(overall: dict | None) -> str:
    """从评估 ``overall`` 中读出裁决（缺失 → ``INSUFFICIENT``）。"""
    if not isinstance(overall, dict):
        return "INSUFFICIENT"
    block = overall.get("proper_scoring") or {}
    return str(block.get("verdict") or "INSUFFICIENT").upper()


def improvement_of(overall: dict | None) -> float | None:
    """从评估 ``overall`` 中读出 ΔNLL（越小越好；缺失 → ``None``）。"""
    if not isinstance(overall, dict):
        return None
    block = overall.get("proper_scoring") or {}
    value = block.get("delta_nll")
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None
