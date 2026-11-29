"""耦合振子共识算子（闭环监督·执行行为机制升级）。

把六维监督 verdict 映射为相位，用各维 verdict 的**切换频率**估计固有频率 ω，
用 Kuramoto 平均场序参量 R/Ψ 度量「共识强度 / 集体方向」，输出分级执行建议。

设计纪律（与闭环监督子系统一致）：
  - 纯函数、确定性、离线：不读写文件、不调用模型、不触发训练；
  - **无信号不行动**：未达样本门槛时 gate 恒返回 baseline，禁伪造绿灯；
  - **fail-safe 单调**：gate 只能让阻断更严或等价，绝不能比 baseline 更松；
  - 验收口径只看持续值（R / 相位锁定）与切换频率（ω），不用命中率 / Brier / 名次；
  - i.i.d. 仅为工作假设，R 高不等于「有预测信号」，只表示六维判定一致。

物理映射：
  verdict  → 相位 θ：PASS=0，WARN=π/2，FAIL=π，UNKNOWN 不参与（非振子）。
  切换频率 → 固有频率 ω：某维 verdict 相邻周期变化占比；高 ω = 噪声振子，
              对共识的贡献按 (1-ω) 降权；低 ω 的稳定少数派保留否决权。
  Kuramoto → 序参量 R·e^(iΨ) = Σ w_i·e^(iθ_i) / Σ w_i。
              R∈[0,1]：R 高=相干（持续值）；Ψ：集体相位方向。
"""
from __future__ import annotations

import math
from typing import Any

VERDICT_PHASE: dict[str, float] = {
    "PASS": 0.0,
    "WARN": math.pi / 2,
    "FAIL": math.pi,
}

# 默认门槛（保守；无真实时间序列前不调松）
DEFAULT_MIN_HISTORY = 8          # 至少 8 个周期 verdict 历史才允许 gate 生效
DEFAULT_COHERENT_R = 0.75        # 相干阈值：R≥此值才判 coherent
DEFAULT_INCOHERENT_R = 0.40      # 失相干阈值：R<此值判 incoherent
DEFAULT_PHASE_TOL = math.pi / 3  # Ψ 接近 0/π 的容差（60°）
DEFAULT_K_COUPLING = 1.0         # 耦合强度（权重指数用，保留参数以便后续标定）


def verdict_to_phase(verdict: Any) -> float | None:
    """verdict → 相位角；UNKNOWN / 未知值返回 None（不参与振子集合）。"""
    if not isinstance(verdict, str):
        return None
    return VERDICT_PHASE.get(verdict.strip().upper())


def wrap_angle(angle: float) -> float:
    """把角度规范化到 [-π, π)。"""
    two_pi = 2.0 * math.pi
    a = (angle + math.pi) % two_pi - math.pi
    return a


def switch_frequencies(history: list[dict[str, str]]) -> dict[str, float]:
    """按 verdict 历史序列估计每维切换频率 ω∈[0,1]。

    history: 时间正序的 [ {dim: verdict, ...}, ... ]（每周期一个快照的六维 verdict）。
    ω = 相邻周期 verdict 发生变化次数 / 可比较的相邻对数。
    历史不足 2 个点或某维出现次数 <2 时该维 ω=0.0（无证据，按稳定处理但样本门槛会拦截）。
    """
    if not isinstance(history, list) or len(history) < 2:
        return {}
    dims: set[str] = set()
    for row in history:
        if isinstance(row, dict):
            dims.update(k for k, v in row.items() if verdict_to_phase(v) is not None)
    changes: dict[str, int] = {d: 0 for d in dims}
    compared: dict[str, int] = {d: 0 for d in dims}
    for prev, cur in zip(history, history[1:]):
        if not isinstance(prev, dict) or not isinstance(cur, dict):
            continue
        for d in dims:
            pv, cv = prev.get(d), cur.get(d)
            if verdict_to_phase(pv) is None or verdict_to_phase(cv) is None:
                continue
            compared[d] += 1
            if str(pv).strip().upper() != str(cv).strip().upper():
                changes[d] += 1
    return {d: (changes[d] / compared[d] if compared[d] else 0.0) for d in dims}


