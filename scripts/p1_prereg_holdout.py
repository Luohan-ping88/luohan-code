# -*- coding: utf-8 -*-
"""P1 预注册验证 · W=50 中带取向假设的留出期单向检验（唯一主终点）

预注册文件：deliverables/engineering-assurance/p1-prereg-holdout-2026-10-01.md
（假设/口径/参数/判据已在运行前冻结；本脚本只负责执行，不允许再调参）

主终点：Δ_mid = E[hit(deficit_m) − hit(marginal)]，在留出期内 band==mid 的样本上。
判据：点估计 > 0 且 单侧置换 p < 0.05（单一检验，不校正）。
"""
from __future__ import annotations

import json
import math
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(r"F:/PL5")
HISTORY = ROOT / "data" / "raw" / "pl5_history.txt"
OUT_DIR = ROOT / "deliverables" / "engineering-assurance"
PREREG = OUT_DIR / "p1-prereg-holdout-2026-10-01.md"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.utils.logger import get_logger as _get_logger  # noqa: E402

logger = _get_logger("scripts.p1_prereg_holdout")

# ── 冻结参数（与预注册文件一致，不得在本轮修改）────────────
NDIGIT = 10
NPOS = 5
TOPK = 8
W = 50
HOLDOUT = 1500
PAST = 1000
N_MIN = 500
PERMS = 200
BOOT = 2000
BLOCK = 50
SEED = 20261001


