#!/usr/bin/env python3
"""开奖过程在线监测 · 可复现实验（2026-12-20）。

对应理论文档：``docs/audit/draw_process_monitor_theory_20261220.md``。
本脚本产出四组证据，全部可重跑（固定种子）：

E1 误报率标定（命题 1 / Ville）：H0 下任意时刻看 log e ≥ log(1/α) 的概率 ≤ α。
   对照：**每期偷看**的固定窗口 t 检验（现行 `proper_scoring_gate.summarize` 口径）
   在同样数据上会显著超发误报——这是「序贯看必须用 e-process」的直接证据。
E2 检出延迟（命题 2）：已知边际偏移 δ，实测延迟 vs 理论
   ``(log(1/α)+log(NK))/增速``，并给出 CUSUM 对照。
E3 真实数据扫描：7793 期 × 5 位的生产数据上跑完整监测器，报告是否报警、最大 e 值。
E4 结构相依的功效：合成一阶马尔可夫依赖，检验 KT 转移 e-process 能否检出。

用法：
    python scripts/analysis/draw_process_monitor_experiment.py
    python scripts/analysis/draw_process_monitor_experiment.py --quick   # 少采样
证据落盘：``models/draw_process_monitor_experiment.json``（models/*.json 入库白名单）。
"""

from __future__ import annotations

import argparse
import math
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.evaluation.draw_process_monitor import (  # noqa: E402
    DEFAULT_BETS,
    MonitorConfig,
    PositionMonitor,
    run_and_persist,
    simulate_false_alarm,
    theoretical_delay,
)
from src.core.utils.atomic_io import atomic_write_json  # noqa: E402
from src.core.utils.time_utils import now_utc8  # noqa: E402

OUT_PATH = ROOT / "models" / "draw_process_monitor_experiment.json"
POSITIONS = ("wan", "qian", "bai", "shi", "ge")


# ──────────────────────────────────────────────────────────────
#  E1 误报率：e-process vs 每期偷看的 t 检验
# ──────────────────────────────────────────────────────────────


def _peeking_ztest_false_alarm(
    n_sims: int, n_periods: int, window: int, alpha: float, seed: int
) -> dict:
    """对照实验：对「某数字频率 = 0.1」做**固定窗口 z 检验**，比较两种看法。

    * ``peek_every_period``：每期都检验一次（工程上最常见，也正是"每期看报告"的做法）；
    * ``single_look``：只在最后一期检验一次（教科书口径）。

    同一份 H0 数据、同一 α，偷看口径的误报率会被多重比较放大 —— 这正是
    e-process（命题 1）要解决的问题：e-process 的保证对**任意停时**成立。
    """
    rng = np.random.default_rng(seed)
    z_crit = 1.959964
    peek_alarms = 0
    single_alarms = 0
    for _ in range(n_sims):
        x = (rng.integers(0, 10, size=n_periods) == 0).astype(float)
        fired = False
        for t in range(window, n_periods + 1):
            p_hat = float(x[t - window : t].mean())
            se = math.sqrt(0.1 * 0.9 / window)
            if abs(p_hat - 0.1) / se > z_crit:
                fired = True
                break
        if fired:
            peek_alarms += 1
        p_all = float(x.mean())
        se_all = math.sqrt(0.1 * 0.9 / n_periods)
        if abs(p_all - 0.1) / se_all > z_crit:
            single_alarms += 1
    return {
        "n_sims": int(n_sims),
        "n_periods": int(n_periods),
        "window": int(window),
        "alpha": float(alpha),
        "peek_every_period_fpr": round(peek_alarms / max(n_sims, 1), 4),
        "single_look_fpr": round(single_alarms / max(n_sims, 1), 4),
        "nominal_alpha": float(alpha),
        "note": (
            "同一份 H0 数据：单次检验 ≈ α（教科书正确），每期偷看则远超 α（多重比较）；"
            "e-process 的 Ville 界对任意停时成立，因此『每期都看』也不会超发。"
        ),
    }


# ──────────────────────────────────────────────────────────────
#  E2 检出延迟
# ──────────────────────────────────────────────────────────────


