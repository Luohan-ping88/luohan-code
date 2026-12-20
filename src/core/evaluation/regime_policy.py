"""拟合/切换政策：什么时候允许模型"拟合"结构，什么时候必须退场或换策略。

## 先纠正一个术语：开奖里没有"噪声"

数字型彩票的开奖是一个**确定性的物理/算法过程**：每期结果由当时的摇奖机状态、
球组、气流或算法种子唯一确定，不存在"真实规律 + 随机噪声"这种生成模型。
我们观测到的、无法解释的波动，来源是**信息缺口**（微观初始条件不可观测），
不是系统内部的随机成分。因此：

* 不能说"信号被噪声淹没了" —— 只能说"在现有信息集 F 下，P(y|F) 与 P(y) 不可区分"；
* 因此改进方向不是"降噪"（平滑、正则、更多训练轮次），而是**扩展 F**：
  摇奖设备/球组编号、开奖时间戳、销售截止数据、算法版本等机制级信息；
* 一旦机制级信息可得，"拟合"才第一次有了对象；在此之前，统计拟合是在对空集拟合。

本模块的 ``evidence_class`` 就是为这条区分保留的：``statistical``（历史衍生特征）
与 ``mechanism``（机制可观测信息）。两者共用同一裁决口径，但 HOLD 的含义不同：
前者意味着"该换信息源"，后者意味着"继续积累"。

## 为什么需要一套显式政策

排列五这类数字型开奖**并非每期都无结构**：局部窗口里可能出现真实的频率偏移、
短程近因、条件依赖（例如某位在一段时间内显著偏热）。问题不在于"能不能拟合"，
而在于**拟合的代价与证据强度必须挂钩**，且必须定义"什么时候停止拟合"，
否则就会退化成上一轮修掉的死循环：用噪声拟合 → 下期失效 → 再拟合。

本模块把这件事收敛成四个状态，全部由**恰当评分（ΔNLL vs 均匀）**与显著性驱动：

* ``COLLECT`` —— 证据不足（n < min_samples）：不拟合、不切换，只累积。
* ``FIT``     —— 证据支持"现在有可拟合结构"：允许模型排序影响输出、
                 允许增量训练与按证据加权的 λ（λ_fit 越大，越相信模型）。
* ``HOLD``    —— 处于"灰带"（改进不显著、但也没有显著变差）：**保持现状**，
                 既不加码也不切换；这是防止在噪声上抖动的核心状态。
* ``SHED``    —— 当前拟合已失效（显著劣于均匀，或连续多轮 ΔNLL ≥ 0）：
                 立即收回影响力（输出退回确定性轮转/均匀），并允许换策略。

进入用严阈值（p ≤ 0.01 且 ΔNLL ≤ -0.01），退出用宽阈值（p_worse ≤ 0.05 或连续
``exit_cycles`` 轮 ΔNLL ≥ 0）—— 这是**滞回（hysteresis）**：宁可晚一点相信，
也不要一有噪声就反复开关。

## 切换（换策略/换模型）的规则

* ``FIT``：挑战者必须 **ACCEPT** 且 ΔNLL 比在任者再低 ``switch_margin``（默认
  0.005 nats/样本），否则留在任者（无显著优势不换）。
* ``SHED``：在任者已失效 → 换到"未失效且比在任者更好"的候选；若没有候选更好，
  则不换策略，由输出门控（``no_signal_gate``）退回轮转。
* ``HOLD`` / ``COLLECT``：不换。

纯函数：状态与连续计数由调用方传入/保存，便于回放与审计。
"""

from __future__ import annotations

from typing import Any

