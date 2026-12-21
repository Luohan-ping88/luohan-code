"""重启混合 e-process（RME）可复现实验：误报率 / 检出延迟 / 鞅性对照。

对应理论: ``docs/audit/restart_mixture_theory_20261221.md``
实现: ``src/core/evaluation/restart_mixture_detector.py``
生产接入: ``src/core/evaluation/draw_process_monitor.py::PositionMonitor``（影子统计）

三类探测器，同一批模拟数据，同一 α：
  * plain : 单一 KT 混合 e-process（上一轮生产口径） E_t = ∏ L_u，阈值 log(1/α)
  * rme   : 重启混合 e-process M̃_t，阈值 log(1/α)（任意时有效，见命题 R2）
  * cusum : 已知幅度 δ=0.02 的逐数字 CUSUM，阈值 h=10（生产默认，非 α 校准）

运行::

    python scripts/analysis/restart_mixture_experiment.py            # 全量
    python scripts/analysis/restart_mixture_experiment.py --quick    # 少采样

证据落盘: ``models/restart_mixture_experiment.json``（固定种子，逐项可复现）
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.evaluation.restart_mixture_detector import (  # noqa: E402
    RestartMixtureAccumulator,
    direct_mixture,
    log_prior,
)

SEED = 20261221
ALPHA = 0.05
OUT_PATH = ROOT / "models" / "restart_mixture_experiment.json"
N_DIGITS = 10
P0 = 1.0 / N_DIGITS
PRIOR = 0.5
CUSUM_SHIFT = 0.02
CUSUM_H = 10.0


# ──────────────────────────────────────────────────────────────
#  模拟器
# ──────────────────────────────────────────────────────────────
def _draw(rng: np.random.Generator, shape, probs: np.ndarray) -> np.ndarray:
    """按 probs(10) 采样；shape=(流数, 期数)。"""
    return rng.choice(N_DIGITS, size=shape, p=probs)


def _shifted_probs(delta: float, digit: int = 3) -> np.ndarray:
    """某数字概率 +δ，其余等比例压缩（合法概率向量）。"""
    probs = np.full(N_DIGITS, (1.0 - (P0 + delta)) / (N_DIGITS - 1))
    probs[digit] = P0 + delta
    return probs


def _kt_log_lrs(x: np.ndarray) -> np.ndarray:
    """逐期 log L_t = log(q̂_t(x_t)/p0)，q̂ 为 Dirichlet(1/2) 预测分布。"""
    rows, n = x.shape
    counts = np.zeros((rows, N_DIGITS))
    out = np.empty((rows, n))
    ar = np.arange(rows)
    for t in range(n):
        q = (counts[ar, x[:, t]] + PRIOR) / (t + N_DIGITS * PRIOR)
        out[:, t] = np.log(q / P0)
        counts[ar, x[:, t]] += 1.0
    return out


# ──────────────────────────────────────────────────────────────
#  探测器（向量化，纯 NumPy，与生产实现同式）
# ──────────────────────────────────────────────────────────────
def alarm_times_plain(log_lrs: np.ndarray, thresh: float) -> np.ndarray:
    """单一 e-process：首次 log ΣL ≥ thresh 的期号（0 = 未报警/删失）。"""
    cum = np.cumsum(log_lrs, axis=1)
    hit = cum >= thresh
    first = np.where(hit.any(axis=1), hit.argmax(axis=1) + 1, 0)
    return first.astype(int)


def alarm_times_rme(log_lrs: np.ndarray, thresh: float) -> np.ndarray:
    """重启混合：首次 log M̃_t ≥ thresh 的期号（0 = 删失）。"""
    rows, n = log_lrs.shape
    log_m = np.full(rows, -np.inf)
    times = np.zeros(rows, dtype=int)
    log_pi = np.array([log_prior(t) for t in range(1, n + 1)])
    for t in range(1, n + 1):
        log_m = log_lrs[:, t - 1] + np.logaddexp(log_m, log_pi[t - 1])
        aug = np.logaddexp(log_m, -math.log(t + 1))
        newly = (times == 0) & (aug >= thresh)
        times[newly] = t
    return times


def alarm_times_cusum(x: np.ndarray, delta: float = CUSUM_SHIFT, h: float = CUSUM_H) -> np.ndarray:
    """逐数字 CUSUM（生产同式）：任一数字统计量 ≥ h 即报警。"""
    rows, n = x.shape
    p_hit = P0 + delta
    p_miss = (1.0 - p_hit) / (N_DIGITS - 1)
    inc_hit = math.log(p_hit / P0)
    inc_miss = math.log(p_miss / P0)
    stats = np.zeros((rows, N_DIGITS))
    times = np.zeros(rows, dtype=int)
    for t in range(n):
        xb = x[:, t][:, None]
        inc = np.where(np.arange(N_DIGITS)[None, :] == xb, inc_hit, inc_miss)
        stats = np.maximum(0.0, stats + inc)
        newly = (times == 0) & (stats.max(axis=1) >= h)
        times[newly] = t + 1
    return times


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


# ──────────────────────────────────────────────────────────────
#  实验
# ──────────────────────────────────────────────────────────────
def _null_digits(seed: int, n_streams: int, horizon: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return _draw(rng, (n_streams, horizon), np.full(N_DIGITS, P0))


def calibrate_cusum_h(x_null: np.ndarray, delta: float, target: float = ALPHA) -> dict:
    """把 CUSUM 阈值校准到与 e-process 相同的名义 FPR（否则比较不公平）。

    CUSUM 的 ``h`` 不是 α 的函数（命题 3 只给 ``ARL0 ≥ e^h`` 的粗界），产线默认
    ``h=10`` 实测 FPR 仅 0.05%（过保守 ⇒ 白白损失功效）。故用同一批 H0 流做
    二分校准，得到「α=5% 口径」的 h，再比较检出延迟——这是唯一公平的对照方式。
    """
    lo, hi = 0.05, 60.0
    best = {"h": hi, "fpr": 0.0}
    for _ in range(14):
        mid = 0.5 * (lo + hi)
        times = alarm_times_cusum(x_null, delta=delta, h=mid)
        fpr = float((times > 0).mean())
        if fpr > target:
            lo = mid
        else:
            hi = mid
        best = {"h": round(mid, 4), "fpr": round(fpr, 4)}
    return best


def run_null(seed: int, n_streams: int, horizon: int) -> dict:
    x = _null_digits(seed, n_streams, horizon)
    log_lrs = _kt_log_lrs(x)
    thresh = math.log(1.0 / ALPHA)
    det = {
        "plain": alarm_times_plain(log_lrs, thresh),
        "rme": alarm_times_rme(log_lrs, thresh),
        "cusum": alarm_times_cusum(x),
    }
    out = {}
    for name, times in det.items():
        k = int((times > 0).sum())
        lo, hi = wilson(k, n_streams)
        out[name] = {
            "fpr": round(k / n_streams, 4),
            "n_alarm": k,
            "n_streams": n_streams,
            "wilson95": [round(lo, 4), round(hi, 4)],
        }
    # 命题 R2 的数值校验：H0 下 E[M̃_t] 应 ≤ 1
    mart = {}
    for t in (100, 500, horizon):
        mart[str(t)] = round(float(np.mean(_rme_augmented_at(log_lrs, t))), 4)
    out["martingale_mean_augmented"] = mart
    return out


def _rme_augmented_at(log_lrs: np.ndarray, t: int) -> np.ndarray:
    rows = log_lrs.shape[0]
    log_m = np.full(rows, -np.inf)
    for u in range(1, t + 1):
        log_m = log_lrs[:, u - 1] + np.logaddexp(log_m, log_prior(u))
    return np.exp(np.logaddexp(log_m, -math.log(t + 1)))


def run_alt(
    seed: int,
    n_streams: int,
    change_at: int,
    delta: float,
    tail: int,
    cusum_h_matched: float = CUSUM_H,
) -> dict:
    rng = np.random.default_rng(seed)
    horizon = change_at + tail
    probs_alt = _shifted_probs(delta)
    x = np.empty((n_streams, horizon), dtype=int)
    x[:, :change_at] = _draw(rng, (n_streams, change_at), np.full(N_DIGITS, P0))
    x[:, change_at:] = _draw(rng, (n_streams, horizon - change_at), probs_alt)
    log_lrs = _kt_log_lrs(x)
    # oracle：已知真实变点后分布 p₁ 的似然比（信息论下界参考，不用于生产）
    log_oracle = np.log(probs_alt[x] / P0)
    thresh = math.log(1.0 / ALPHA)
    det = {
        "plain": alarm_times_plain(log_lrs, thresh),
        "rme": alarm_times_rme(log_lrs, thresh),
        "cusum_prod_d002": alarm_times_cusum(x),
        "cusum_matched": alarm_times_cusum(x, delta=delta, h=cusum_h_matched),
        "oracle_e": alarm_times_plain(log_oracle, thresh),
        "oracle_rme": alarm_times_rme(log_oracle, thresh),
    }
    # 只看变点之后的报警；变点前报警视为误报（此处单列，不混入延迟）
    out = {}
    for name, times in det.items():
        pre = times[(times > 0) & (times <= change_at)]
        post = times[times > change_at]
        delay = post - change_at
        out[name] = {
            "pre_change_false_alarm_rate": round(len(pre) / n_streams, 4),
            "detect_rate": round(len(delay) / n_streams, 4),
            "median_delay": float(np.median(delay)) if len(delay) else None,
            "p90_delay": float(np.percentile(delay, 90)) if len(delay) else None,
        }
    return {
        "change_at": change_at,
        "delta": delta,
        "tail": tail,
        "n_streams": n_streams,
        "detectors": out,
    }


def check_recursion(seed: int = SEED, n: int = 120) -> dict:
    rng = np.random.default_rng(seed)
    logs = list(rng.normal(-0.02, 0.6, n))
    acc = RestartMixtureAccumulator()
    for v in logs:
        acc.update(float(v))
    direct = direct_mixture(logs)
    return {
        "n": n,
        "recursion_log_m": round(acc.log_m, 10),
        "direct_log_m": round(direct, 10),
        "abs_diff": abs(acc.log_m - direct),
        "pi_sums_to": round(sum(math.exp(log_prior(s)) for s in range(1, 10001)), 6),
    }


def check_production_equivalence(seed: int = SEED, n: int = 200) -> dict:
    """脚本内的 KT 增量累计必须与生产 PositionMonitor 的 log_kt_marg 一致。

    生产 snapshot 把 log_kt_marg 四舍五入到 6 位小数（约 5e-7 量化误差），
    故用累计值对照并取 1e-5 容差；逐期增量做差会把量化误差放大成伪差异。
    """
    from src.core.evaluation.draw_process_monitor import MonitorConfig, PositionMonitor

    rng = np.random.default_rng(seed)
    digits = rng.integers(0, N_DIGITS, n)
    mon = PositionMonitor("wan", MonitorConfig(alpha=ALPHA))
    prod = []
    for d in digits:
        mon.update(int(d))
        prod.append(mon.snapshot()["log_kt_marg"])
    mine = np.cumsum(_kt_log_lrs(digits.reshape(1, -1))[0])
    diff = float(np.max(np.abs(np.asarray(prod) - mine)))
    return {"n": n, "max_abs_diff": diff, "equivalent": diff < 1e-5}


def main() -> int:
    ap = argparse.ArgumentParser(description="RME 可复现实验")
    ap.add_argument("--quick", action="store_true", help="少采样（冒烟用）")
    args = ap.parse_args()

    n_null = 400 if args.quick else 2000
    horizon = 800 if args.quick else 3000
    n_alt = 120 if args.quick else 500
    tail = 500 if args.quick else 1200

    print(f"[RME] seed={SEED} alpha={ALPHA} null_streams={n_null} horizon={horizon}")
    null = run_null(SEED, n_null, horizon)
    for k, v in null.items():
        if k != "martingale_mean_augmented":
            print(f"  H0 {k:6s} FPR={v['fpr']:.4f} (n={v['n_streams']})")

    print("[RME] 变点延迟（中位数 / 检出率 @ 变点后 %d 期）" % tail)
    cusum_calib = {}
    for delta in (0.02, 0.05, 0.10):
        cusum_calib[str(delta)] = calibrate_cusum_h(
            _null_digits(SEED + 777, 800 if args.quick else 2000, horizon), delta
        )
        print(f"  CUSUM 阈值校准 δ={delta:.2f} -> h={cusum_calib[str(delta)]['h']} "
              f"(H0 FPR={cusum_calib[str(delta)]['fpr']})")

    alt = []
    for change_at in (200, 1000, 2500):
        for delta in (0.02, 0.05, 0.10):
            if args.quick and change_at == 2500:
                continue
            r = run_alt(
                SEED + change_at + int(delta * 1000), n_alt, change_at, delta, tail,
                cusum_h_matched=cusum_calib[str(delta)]["h"],
            )
            alt.append(r)
            row = r["detectors"]
            print(
                f"  T={change_at:5d} δ={delta:.2f} "
                f"plain={row['plain']['median_delay']}/{row['plain']['detect_rate']:.2f} "
                f"rme={row['rme']['median_delay']}/{row['rme']['detect_rate']:.2f} "
                f"cusum(prod)={row['cusum_prod_d002']['detect_rate']:.2f} "
                f"cusum(match)={row['cusum_matched']['median_delay']}/{row['cusum_matched']['detect_rate']:.2f} "
                f"oracle_e={row['oracle_e']['median_delay']}/{row['oracle_e']['detect_rate']:.2f}"
            )

    rec = check_recursion()
    equ = check_production_equivalence()
    print(f"[RME] 递推校验 |Δ|={rec['abs_diff']:.2e}；生产等价 max|Δ|={equ['max_abs_diff']:.2e}")

    payload = {
        "schema": 1,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "seed": SEED,
        "alpha": ALPHA,
        "quick": bool(args.quick),
        "implementation": "src/core/evaluation/restart_mixture_detector.py",
        "theory_ref": "docs/audit/restart_mixture_theory_20261221.md",
        "null": null,
        "cusum_calibration": cusum_calib,
        "alternatives": alt,
        "recursion_check": rec,
        "production_equivalence": equ,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[RME] 证据已落盘: {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
