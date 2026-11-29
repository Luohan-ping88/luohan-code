#!/usr/bin/env python3
"""信息哨兵（只读）：每期用序贯检验盯着「模型输出里到底有没有可检出的信息」。

为什么需要它
------------
`prediction_quality_audit.py` 是**事后复盘**；本脚本是**在线侦测**：
每期把新到的 `p_actual`（实际开奖号码在融合分布中的概率）喂进 SPRT，
一旦累积对数似然比触上界，立刻退出码 2 —— 上层（自动化/主链尾部）据此告警。

与固定样本检验的区别
--------------------
固定样本 t 检验必须先定样本量，样本不足只能报「不可判」。
SPRT 累积证据，**两个方向都能判**：
  · 触下界 ⇒ `NO_INFORMATION`（证据支持"没有可检出信息"）
  · 触上界 ⇒ `INFORMATION_DETECTED`（发现可检出信息，值得深查）

⚠️ 前提：期级观测近似独立同分布、σ 稳定。若 σ 漂移（数据源/规则变更），
   须分段重算，**不可跨段累加 LLR**。本脚本会检测 σ 漂移并在输出中标注。

用法
----
    venv\\Scripts\\python.exe scripts/information_sentinel.py
    ... --h1 0.105 0.110          # 自定义「有意义的信息量」档位
    ... --archive <path>          # 测试用：指向替身归档
    ... --quiet

退出码：0 = 无信号（NO_INFORMATION / KEEP_OBSERVING 均算无信号）
        2 = 发现可检出信息（**预注册主臂**触上界）→ 应告警
        3 = 数据不足（<10 期）或无法解析

⛔ 判定族纪律（2026-10-29 标定后改版，O-116）
--------------------------------------------
旧实现：`alert = 任一 H1 臂 ∪ 任一位置臂 触上界`（共 3+5=8 重同时判决）。
用 `scripts/_validate_sentinel_oc.py` 做 Monte Carlo 标定（γ-power-tilt 注入、
真值已知的合成数据、复用本文件全路径）实测其工作特性：

    n=64  → H0 告警率 0.213    n=128 → 0.270    n=256 → 0.312
    标称 α = 0.05，实测是它的 4 倍以上，且**随样本量上升**（违反序贯检验的
    不动点分布：合法 SPRT 的 α 应被 A 界锁死、与 n 无关）。

机理（解析可复核）：LLR 单步满足 2|E[step]|/Var[step] ≡ 1（与 μ1、σ 无关），
故 BM 极限下单臂穿越上界概率 = e^{−A} = α/(1−β) = 0.0625（**不是 0.05**）；
8 重并集 ⇒ 1−(1−0.0625)^8 = **0.4033**，实测随 n 单调趋近该值，完全吻合。

修法：**预注册单一主臂**（最低 H1=0.105，即"最小值得检出效应"），
其余 2 个 H1 臂与 5 个位置臂降级为**探索性次级**，只留痕、不消耗 α 预算、
不触发退出码 2。三设计的实测对比（300 次/格点）：

    设计                        α实测(64/128)  MDE80  δ=0.0025功效
    A 8重并集 α=0.05            0.213 / 0.270  0.005   0.673
    B Bonferroni-8 α=0.00625    0.017 / 0.033  0.005   0.317
    C 预注册主臂 α=0.05  ←采用   0.050 / 0.040  0.005   0.480

    三者 **MDE80 完全相同** ⇒ 修 α 的灵敏度代价为零；C 在拿到标称 α 的同时
    中间区功效显著优于 B。**按测量选设计，不按论证选设计。**

⛔ 本哨兵是「i.i.d. 前提守护监控」，不是增益检验：MDE80 只用于声明
   "能检出多大的前提漂移"，**禁止**读成"攒样本就能发现增益"。锁住 = 正确稳态。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prediction_quality_audit as PQ  # 同目录只读工具，复用其度量实现

ROOT = PQ.ROOT
DEFAULT_OUT = os.path.join(ROOT, "logs", "information_sentinel.json")
HISTORY_PATH = os.path.join(ROOT, "logs", "information_sentinel_history.jsonl")
SIGMA_DRIFT_RATIO = 1.5          # 首末各 1/3 段 σ 比值超过该阈值 ⇒ 标注漂移风险
MIN_PERIODS = 10

# 预注册主臂：H1 档位中**最小**的那个 = 最小值得检出的效应量（+5% 提升）。
# 退出码 2 只由它触发；其余臂与位置臂为探索性次级（见模块 docstring O-116）。
# ⛔ 唯一真源在 prediction_quality_audit.PRIMARY_ARM_INDEX —— 此处只做别名的原因见 O-123：
#   审计侧曾硬编码 [1]=0.110 而哨兵侧用 [0]=0.105，同一指标报出 −38.296 与 −8.332 两个数。
# ⛔ 改动此索引 = 改判定口径，须重跑 scripts/_validate_sentinel_oc.py 复核 α 与 MDE80。
PRIMARY_ARM_INDEX = PQ.PRIMARY_ARM_INDEX

# 位置臂用的**次级**档位（O-116：留痕不告警，不占 α 预算）。
# ⛔ 必须与 PRIMARY_ARM_INDEX 不同 —— 两者相同即等于把 5 个位置臂并入主臂 α。
EXPLORATORY_POS_ARM_INDEX = 1


def build_series(archive):
    """返回 (periods, 每期 p_actual 均值, 每位置序列 dict)。"""
    samples = PQ.build_samples(archive)
    rows = [s for s in samples if s["fused_probs"]]
    if not rows:
        return [], np.array([]), {}
    pos_cases = []
    for s in rows:
        p = PQ._norm(s["fused_probs"])
        pos_cases.append((s["period"], s["position"], float(p[s["actual"]])))
    periods = sorted({c[0] for c in pos_cases})
    xs = np.array([np.mean([c[2] for c in pos_cases if c[0] == k]) for k in periods])
    per_pos = {}
    for pos in PQ.POSITIONS:
        per_pos[pos] = np.array(
            [np.mean([c[2] for c in pos_cases if c[0] == k and c[1] == pos]) for k in periods]
        )
    return periods, xs, per_pos


def sigma_drift_flag(xs):
    """把序列切三段比较 σ，判断「跨段累加 LLR」是否可靠。"""
    n = xs.size
    if n < 12:
        return False, None
    k = n // 3
    s1 = float(np.std(xs[:k], ddof=1))
    s3 = float(np.std(xs[-k:], ddof=1))
    if s1 <= 0:
        return False, None
    ratio = s3 / s1
    return (ratio > SIGMA_DRIFT_RATIO or ratio < 1 / SIGMA_DRIFT_RATIO), ratio


def main(argv=None):
    ap = argparse.ArgumentParser(description="PL5 信息哨兵（只读，序贯检验）")
    ap.add_argument("--archive", default=PQ.ARCHIVE_PATH)
    ap.add_argument("--h1", nargs="+", type=float, default=None,
                    help="备择假设档位（p_actual 目标值），默认取度量脚本的 3 档")
    ap.add_argument("--json-out", default=DEFAULT_OUT)
    ap.add_argument("--no-history", action="store_true", help="不追加历史轨迹（诊断用）")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    try:
        archive = PQ.load_archive(args.archive)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[SENTINEL] 归档不可读: {exc}", file=sys.stderr)
        return 3

    periods, xs, per_pos = build_series(archive)
    if xs.size < MIN_PERIODS:
        print(f"[SENTINEL] 数据不足（{xs.size} 期 < {MIN_PERIODS}）", file=sys.stderr)
        return 3

    h1_grid = tuple(args.h1) if args.h1 else PQ.SPRT_H1_GRID
    sigma = float(xs.std(ddof=1))
    if sigma <= 0:
        print("[SENTINEL] σ=0，序列退化", file=sys.stderr)
        return 3

    A = math.log((1 - PQ.SPRT_BETA) / PQ.SPRT_ALPHA)
    B = math.log(PQ.SPRT_BETA / (1 - PQ.SPRT_ALPHA))

    def sprt(seq, mu1, s):
        lam = np.cumsum([PQ._sprt_llr(v, PQ.SPRT_H0_MU, mu1, s) for v in seq])
        hit_a = int(np.argmax(lam >= A) + 1) if (lam >= A).any() else None
        hit_b = int(np.argmax(lam <= B) + 1) if (lam <= B).any() else None
        verdict = (
            "INFORMATION_DETECTED"
            if hit_a is not None
            else ("NO_INFORMATION" if hit_b is not None else "KEEP_OBSERVING")
        )
        return {
            "mu1": mu1,
            "llr": float(lam[-1]),
            "stopped_at": hit_a or hit_b,
            "verdict": verdict,
            "trajectory": [round(float(v), 4) for v in lam[-30:]],
        }

    overall = [sprt(xs, mu1, sigma) for mu1 in h1_grid]
    positions = {}
    for pos in PQ.POSITIONS:
        seq = per_pos.get(pos)
        if seq is None or seq.size != xs.size:
            continue
        s_pos = float(seq.std(ddof=1))
        if s_pos <= 0:
            continue
        # O-116 设计：位置臂是**探索性次级**（留痕、不告警、不占 α），用次级里最低档
        # （默认 0.110）。⛔ 它与主臂是两个不同口径，不要改成 PRIMARY_ARM_INDEX ——
        # 那会把 5 个位置臂抬进 α 预算，重演 O-116 的 8 重并集（α→0.21）。
        d = sprt(seq, h1_grid[EXPLORATORY_POS_ARM_INDEX], s_pos)
        d["p_actual_mean"] = float(seq.mean())
        d["sigma"] = s_pos
        positions[pos] = d

    bf = {}
    for tau in PQ.BF_PRIOR_TAUS:
        # ⛔ O-124：这里曾按"网格中位下标"取备择（0.110 次级臂）算头行 BF，
        # 而上方 primary 取的是 PRIMARY_ARM_INDEX（0.105）⇒ 同一份报告里 LLR 与 BF
        # 来自两个不同的备择假设。α 归属在主臂，BF 的备择也必须落在主臂。
        bf[str(tau)] = PQ._bayes_factor_10(xs, PQ.SPRT_H0_MU, h1_grid[PRIMARY_ARM_INDEX], tau, sigma)

    drift, drift_ratio = sigma_drift_flag(xs)
    primary = overall[PRIMARY_ARM_INDEX]
    # 预注册主臂：α 预算的唯一消费者，也是退出码 2 的唯一触发者
    alerts = [primary] if primary["verdict"] == "INFORMATION_DETECTED" else []
    # 次级（探索性）：留痕但不告警 —— 守 α 预算，避免 8 重并集把 α 抬到 0.21（O-116）
    secondary_arms = [
        g for i, g in enumerate(overall)
        if i != PRIMARY_ARM_INDEX and g["verdict"] == "INFORMATION_DETECTED"
    ]
    pos_alerts = [p for p, d in positions.items() if d["verdict"] == "INFORMATION_DETECTED"]
    watching = [p for p, d in positions.items() if d["verdict"] == "KEEP_OBSERVING"]

    result = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "archive": args.archive,
        "n_period": int(xs.size),
        "period_range": [periods[0], periods[-1]] if periods else None,
        "sigma": sigma,
        "p_actual_mean": float(xs.mean()),
        "bounds": {"upper": A, "lower": B, "alpha": PQ.SPRT_ALPHA, "beta": PQ.SPRT_BETA},
        "h1_grid": list(h1_grid),
        "overall": overall,
        "positions": positions,
        "bayes_factor_10": bf,
        "bayes_factor_01": {k: (1.0 / v if v else None) for k, v in bf.items()},
        "sigma_drift_suspected": drift,
        "sigma_drift_ratio": drift_ratio,
        "watching_positions": watching,
        "primary_arm": {"index": PRIMARY_ARM_INDEX, **primary},
        "secondary_arms": secondary_arms,
        "secondary_positions": pos_alerts,
        "alert": bool(alerts),
        "alert_reason": (
            None
            if not alerts
            else f"预注册主臂 H1={primary['mu1']} 触上界"
        ),
    }

    os.makedirs(os.path.dirname(args.json_out), exist_ok=True)
    with open(args.json_out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)

    if not args.no_history:
        try:
            with open(HISTORY_PATH, "a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "ts": result["generated_at"],
                            "n_period": result["n_period"],
                            "p_actual_mean": result["p_actual_mean"],
                            "sigma": sigma,
                            "llr": {f"{g['mu1']:.3f}": g["llr"] for g in overall},
                            "verdict": {f"{g['mu1']:.3f}": g["verdict"] for g in overall},
                            "watching": watching,
                            "alert": result["alert"],
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        except OSError as exc:
            print(f"[SENTINEL] 历史轨迹写入失败(非致命): {exc}", file=sys.stderr)

    if not args.quiet:
        print(f"[SENTINEL] n_period={xs.size} σ̂={sigma:.6f} 期均 p_actual={xs.mean():.6f}")
        for i, x in enumerate(overall):
            tag = "主臂★" if i == PRIMARY_ARM_INDEX else "次级"
            print(f"           H1={x['mu1']:.3f}: LLR={x['llr']:+9.3f}  "
                  f"{x['verdict']:<22} 触界期={x['stopped_at'] or '—'}  [{tag}]")
        b = bf.get(str(PQ.BF_PRIOR_TAUS[-1]))
        if b:
            print(f"           BF10={b:.4f}（BF01≈{1/b:.1f}）")
        if watching:
            print(f"           一等监视线（仍未判出）: {', '.join(watching)}")
        if secondary_arms or pos_alerts:
            # 探索性：明确标注"不告警"，防止读者把它读成已确认的发现
            print(f"           次级/位置探索性命中（不告警、不消耗 α 预算）: "
                  f"arms={[g['mu1'] for g in secondary_arms]} pos={pos_alerts}")
        if drift:
            print(f"           ⚠️ σ 漂移疑似（末/首段比={drift_ratio:.2f}）⇒ LLR 不宜跨段累加")
        print(f"           → {args.json_out}")
        if result["alert"]:
            print(f"[SENTINEL][ALERT] {result['alert_reason']}")

    return 2 if result["alert"] else 0


if __name__ == "__main__":
    sys.exit(main())