def _detect_delay(
    cfg: MonitorConfig,
    delta: float,
    n_sims: int,
    pre: int,
    post: int,
    seed: int,
) -> dict:
    rng = np.random.default_rng(seed)
    target = 3
    probs = np.full(10, (1.0 - (0.1 + delta)) / 9.0)
    probs[target] = 0.1 + delta
    delays: list[int] = []
    cusum_delays: list[int] = []
    for _ in range(n_sims):
        pre_seq = rng.integers(0, 10, size=pre)
        post_seq = rng.choice(10, size=post, p=probs)
        seq = list(pre_seq) + list(post_seq)
        mon = PositionMonitor("sim", cfg)
        hit = None
        cusum_hit = None
        for i, d in enumerate(seq, start=1):
            mon.update(int(d))
            if i > pre:
                if hit is None and mon.alarm:
                    hit = i - pre
                if cusum_hit is None and mon.cusum_alarm:
                    cusum_hit = i - pre
            if hit is not None and cusum_hit is not None:
                break
        if hit is not None:
            delays.append(hit)
        if cusum_hit is not None:
            cusum_delays.append(cusum_hit)
    n_comp = 10 * len(cfg.bets)
    best_bet = max(DEFAULT_BETS, key=lambda b: theoretical_delay(delta, cfg.alpha, b)["growth_per_period"] or -9)
    return {
        "delta": float(delta),
        "target_digit": target,
        "n_sims": int(n_sims),
        "pre_periods": int(pre),
        "post_periods_cap": int(post),
        "detected": len(delays),
        "detection_rate": round(len(delays) / max(n_sims, 1), 4),
        "median_delay": float(np.median(delays)) if delays else None,
        "p90_delay": float(np.percentile(delays, 90)) if delays else None,
        "cusum_detected": len(cusum_delays),
        "cusum_median_delay": float(np.median(cusum_delays)) if cusum_delays else None,
        "theory_mixture": theoretical_delay(delta, cfg.alpha, bet=best_bet, n_components=n_comp),
        "theory_oracle": theoretical_delay(delta, cfg.alpha, bet=best_bet, n_components=1),
    }


# ──────────────────────────────────────────────────────────────
#  E4 结构相依功效（KT 转移 e-process）
# ──────────────────────────────────────────────────────────────


def _dependence_power(
    cfg: MonitorConfig, stay: float, n_sims: int, pre: int, post: int, seed: int
) -> dict:
    """post 段：P(X_t = X_{t−1}) = stay（H0 下 = 0.1）。检查转移 e-process 是否检出。"""
    rng = np.random.default_rng(seed)
    delays: list[int] = []
    for _ in range(n_sims):
        seq = list(rng.integers(0, 10, size=pre))
        last = seq[-1]
        for _ in range(post):
            if rng.random() < stay:
                d = last
            else:
                d = int(rng.choice([x for x in range(10) if x != last]))
            seq.append(d)
            last = d
        mon = PositionMonitor("sim", cfg)
        hit = None
        for i, d in enumerate(seq, start=1):
            mon.update(int(d))
            if i > pre and mon._log_kt_trans >= cfg.log_threshold:
                hit = i - pre
                break
        if hit is not None:
            delays.append(hit)
    return {
        "stay_prob": float(stay),
        "null_stay_prob": 0.1,
        "n_sims": int(n_sims),
        "detected": len(delays),
        "detection_rate": round(len(delays) / max(n_sims, 1), 4),
        "median_delay": float(np.median(delays)) if delays else None,
        "post_periods_cap": int(post),
    }


# ──────────────────────────────────────────────────────────────
#  E3 真实数据扫描
# ──────────────────────────────────────────────────────────────