def order_parameter(
    phases: dict[str, float],
    omega: dict[str, float] | None = None,
    k_coupling: float = DEFAULT_K_COUPLING,
) -> tuple[float, float]:
    """Kuramoto 平均场序参量：返回 (R, Ψ)。

    权重 w_i = (1 - ω_i) ** k_coupling（ω 越高越不可信，贡献越低；下限 0.05 防全灭）。
    无 ω 证据时等权。R=|Σw·e^(iθ)|/Σw，Ψ=arg(Σw·e^(iθ))。
    """
    if not phases:
        return 0.0, 0.0
    omega = omega or {}
    re = im = wsum = 0.0
    for dim, theta in phases.items():
        w = 1.0 - max(0.0, min(1.0, float(omega.get(dim, 0.0))))
        w = max(0.05, w) ** max(0.0, float(k_coupling))
        re += w * math.cos(theta)
        im += w * math.sin(theta)
        wsum += w
    if wsum <= 0:
        return 0.0, 0.0
    return math.hypot(re, im) / wsum, math.atan2(im, re)


def phase_locked_dims(
    phases: dict[str, float], psi: float, tol: float = DEFAULT_PHASE_TOL
) -> list[str]:
    """返回与集体相位 Ψ 的角距 ≤ tol 的维度（锁定振子）。"""
    return sorted(d for d, th in phases.items() if abs(wrap_angle(th - psi)) <= tol)


def drift_dims(
    phases: dict[str, float], psi: float, tol: float = DEFAULT_PHASE_TOL
) -> list[str]:
    """返回未锁定的维度（漂移振子）。"""
    locked = set(phase_locked_dims(phases, psi, tol))
    return sorted(d for d in phases if d not in locked)


def classify(
    r: float,
    psi: float,
    n_active: int,
    n_history: int,
    *,
    min_history: int = DEFAULT_MIN_HISTORY,
    coherent_r: float = DEFAULT_COHERENT_R,
    incoherent_r: float = DEFAULT_INCOHERENT_R,
    phase_tol: float = DEFAULT_PHASE_TOL,
) -> str:
    """把 (R, Ψ) 判为四态之一。

    insufficient : 样本不足/参与维不足 → gate 不介入（无信号不行动）。
    coherent_fail: R 高且 Ψ 贴近 π → 相干故障（集体否决）。
    coherent_ok  : R 高且 Ψ 贴近 0 → 相健康（数据确认可放行只读诊断）。
    incoherent   : R 低 → 失相干（歧义，只观察）。
    partial      : 其余中间态 → gate 不介入。
    """
    if n_history < int(min_history) or n_active < 2:
        return "insufficient"
    if r >= coherent_r:
        if abs(wrap_angle(psi - math.pi)) <= phase_tol:
            return "coherent_fail"
        if abs(wrap_angle(psi)) <= phase_tol:
            return "coherent_ok"
        return "partial"
    if r < incoherent_r:
        return "incoherent"
    return "partial"


def consensus_state(
    verdicts: dict[str, Any],
    history: list[dict[str, str]] | None = None,
    *,
    min_history: int = DEFAULT_MIN_HISTORY,
    coherent_r: float = DEFAULT_COHERENT_R,
    incoherent_r: float = DEFAULT_INCOHERENT_R,
    k_coupling: float = DEFAULT_K_COUPLING,
) -> dict[str, Any]:
    """从当前六维 verdict + 历史序列计算完整共识态（纯数据，可 JSON 序列化）。"""
    hist = history if isinstance(history, list) else []
    phases = {d: ph for d, v in (verdicts or {}).items()
              if (ph := verdict_to_phase(v)) is not None}
    omega = switch_frequencies(hist)
    r, psi = order_parameter(phases, omega, k_coupling)
    locked = phase_locked_dims(phases, psi)
    state = classify(
        r, psi, len(phases), len(hist),
        min_history=min_history, coherent_r=coherent_r, incoherent_r=incoherent_r,
    )
    return {
        "schema": "pl5.phase_coupling/1.0",
        "r": round(r, 6),
        "psi_rad": round(psi, 6),
        "psi_deg": round(math.degrees(psi), 2),
        "state": state,
        "n_active": len(phases),
        "n_history": len(hist),
        "phases_deg": {d: round(math.degrees(t), 1) for d, t in sorted(phases.items())},
        "omega": {d: round(omega.get(d, 0.0), 6) for d in sorted(phases)},
        "locked_dims": locked,
        "drift_dims": drift_dims(phases, psi),
        "note": "i.i.d. 仅为工作假设；R 高仅表示六维判定相干，不含预测信号含义。",
    }