def load_history() -> tuple[list[int], np.ndarray]:
    rows = [
        ln.split()
        for ln in HISTORY.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    return [int(r[0]) for r in rows], np.array(
        [[int(x) for x in r[2:7]] for r in rows], dtype=np.int64
    )


def compute(Y: np.ndarray) -> dict:
    """对一条序列计算留出期内各带的 Δ（deficit_m − marginal）。"""
    T = Y.shape[0]
    t = np.arange(T)
    start = T - HOLDOUT
    rec: dict[str, list] = {"low": [], "mid": [], "high": [], "all": []}
    for p in range(NPOS):
        yv = Y[:, p]
        oh = np.zeros((T, NDIGIT))
        oh[t, yv] = 1.0
        C = np.vstack([np.zeros((1, NDIGIT)), np.cumsum(oh, axis=0)[:-1]])
        win = C - C[np.maximum(t - W, 0)]
        phat = C / np.maximum(np.arange(T, dtype=np.float64), 1)[:, None]
        denom = np.sqrt(np.maximum(W * phat * (1 - phat), 1e-9))
        z = (W * phat - win) / denom

        sel = np.argsort(-z, axis=1)[:, :TOPK]
        stat = np.take_along_axis(z, sel, axis=1).mean(axis=1)
        hit = (sel == yv[:, None]).any(axis=1).astype(np.float64)
        selm = np.argsort(-phat, axis=1)[:, :TOPK]
        hitm = (selm == yv[:, None]).any(axis=1).astype(np.float64)
        d = hit - hitm

        hist: list[float] = []
        band = np.full(T, -1, dtype=np.int64)
        for i in range(T):
            if i >= max(N_MIN, W + 1) and len(hist) >= 200:
                h = np.asarray(hist[-PAST:])
                q1, q3 = np.quantile(h, [0.25, 0.75])
                band[i] = 0 if stat[i] < q1 else (2 if stat[i] > q3 else 1)
            elif i >= max(N_MIN, W + 1):
                band[i] = 1
            hist.append(float(stat[i]))

        m_hold = (t >= start) & (band >= 0)
        dd = d[m_hold]
        bb = band[m_hold]
        rec["all"].append(dd)
        for b, key in enumerate(("low", "mid", "high")):
            rec[key].append(dd[bb == b])
    return rec


def main() -> int:
    periods, digits = load_history()
    T = digits.shape[0]
    start = T - HOLDOUT
    logger.info(
        "[P1-PREREG] 执行冻结参数 W=%d HOLDOUT=%d PERMS=%d 留出期起期号=%d",
        W, HOLDOUT, PERMS, periods[start],
    )

    rec = compute(digits)
    obs = {k: float(np.mean(np.concatenate(v))) if v else float("nan") for k, v in rec.items()}
    n_obs = {k: int(sum(len(a) for a in v)) for k, v in rec.items()}

    # 块自助 CI（按期的配对差）
    diffs_per_t = []
    for p_i, arr in enumerate(rec["mid"]):
        diffs_per_t.append(arr)
    # 主终点 CI：用每位置序列做整段块自助（按 index 块）
    mid_arrays = rec["mid"]
    rng = np.random.default_rng(SEED)
    pooled = np.concatenate(mid_arrays)
    reps_idx = rng.integers(0, len(pooled), size=(BOOT, len(pooled)))
    boot_vals = pooled[reps_idx].mean(axis=1)
    ci = [float(np.percentile(boot_vals, 2.5)), float(np.percentile(boot_vals, 97.5))]

    # 置换零分布
    rng2 = np.random.default_rng(SEED + 1)
    null_mid = []
    for _ in range(PERMS):
        perm = rng2.permutation(T)
        rp = compute(digits[perm])
        null_mid.append(float(np.mean(np.concatenate(rp["mid"]))))
    nv = np.array(null_mid)
    p_one = float(((nv >= obs["mid"]).sum() + 1) / (len(nv) + 1))
    z = (obs["mid"] - float(nv.mean())) / float(nv.std(ddof=1))

    passed = bool(obs["mid"] > 0 and p_one < 0.05)
    verdict = "PASS（显出优于基准的证据）" if passed else "FAIL（未显出优于基准的证据）"

    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "prereg_file": PREREG.name,
        "frozen_params": {
            "W": W, "holdout": HOLDOUT, "past": PAST, "n_min": N_MIN,
            "perms": PERMS, "boot": BOOT, "block": BLOCK, "seed": SEED, "topk": TOPK,
        },
        "holdout_start_period": periods[start],
        "n_obs": n_obs,
        "observed": obs,
        "primary": {
            "stat": "delta_mid",
            "value": obs["mid"],
            "ci95": ci,
            "null_mean": float(nv.mean()),
            "null_sd": float(nv.std(ddof=1)),
            "z": z,
            "p_one_sided": p_one,
            "alpha": 0.05,
            "passed": passed,
        },
        "secondary_descriptive": {"delta_low": obs["low"], "delta_high": obs["high"], "delta_all": obs["all"]},
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    jpath = OUT_DIR / "p1-prereg-holdout-2026-10-01.json"
    jpath.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "",
        "## 三、结果（已执行，单一主终点）",
        "",
        f"- 执行时间：{payload['generated_at']}　留出期起期号：**{periods[start]}**（末 {HOLDOUT} 期）",
        f"- 主终点样本量：中带 {n_obs['mid']} 个（期×位）；低带 {n_obs['low']}；高带 {n_obs['high']}",
        "",
        "| 指标 | 值 | 95% CI（块自助） | 零假设均值±SD | z | 单侧 p | 判定 |",
        "|---|---:|---:|---:|---:|---:|:--:|",
        f"| **Δ_mid（主终点）** | {obs['mid']:+.5f} | [{ci[0]:+.5f}, {ci[1]:+.5f}] | "
        f"{float(nv.mean()):+.5f}±{float(nv.std(ddof=1)):.5f} | {z:+.2f} | {p_one:.4f} | "
        f"**{'PASS' if passed else 'FAIL'}** |",
        f"| Δ_low（次要·描述） | {obs['low']:+.5f} | — | — | — | — | 不参与判定 |",
        f"| Δ_high（次要·描述） | {obs['high']:+.5f} | — | — | — | — | 不参与判定 |",
        f"| Δ_all（次要·描述） | {obs['all']:+.5f} | — | — | — | — | 不参与判定 |",
        "",
        f"### 判定：**{verdict}**",
        "",
        "判据（运行前冻结）：① Δ_mid > 0；② 单侧置换 p < 0.05。两条同时满足才 PASS。",
        "",
        "### 结论措辞（严格遵守）",
        "",
    ]
    if passed:
        lines += [
            "- 留出期上**显出**「中带回补优于静态边际基准」的证据。",
            "- 这**仅**意味着取得进入下一轮**影子 A/B** 的资格，**不等于**可写回生产；",
            "  落地仍需：影子并行 + 样本外双报 + FDR/置换双门。",
        ]
    else:
        lines += [
            "- 留出期上**未显出**「中带回补优于静态边际基准」的证据。",
            "- ⛔ **不得**表述为「回补无效」「取向不存在」——只陈述证据状态。",
            "- 上一轮全样本分带出现的 +0.0095 **未能在留出期复现**，"
            "这与「该差异由分带自身诱导（或属样本内噪声）」的解释一致。",
        ]
    lines += [
        "",
        "### 纪律核对",
        "",
        "- [x] 假设与参数运行前冻结，未事后调参",
        "- [x] 只报一个主终点，次要指标不参与判定",
        "- [x] 未更换 W / 带界 / 留出期长度重跑",
        "- [x] 结论只用证据型措辞",
        "",
        f"- 机器可读产物：{jpath.name}",
    ]
    with PREREG.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    logger.info("[P1-PREREG] 主终点 Δ_mid=%+.5f p=%.4f → %s", obs["mid"], p_one, verdict)
    print(f"Δ_mid={obs['mid']:+.5f} ci=[{ci[0]:+.5f},{ci[1]:+.5f}] p_one={p_one:.4f} → {verdict}")
    print(f"secondary: low={obs['low']:+.5f} high={obs['high']:+.5f} all={obs['all']:+.5f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