def _real_data_scan(cfg: MonitorConfig) -> dict:
    from src.core.data.collector import PL5DataCollector

    df = PL5DataCollector().load_processed_data()
    df = df.sort_values("period")
    rows = df[["period", *POSITIONS]].to_dict("records") if all(
        p in df.columns for p in POSITIONS
    ) else []
    if not rows:
        return {"status": "NO_DATA"}
    finals = {}
    peaks = {}
    monitors = {p: PositionMonitor(p, cfg) for p in POSITIONS}
    for rec in rows:
        for p in POSITIONS:
            try:
                monitors[p].update(int(rec[p]))
            except (TypeError, ValueError):
                continue
    for p, m in monitors.items():
        snap = m.snapshot()
        final = {k: snap[k] for k in ("n", "log_e", "e_value", "alarm", "log_kt_marg",
                                      "log_kt_trans", "suspect_digit", "cusum_max")}
        if isinstance(final["e_value"], float):
            final["e_value"] = float(f"{final['e_value']:.6g}")
        finals[p] = final
        peaks[p] = round(float(m.log_e), 6)
    last_period = str(rows[-1]["period"])
    return {
        "status": "OK",
        "n_periods": len(rows),
        "last_period": last_period,
        "alpha": cfg.alpha,
        "threshold_log_e": round(cfg.log_threshold, 6),
        "positions": finals,
        "max_log_e": max(peaks.values()),
        "any_alarm": any(v["alarm"] for v in finals.values()),
        "verdict": "ALARM" if any(v["alarm"] for v in finals.values()) else "NO_DEVIATION",
        "note": (
            "log e 远低于阈值 ⇔ 在 7793 期量级上没有任何边际/转移偏离的证据；"
            "这是『当前窗口未检出边缘』的定量版本，而不是『永远不会有信号』的断言。"
        ),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="开奖过程在线监测 · 可复现实验")
    ap.add_argument("--quick", action="store_true", help="小样本快速跑（CI/自测）")
    ap.add_argument("--out", default=str(OUT_PATH))
    ap.add_argument("--seed", type=int, default=20261220)
    args = ap.parse_args()

    n1 = 150 if args.quick else 500
    n2 = 40 if args.quick else 150
    n4 = 30 if args.quick else 100
    t0 = time.time()
    cfg05 = MonitorConfig(alpha=0.05)
    cfg01 = MonitorConfig(alpha=0.01)

    e1 = {
        "alpha_0.05_e_process": simulate_false_alarm(cfg05, n_periods=400, n_sims=n1, seed=args.seed),
        "alpha_0.01_e_process": simulate_false_alarm(cfg01, n_periods=400, n_sims=n1, seed=args.seed + 1),
        "alpha_0.05_peeking_ztest": _peeking_ztest_false_alarm(
            n_sims=n1, n_periods=400, window=120, alpha=0.05, seed=args.seed + 2
        ),
    }

    e2 = [
        _detect_delay(cfg01, delta=d, n_sims=n2, pre=200, post=1500, seed=args.seed + 10 + i)
        for i, d in enumerate((0.02, 0.04, 0.06, 0.10))
    ]

    e4 = [
        _dependence_power(cfg01, stay=s, n_sims=n4, pre=200, post=2000, seed=args.seed + 40 + i)
        for i, s in enumerate((0.14, 0.25))
    ]

    e3 = _real_data_scan(cfg01)

    payload = {
        "schema": 1,
        "generated_at": now_utc8().isoformat(),
        "seed": args.seed,
        "quick": bool(args.quick),
        "runtime_sec": round(time.time() - t0, 1),
        "theory_ref": "docs/audit/draw_process_monitor_theory_20261220.md",
        "config": cfg01.to_dict(),
        "E1_false_alarm_calibration": e1,
        "E2_detection_delay": e2,
        "E3_real_data_scan": e3,
        "E4_dependence_power": e4,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(out, payload)

    # ── 终端摘要（人读）──
    print("=" * 78)
    print("E1 误报率标定（400 期/次，H0 = iid 均匀）")
    for k, v in e1.items():
        if "empirical_fpr" in v:
            print(f"  {k:26s} α={v['alpha']:<5} 实测 FPR={v['empirical_fpr']:<7} "
                  f"误报次数={v['false_alarms']}/{v['n_sims']}")
        else:
            print(f"  {k:26s} 单次检验 FPR={v['single_look_fpr']:<7} "
                  f"每期偷看 FPR={v['peek_every_period_fpr']:<7}（α={v['nominal_alpha']}）")
    print("E2 检出延迟（α=0.01；theory=混合先验修正式）")
    for r in e2:
        th = r["theory_mixture"]
        print(f"  δ={r['delta']:<5} 检出率={r['detection_rate']:<6} "
              f"中位延迟={r['median_delay']} 理论={th['delay_via_growth']} "
              f"CUSUM中位={r['cusum_median_delay']}")
    print("E4 结构相依功效（一阶马尔可夫）")
    for r in e4:
        print(f"  P(重复)={r['stay_prob']:<5} 检出率={r['detection_rate']:<6} 中位延迟={r['median_delay']}")
    print("E3 真实数据扫描")
    if e3.get("status") == "OK":
        print(f"  {e3['n_periods']} 期（最新 {e3['last_period']}） verdict={e3['verdict']} "
              f"max_log_e={e3['max_log_e']:.2f}（阈值 {e3['threshold_log_e']:.2f}）")
        for p, v in e3["positions"].items():
            print(f"    {p}: log_e={v['log_e']:>8.2f} e={v['e_value']:<10} "
                  f"KT转移={v['log_kt_trans']:>8.2f} CUSUM={v['cusum_max']:.2f}")
    else:
        print(f"  {e3}")
    print(f"证据落盘: {out}（耗时 {payload['runtime_sec']}s）")
    print("=" * 78)

    # 在线台账也顺手推进一期（真实数据增量），便于主链复用同一状态
    try:
        _ = run_and_persist()
    except Exception as exc:  # 台账推进失败不影响实验证据
        print(f"[warn] 在线台账推进失败: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