DEFAULT_POLICY: dict[str, Any] = {
    "min_samples": 300,       # 位置-期样本下限（约 60 期）
    "entry_delta": -0.010,    # 进入 FIT 的最小改进（nats/样本，负值=优于均匀）
    "entry_p": 0.01,          # 进入 FIT 的单侧显著性（比退出更严）
    "exit_worse_p": 0.05,     # 显著劣于均匀 → 立即 SHED
    "exit_delta": 0.0,        # ΔNLL ≥ 该值视为"无改进"
    "exit_cycles": 2,         # 连续多少轮无改进 → SHED
    "switch_margin": 0.005,   # 切换所需的最小额外改进（nats/样本）
    "lambda_scale": 0.05,     # λ_fit = clip(-ΔNLL / lambda_scale, 0, 1)
    "lambda_floor": 0.10,     # FIT 时 λ_fit 下限（保证真的有影响力）
}

FIT, HOLD, SHED, COLLECT = "FIT", "HOLD", "SHED", "COLLECT"
ACCEPT = "ACCEPT"  # 与 proper_scoring_gate 的裁决字符串一致


def _num(value, default=None):
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out


def decide(
    evidence: dict | None,
    prev_state: str = COLLECT,
    prev_streak: int = 0,
    policy: dict | None = None,
    evidence_class: str = "statistical",
) -> dict:
    """由恰当评分证据裁决拟合状态；返回新状态、λ_fit、原因与触发器明细。

    ``evidence`` 约定字段（缺失即视为无证据）：
      - ``delta_nll``：配对 ΔNLL（负=优于均匀）
      - ``p_value``：单侧 H1(ΔNLL<0) 的 p
      - ``p_worse``：单侧 H1(ΔNLL>0) 的 p
      - ``n``：位置-期样本数
      - ``structural_break``：可选，结构性断点标志（断点后必须重新积累证据）
    ``evidence_class``：``statistical``（历史衍生特征）/ ``mechanism``（机制可观测
    信息，如设备、球组、算法版本）。阈值不分叉（机制级证据目前没有真实样本可
    标定，禁止先验放宽），但 HOLD 的诊断含义不同：统计类意味着"该换信息源"。
    """
    cfg = {**DEFAULT_POLICY, **(policy or {})}
    ev = evidence if isinstance(evidence, dict) else {}
    cls = "mechanism" if str(evidence_class).lower() == "mechanism" else "statistical"
    n = int(_num(ev.get("n"), 0) or 0)
    delta = _num(ev.get("delta_nll"))
    p_better = _num(ev.get("p_value"), 1.0)
    p_worse = _num(ev.get("p_worse"), 1.0)

    triggers = {
        "enough_samples": n >= int(cfg["min_samples"]),
        "improved": delta is not None and delta <= float(cfg["entry_delta"]),
        "significant": p_better <= float(cfg["entry_p"]),
        "decayed": delta is not None and delta >= float(cfg["exit_delta"]),
        "worse_significant": p_worse <= float(cfg["exit_worse_p"]),
        "structural_break": bool(ev.get("structural_break", False)),
    }

    if not triggers["enough_samples"]:
        return {
            "state": COLLECT,
            "lambda_fit": 0.0,
            "reason": f"证据不足(n={n}<{int(cfg['min_samples'])})，只累积不裁决",
            "evidence_class": cls,
            "streak_no_gain": 0,
            "triggers": triggers,
        }

    # 断点：结构变了，旧拟合作废，强制回到累积态（重新证明自己）
    if triggers["structural_break"]:
        return {
            "state": COLLECT,
            "lambda_fit": 0.0,
            "reason": "结构性断点：旧拟合作废，重新积累证据",
            "evidence_class": cls,
            "streak_no_gain": 0,
            "triggers": triggers,
        }

    streak = int(prev_streak or 0)
    streak = streak + 1 if triggers["decayed"] else 0

    # 退出优先：显著变差 → 立即 SHED（不等连续计数）
    if triggers["worse_significant"] and delta is not None and delta > 0:
        return {
            "state": SHED,
            "lambda_fit": 0.0,
            "reason": f"显著劣于均匀(ΔNLL={delta:+.4f}, p_worse={p_worse:.4f})，收回影响力",
            "evidence_class": cls,
            "streak_no_gain": streak,
            "triggers": triggers,
        }
    if streak >= int(cfg["exit_cycles"]) and prev_state == FIT:
        return {
            "state": SHED,
            "lambda_fit": 0.0,
            "reason": f"连续 {streak} 轮无改进(ΔNLL≥0)，视为拟合到期",
            "evidence_class": cls,
            "streak_no_gain": streak,
            "triggers": triggers,
        }

    # 进入：改进 + 显著，两者都要
    if triggers["improved"] and triggers["significant"]:
        lam = min(1.0, max(float(cfg["lambda_floor"]), -float(delta) / float(cfg["lambda_scale"])))
        return {
            "state": FIT,
            "lambda_fit": round(lam, 4),
            "reason": f"证据支持拟合(ΔNLL={delta:+.4f}, p={p_better:.4f})",
            "evidence_class": cls,
            "streak_no_gain": 0,
            "triggers": triggers,
        }

    hint = (
        "现有信息集未检出条件依赖：继续加训练轮次不会产生信息，应扩展信息源"
        if cls == "statistical"
        else "机制级证据尚未达显著，继续积累"
    )
    return {
        "state": HOLD,
        "lambda_fit": 0.0,
        "reason": (
            f"灰带：ΔNLL={delta:+.4f}，p_better={p_better:.3f}（进入需 ≤{cfg['entry_delta']} "
            f"且 p≤{cfg['entry_p']}）→ 保持现状；{hint}"
        ),
        "evidence_class": cls,
        "streak_no_gain": streak,
        "triggers": triggers,
    }


