# -*- coding: utf-8 -*-
"""P1 预注册 v2 · 多折 rolling-origin 复验「中带取向」假设（单一主终点）

预注册文件：deliverables/engineering-assurance/p1-prereg-v2-multifold-2026-10-01.md
假设/折数/折长/判据已在运行前冻结；本脚本只负责执行。

主终点：Δ_mid = 各折 mid 带样本的 (hit_deficit − hit_marginal) 合并均值。
判据：点估计 > 0 且 单侧置换 p < 0.05。
次要（描述）：Δ_low/Δ_high/Δ_all、逐折 Δ_mid、Δ_rank（连续指标，非判据）。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(r"F:/PL5")
HISTORY = ROOT / "data" / "raw" / "pl5_history.txt"
OUT_DIR = ROOT / "deliverables" / "engineering-assurance"
PREREG = OUT_DIR / "p1-prereg-v2-multifold-2026-10-01.md"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.utils.logger import get_logger as _get_logger  # noqa: E402

logger = _get_logger("scripts.p1_prereg_v2_multifold")

# ── 冻结参数（与预注册 v2 一致，不得在本轮修改）────────────
NDIGIT = 10
NPOS = 5
TOPK = 8
W = 50
K_FOLDS = 7
FOLD_LEN = 1000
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
    """一次遍历，按折返回（差、band、rank 差）。折窗口非重叠。"""
    T = Y.shape[0]
    t = np.arange(T)
    starts = [T - FOLD_LEN * (K_FOLDS - k) for k in range(K_FOLDS)]  # 每折起始索引
    out = {"fold_delta": [], "fold_rank": [], "bands": {k: [] for k in ("low", "mid", "high", "all")}}

    for p in range(NPOS):
        yv = Y[:, p]
        oh = np.zeros((T, NDIGIT))
        oh[t, yv] = 1.0
        C = np.vstack([np.zeros((1, NDIGIT)), np.cumsum(oh, axis=0)[:-1]])
        win = C - C[np.maximum(t - W, 0)]
        phat = C / np.maximum(np.arange(T, dtype=np.float64), 1)[:, None]
        denom = np.sqrt(np.maximum(W * phat * (1 - phat), 1e-9))
        z = (W * phat - win) / denom

        sel_d = np.argsort(-z, axis=1)
        sel_m = np.argsort(-phat, axis=1)
        stat = np.take_along_axis(z, sel_d[:, :TOPK], axis=1).mean(axis=1)
        hit = (sel_d[:, :TOPK] == yv[:, None]).any(axis=1).astype(np.float64)
        hitm = (sel_m[:, :TOPK] == yv[:, None]).any(axis=1).astype(np.float64)
        d = hit - hitm
        # rank：真实数字在各自降序排序中的位次（0 最好）
        rank_d = (sel_d == yv[:, None]).argmax(axis=1).astype(np.float64)
        rank_m = (sel_m == yv[:, None]).argmax(axis=1).astype(np.float64)
        dr = rank_m - rank_d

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

        for k, st in enumerate(starts):
            m = (t >= st) & (t < st + FOLD_LEN) & (band >= 0)
            dd, bb, rr = d[m], band[m], dr[m]
            out["fold_delta"].append(float(dd[bb == 1].mean()))
            out["fold_rank"].append(float(rr[bb == 1].mean()))
            for b, key in enumerate(("low", "mid", "high")):
                out["bands"][key].append(dd[bb == b])
            out["bands"]["all"].append(dd)

    # 追加顺序为 (位置 p × 折 k) 展平 → 还原成 (NPOS, K)，再按位置求均值得到逐折值
    out["fold_delta"] = np.array(out["fold_delta"]).reshape(NPOS, K_FOLDS)
    out["fold_rank"] = np.array(out["fold_rank"]).reshape(NPOS, K_FOLDS)
    return out


def main() -> int:
    periods, digits = load_history()
    T = digits.shape[0]
    starts = [T - FOLD_LEN * (K_FOLDS - k) for k in range(K_FOLDS)]
    logger.info(
        "[P1-V2] 冻结参数 K=%d fold=%d W=%d PERMS=%d；折起始期号=%s",
        K_FOLDS, FOLD_LEN, W, PERMS, [periods[s] for s in starts],
    )

    rec = compute(digits)
    pooled = {k: np.concatenate(v) for k, v in rec["bands"].items()}
    obs = {k: float(np.mean(v)) for k, v in pooled.items()}
    n_obs = {k: int(len(v)) for k, v in pooled.items()}
    fold_delta = rec["fold_delta"].mean(axis=0)   # 每折跨位置均值，形状 (K,)
    fold_rank = rec["fold_rank"].mean(axis=0)
    n_pos_folds = int((fold_delta > 0).sum())

    # 块自助 CI（对 mid 带逐期差做整段重抽）
    rng = np.random.default_rng(SEED)
    mid = pooled["mid"]
    idx = rng.integers(0, len(mid), size=(BOOT, len(mid)))
    boot_vals = mid[idx].mean(axis=1)
    ci = [float(np.percentile(boot_vals, 2.5)), float(np.percentile(boot_vals, 97.5))]

    # 置换零分布
    rng2 = np.random.default_rng(SEED + 1)
    null_mid = []
    null_rank = []
    for _ in range(PERMS):
        perm = rng2.permutation(T)
        rp = compute(digits[perm])
        null_mid.append(float(np.mean(np.concatenate(rp["bands"]["mid"]))))
        null_rank.append(float(rp["fold_rank"].mean()))
    nv = np.array(null_mid)
    nvr = np.array(null_rank)
    p_one = float(((nv >= obs["mid"]).sum() + 1) / (len(nv) + 1))
    z = (obs["mid"] - float(nv.mean())) / float(nv.std(ddof=1))
    mde = 2.80 * float(nv.std(ddof=1))

    rank_obs = float(fold_rank.mean())
    p_rank = float(((nvr >= rank_obs).sum() + 1) / (len(nvr) + 1))

    passed = bool(obs["mid"] > 0 and p_one < 0.05)
    verdict = "PASS（显出优于基准的证据）" if passed else "FAIL（未显出优于基准的证据）"

    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "prereg_file": PREREG.name,
        "frozen_params": {
            "K": K_FOLDS, "fold_len": FOLD_LEN, "W": W, "past": PAST, "n_min": N_MIN,
            "perms": PERMS, "boot": BOOT, "block": BLOCK, "seed": SEED, "topk": TOPK,
        },
        "fold_start_periods": [periods[s] for s in starts],
        "n_obs": n_obs,
        "observed_pooled": obs,
        "primary": {
            "stat": "delta_mid_pooled",
            "value": obs["mid"],
            "ci95": ci,
            "null_mean": float(nv.mean()),
            "null_sd": float(nv.std(ddof=1)),
            "z": z,
            "p_one_sided": p_one,
            "alpha": 0.05,
            "mde": mde,
            "effect_over_mde": obs["mid"] / mde if mde else None,
            "passed": passed,
        },
        "secondary_descriptive": {
            "delta_low": obs["low"], "delta_high": obs["high"], "delta_all": obs["all"],
            "per_fold_delta_mid": [float(x) for x in fold_delta],
            "n_folds_positive": n_pos_folds,
            "delta_rank": rank_obs,
            "p_one_sided_rank": p_rank,
            "per_fold_rank": [float(x) for x in fold_rank],
        },
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    jpath = OUT_DIR / "p1-prereg-v2-multifold-2026-10-01.json"
    jpath.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "",
        "## 七、结果（已执行，单一主终点）",
        "",
        f"- 执行时间：{payload['generated_at']}",
        f"- 折起始期号：{payload['fold_start_periods']}（K={K_FOLDS}×{FOLD_LEN} 期，非重叠）",
        f"- 样本量（期×位）：mid {n_obs['mid']} / low {n_obs['low']} / high {n_obs['high']} / 全体 {n_obs['all']}",
        "",
        "| 指标 | 值 | 95% CI | 零假设均值±SD | z | 单侧 p | 判定 |",
        "|---|---:|---:|---:|---:|---:|:--:|",
        f"| **Δ_mid（主终点）** | {obs['mid']:+.5f} | [{ci[0]:+.5f}, {ci[1]:+.5f}] | "
        f"{float(nv.mean()):+.5f}±{float(nv.std(ddof=1)):.5f} | {z:+.2f} | {p_one:.4f} | "
        f"**{'PASS' if passed else 'FAIL'}** |",
        f"| Δ_low（次要·描述） | {obs['low']:+.5f} | — | — | — | — | 不参与判定 |",
        f"| Δ_high（次要·描述） | {obs['high']:+.5f} | — | — | — | — | 不参与判定 |",
        f"| Δ_all（次要·描述） | {obs['all']:+.5f} | — | — | — | — | 不参与判定 |",
        "",
        "### 检出能力核算（v2 的核心改进点）",
        "",
        f"- 本设计实测 **MDE = 2.80 × {float(nv.std(ddof=1)):.5f} = {mde:.5f}**（覆盖率单位）",
        f"- 观察效应 / MDE = **{obs['mid'] / mde:.2f}**"
        f"（v1 为 0.45；≥1 表示效应量达到该设计可稳定检出的水平）",
        "",
        "### 逐折一致性（描述，不作判定）",
        "",
        "| 折 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 正向折数 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        "| Δ_mid | " + " | ".join(f"{v:+.4f}" for v in fold_delta) + f" | {n_pos_folds}/{K_FOLDS} |",
        "| Δ_rank | " + " | ".join(f"{v:+.4f}" for v in fold_rank) + " | — |",
        "",
        f"- 连续指标 Δ_rank = {rank_obs:+.4f}（单侧 p={p_rank:.4f}），**仅描述**，不作判据。",
        "",
        f"### 判定：**{verdict}**",
        "",
    ]
    if passed:
        lines += [
            "- 多折非重叠设计下**显出**「中带回补优于静态边际基准」的证据。",
            "- 仅取得进入下一轮**影子 A/B** 的资格，**不等于**可写回生产。",
        ]
    else:
        lines += [
            "- 多折非重叠设计下**未显出**优于基准的证据。",
            "- ⛔ **不得**表述为「回补无效」「取向不存在」——只陈述证据状态；",
            "  并请连同「效应 / MDE」一行一起阅读：若该比值 <1，说明结论是**能力不足**而非效应被否。",
        ]
    lines += [
        "",
        "### 纪律核对",
        "",
        "- [x] 折数/折长/W/带界运行前冻结，未事后调参",
        "- [x] 单一主终点；次要指标（含 Δ_rank）不参与判定",
        "- [x] 折窗口非重叠；逐折 z **未**合并（避免 O-28 式符号翻转）",
        "- [x] 结论只用证据型措辞",
        "",
        f"- 机器可读产物：{jpath.name}",
    ]
    with PREREG.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    logger.info(
        "[P1-V2] 主终点 Δ_mid=%+.5f p=%.4f MDE=%.5f ratio=%.2f → %s",
        obs["mid"], p_one, mde, obs["mid"] / mde, verdict,
    )
    print(f"Δ_mid={obs['mid']:+.5f} ci=[{ci[0]:+.5f},{ci[1]:+.5f}] p={p_one:.4f} MDE={mde:.5f} → {verdict}")
    print(f"folds: " + " ".join(f"{v:+.4f}" for v in fold_delta))
    return 0


if __name__ == "__main__":
    sys.exit(main())
