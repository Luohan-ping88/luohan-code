"""校准收缩影子审计（只读，P1-1）。

背景
----
`fusion_trace.jsonl` 每期每位置已落 `p_final`（10 元概率）。本脚本把
「收缩到均匀」的反事实算出来，与生产 `p_final` 做**配对**比较：

    p_cal(λ) = (1-λ)·p_final + λ/10

零假设（排列五 i.i.d.）下 Brier 最优解是均匀 0.09；只要生产 p_final 携带的
不是信息而是噪声，收缩就会**降低** Brier。λ 由 walk-forward 选择，禁止前视。

纪律
----
* 纯只读：不碰模型、不碰归档、不改任何生产状态；只写 `logs/calibration_shadow.json`。
* 单一数据源：`data/archive/fusion_trace.jsonl`（每期 +5 行）+ `prediction_archive.json` 的 actual。
* 样本不足时明确输出 INSUFFICIENT，绝不"凑结论"。

开闸条件（与报告 §4 P1-1 一致）
------------------------------
    n_period ≥ 30 且 配对 Brier 差 95%CI 上界 < 0 且 置换 p < 0.05
"""
from __future__ import annotations

import json
import math
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TRACE = ROOT / "data" / "archive" / "fusion_trace.jsonl"
ARCHIVE = ROOT / "data" / "archive" / "prediction_archive.json"
OUT = ROOT / "logs" / "calibration_shadow.json"

LAMBDA_GRID = [round(i / 20, 2) for i in range(0, 21)]
LAMBDA_FROZEN = 0.60          # walk-forward(2026-10-23) 训练集最优，评估集 Brier -0.00047
MIN_PERIODS = 30
N_PERM = 2000


def brier(p: list[float], a: int) -> float:
    return (sum(x * x for x in p) + 1.0 - 2.0 * p[a]) / 10.0


def shrink(p: list[float], lam: float) -> list[float]:
    q = [(1.0 - lam) * x + lam / 10.0 for x in p]
    s = sum(q)
    return [x / s for x in q]


def load_pairs() -> list[dict]:
    if not TRACE.exists() or not ARCHIVE.exists():
        return []
    arch = json.loads(ARCHIVE.read_text(encoding="utf-8"))
    pairs = []
    for line in TRACE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except Exception:
            continue
        p = row.get("p_final")
        pos = row.get("position")
        period = str(row.get("period"))
        if not p or len(p) != 10 or not pos:
            continue
        act = ((arch.get(period) or {}).get("actual") or {}).get(pos)
        if not isinstance(act, int):
            continue
        pairs.append({"period": period, "position": pos, "p": [float(x) for x in p], "a": act})
    return pairs


def main() -> int:
    pairs = load_pairs()
    periods = sorted({p["period"] for p in pairs})
    n = len(pairs)

    payload: dict = {
        "schema": "pl5.calibration_shadow/1.0",
        "n_obs": n,
        "n_period": len(periods),
        "periods": periods,
        "lambda_frozen": LAMBDA_FROZEN,
        "min_periods": MIN_PERIODS,
    }

    if n == 0:
        payload.update({"verdict": "NO_DATA", "note": "fusion_trace 无可用 p_final 或尚无开奖对账"})
        OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[CAL-SHADOW] n_obs=0 -> NO_DATA（{OUT}）")
        return 0

    b_prod = sum(brier(x["p"], x["a"]) for x in pairs) / n
    b_uni = 0.09
    b_shr = sum(brier(shrink(x["p"], LAMBDA_FROZEN), x["a"]) for x in pairs) / n

    diffs = [brier(shrink(x["p"], LAMBDA_FROZEN), x["a"]) - brier(x["p"], x["a"]) for x in pairs]
    mu = sum(diffs) / n
    if n > 1:
        sd = math.sqrt(sum((d - mu) ** 2 for d in diffs) / (n - 1))
        se = sd / math.sqrt(n)
    else:
        sd = se = float("nan")
    ci = (mu - 1.96 * se, mu + 1.96 * se) if se == se else (float("nan"), float("nan"))

    # 置换检验（符号翻转）：H0 收缩无改善
    rng = random.Random(20261023)
    ext = 0
    for _ in range(N_PERM):
        s = sum(d * (1 if rng.random() < 0.5 else -1) for d in diffs)
        if abs(s) >= abs(sum(diffs)):
            ext += 1
    p_perm = (ext + 1) / (N_PERM + 1)

    # 冻结 λ 是否为样本内最优
    grid = {lam: sum(brier(shrink(x["p"], lam), x["a"]) for x in pairs) / n for lam in LAMBDA_GRID}
    lam_best = min(grid, key=grid.get)

    ready = len(periods) >= MIN_PERIODS and ci[1] == ci[1] and ci[1] < 0 and p_perm < 0.05
    payload.update({
        "brier_prod": round(b_prod, 6),
        "brier_uniform": b_uni,
        "brier_shrunk_frozen": round(b_shr, 6),
        "delta_shrunk_minus_prod": round(mu, 6),
        "delta_ci95": [round(ci[0], 6) if ci[0] == ci[0] else None,
                       round(ci[1], 6) if ci[1] == ci[1] else None],
        "perm_p": round(p_perm, 4),
        "lambda_best_insample": lam_best,
        "brier_grid": {str(k): round(v, 6) for k, v in grid.items()},
        "verdict": "READY_TO_OPEN" if ready else ("INSUFFICIENT_PERIODS" if len(periods) < MIN_PERIODS else "NOT_SIGNIFICANT"),
        "gate": {
            "periods": f"{len(periods)}/{MIN_PERIODS}",
            "ci_upper_lt_zero": bool(ci[1] == ci[1] and ci[1] < 0),
            "perm_p_lt_0.05": bool(p_perm < 0.05),
        },
        "note": ("影子只记录反事实；生产 p_final 未做任何改动。开闸须三条件同时成立。"),
    })
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[CAL-SHADOW] n_obs={n} n_period={len(periods)}")
    print(f"  Brier: 生产={b_prod:.6f}  收缩λ={LAMBDA_FROZEN:.2f}={b_shr:.6f}  均匀=0.090000")
    print(f"  配对差(收缩-生产)={mu:+.6f}  95%CI=[{ci[0]:+.6f},{ci[1]:+.6f}]  置换p={p_perm:.4f}")
    print(f"  样本内最优 λ={lam_best:.2f}  |  判定={payload['verdict']}（期数 {len(periods)}/{MIN_PERIODS}）")
    print(f"  → {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