def _delta_of(overall: dict | None):
    block = (overall or {}).get("proper_scoring") or {}
    return _num(block.get("delta_nll"))


def _verdict_of(overall: dict | None) -> str:
    block = (overall or {}).get("proper_scoring") or {}
    return str(block.get("verdict") or "INSUFFICIENT").upper()


def switch_target(
    overalls: dict[str, dict],
    incumbent: str,
    regime: str,
    policy: dict | None = None,
) -> dict:
    """判断是否换策略/换模型；返回 {switch, target, reason, margin}。

    ``overalls``：策略名 → 评估结果里的 ``overall``（含 proper_scoring）。
    只有满足「证据状态 + 边际优势」才切换；否则明确返回不换（HOLD 也是一种结论）。
    """
    cfg = {**DEFAULT_POLICY, **(policy or {})}
    margin = float(cfg["switch_margin"])
    inc_delta = _delta_of(overalls.get(incumbent))

    if regime == COLLECT:
        return {
            "switch": False,
            "target": None,
            "reason": f"状态 {regime}：证据不足，保持 {incumbent}",
            "incumbent_delta": inc_delta,
            "margin": margin,
        }

    # FIT/HOLD：挑战者必须自己过 ACCEPT（严证据）；SHED：未失效的候选即可接手
    allowed = {ACCEPT, HOLD} if regime == SHED else {ACCEPT}
    candidates = []
    for name, overall in overalls.items():
        if name == incumbent or not isinstance(overall, dict):
            continue
        if _verdict_of(overall) not in allowed:
            continue
        d = _delta_of(overall)
        if d is None:
            continue
        if inc_delta is None or d <= inc_delta - margin:
            candidates.append((d, name))
    if not candidates:
        return {
            "switch": False,
            "target": None,
            "reason": (
                f"状态 {regime}：无候选比 {incumbent} 好出 {margin} nats/样本"
                f"（在任 ΔNLL={inc_delta}）"
            ),
            "incumbent_delta": inc_delta,
            "margin": margin,
        }
    candidates.sort()
    best_delta, best_name = candidates[0]
    return {
        "switch": True,
        "target": best_name,
        "reason": (
            f"状态 {regime}：{best_name} ΔNLL={best_delta:+.4f} 优于 "
            f"{incumbent} ΔNLL={inc_delta:+.4f}，超出边际 {margin}"
        ),
        "incumbent_delta": inc_delta,
        "target_delta": best_delta,
        "margin": margin,
    }


__all__ = [
    "DEFAULT_POLICY",
    "FIT",
    "HOLD",
    "SHED",
    "COLLECT",
    "ACCEPT",
    "decide",
    "switch_target",
]