def gate_decision(decision: dict[str, Any], consensus: dict[str, Any]) -> dict[str, Any]:
    """把共识态施加到仲裁决策上：只更严或等价，绝不更松。返回新 dict（不改入参）。

    - insufficient / partial → 原样返回（附 gate 字段说明未介入）。
    - coherent_fail → 强制 blocked，would_execute/will_execute 均 False（全链否决）。
    - incoherent → execute 降级为 observe（歧义不自动执行）；其余态不变。
    - coherent_ok → 不额外放宽（数据确认，但放行仍由原仲裁的只读豁免决定）。
    """
    out = dict(decision)
    state = str(consensus.get("state", "insufficient"))
    out["phase_gate"] = {"state": state, "r": consensus.get("r"), "psi_deg": consensus.get("psi_deg")}
    if state == "coherent_fail":
        out["decision"] = "blocked"
        out["would_execute"] = False
        out["will_execute"] = False
        out["phase_gate"]["effect"] = "coherent_fail→block_all"
        return out
    if state == "incoherent":
        if out.get("decision") == "execute":
            out["decision"] = "observe"
            out["would_execute"] = False
            out["will_execute"] = False
            out["phase_gate"]["effect"] = "incoherent→execute_downgraded_to_observe"
            return out
    out["phase_gate"]["effect"] = "no_change"
    return out


def self_control() -> dict[str, Any]:
    """内置阳性/阴性对照（合成数据，仅证明算子有牙齿，不宣称实盘有效）。"""
    ok = ["PASS"] * 10
    fail = ["FAIL"] * 10
    flip = ["PASS", "FAIL"] * 5
    dims = ["training_runtime", "logic_strategy", "learning_feedback",
            "function_application", "hyperparameter_activation", "closed_loop"]

    def seq(values: list[str]) -> list[dict[str, str]]:
        return [{d: values[i % len(values)] for d in dims} for i in range(len(values))]

    c_ok = consensus_state({d: "PASS" for d in dims}, seq(ok))
    c_fail = consensus_state({d: "FAIL" for d in dims}, seq(fail))
    c_flip = consensus_state({d: flip[i % len(flip)] for i, d in enumerate(dims)}, seq(flip))
    c_short = consensus_state({d: "FAIL" for d in dims}, seq(fail)[:2])
    base = {"decision": "execute", "would_execute": True, "will_execute": True}
    g_fail = gate_decision(base, c_fail)
    g_short = gate_decision(base, c_short)
    return {
        "coherent_ok": {"state": c_ok["state"], "r": c_ok["r"], "psi_deg": c_ok["psi_deg"]},
        "coherent_fail": {"state": c_fail["state"], "r": c_fail["r"], "psi_deg": c_fail["psi_deg"]},
        "high_switch": {"state": c_flip["state"], "omega_mean": round(
            sum(c_flip["omega"].values()) / max(1, len(c_flip["omega"])), 3)},
        "insufficient": {"state": c_short["state"]},
        "gate_coherent_fail_blocks": g_fail["decision"] == "blocked" and not g_fail["will_execute"],
        "gate_insufficient_no_change": g_short["decision"] == "execute" and g_short["will_execute"],
    }
