# -*- coding: utf-8 -*-
"""P1 预注册 v3 · 惯性方向（recent_hot W=100）vs 静态边际 —— 双零分布确证性检验

预注册文件：deliverables/engineering-assurance/p1-prereg-v3-inertia-2026-10-01.md
假设/参数/判据已在运行前冻结；本脚本只负责执行。

主终点：Δ_cov = mean(hit_hot − hit_marginal)，全部可评估期×5 位（t≥500，n=36190）。
判据：Δ_cov > 0 且 置换零分布（N1，保守者为准）单侧 p < 0.025。
零分布：N1 = 整行无放回打乱（置换，保守侧）；N2 = 整行有放回重抽（行自助，无 FPC 侧）。
次要（描述）：Δ_rank、逐段 Δ_cov（7×1000 非重叠段）。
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
PREREG = OUT_DIR / "p1-prereg-v3-inertia-2026-10-01.md"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.utils.logger import get_logger as _get_logger  # noqa: E402

logger = _get_logger("scripts.p1_prereg_v3_inertia")

# ── 冻结参数（与预注册 v3 一致，不得在本轮修改）────────────
NDIGIT = 10
NPOS = 5
TOPK = 8
W = 100
N_MIN = 500
K_FOLDS = 7
FOLD_LEN = 1000
PERMS = 200          # N1 置换
BOOTS = 200          # N2 行自助
ALPHA = 0.025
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


def compute(Y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """返回 (d, dr)，形状 (T, NPOS)；t < max(N_MIN, W+1) 处为 nan。

    d  = hit_hot − hit_marginal（Top-8 集合覆盖差，业务口径）
    dr = rank_marginal − rank_hot（真实数字在各自降序中的位次差，连续指标）
    """
    T = Y.shape[0]
    t = np.arange(T)
    valid = t >= max(N_MIN, W + 1)
    d = np.full((T, NPOS), np.nan)
    dr = np.full((T, NPOS), np.nan)
    for p in range(NPOS):
        yv = Y[:, p]
        oh = np.zeros((T, NDIGIT))
        oh[t, yv] = 1.0
        C = np.vstack([np.zeros((1, NDIGIT)), np.cumsum(oh, axis=0)[:-1]])
        win = C - C[np.maximum(t - W, 0)]                      # 最近 W 期计数
        phat = C / np.maximum(t.astype(np.float64), 1)[:, None]  # 累计边际
        ord_hot = np.argsort(-win, axis=1)                     # 并列按数字序号破缺
        ord_mar = np.argsort(-phat, axis=1)
        hit_hot = (ord_hot[:, :TOPK] == yv[:, None]).any(axis=1).astype(np.float64)
        hit_mar = (ord_mar[:, :TOPK] == yv[:, None]).any(axis=1).astype(np.float64)
        d[:, p] = np.where(valid, hit_hot - hit_mar, np.nan)
        rank_hot = (ord_hot == yv[:, None]).argmax(axis=1).astype(np.float64)
        rank_mar = (ord_mar == yv[:, None]).argmax(axis=1).astype(np.float64)
        dr[:, p] = np.where(valid, rank_mar - rank_hot, np.nan)
    return d, dr


def fold_means(d: np.ndarray) -> list[float]:
    T = d.shape[0]
    out = []
    for k in range(K_FOLDS):
        st = T - FOLD_LEN * (K_FOLDS - k)
        m = d[st:st + FOLD_LEN]
        out.append(float(np.nanmean(m)))
    return out


def main() -> int:
    periods, digits = load_history()
    T = digits.shape[0]
    logger.info(
        "[P1-V3] 冻结参数 W=%d n_min=%d PERMS=%d BOOTS=%d alpha=%.3f records=%d",
        W, N_MIN, PERMS, BOOTS, ALPHA, T,
    )

    d_obs, dr_obs = compute(digits)
    obs_cov = float(np.nanmean(d_obs))
    obs_rank = float(np.nanmean(dr_obs))
    n_obs = int(np.sum(~np.isnan(d_obs[:, 0])))
    folds = fold_means(d_obs)
    logger.info(
        "[P1-V3] 观测 Δ_cov=%+.5f Δ_rank=%+.5f n=%d 逐段=%s",
        obs_cov, obs_rank, n_obs, ["%+.4f" % v for v in folds],
    )

    # N1 置换（保守侧）/ N2 行自助（无 FPC 侧）
    rng1 = np.random.default_rng(SEED + 1)
    rng2 = np.random.default_rng(SEED + 2)
    null1, null2, null1_rank, null2_rank = [], [], [], []
    for _ in range(PERMS):
        d1, r1 = compute(digits[rng1.permutation(T)])
        null1.append(float(np.nanmean(d1)))
        null1_rank.append(float(np.nanmean(r1)))
        d2, r2 = compute(digits[rng2.integers(0, T, size=T)])
        null2.append(float(np.nanmean(d2)))
        null2_rank.append(float(np.nanmean(r2)))
    n1 = np.asarray(null1)
    n2 = np.asarray(null2)
    nr1 = np.asarray(null1_rank)
    nr2 = np.asarray(null2_rank)

    p1 = float(((n1 >= obs_cov).sum() + 1) / (len(n1) + 1))
    p2 = float(((n2 >= obs_cov).sum() + 1) / (len(n2) + 1))
    z1 = (obs_cov - float(n1.mean())) / float(n1.std(ddof=1))
    mde1 = 2.80 * float(n1.std(ddof=1))
    mde2 = 2.80 * float(n2.std(ddof=1))
    p_rank1 = float(((nr1 >= obs_rank).sum() + 1) / (len(nr1) + 1))

    passed = bool(obs_cov > 0 and p1 < ALPHA)
    n2_only = bool(not passed and p2 < ALPHA and obs_cov > 0)
    verdict = "PASS（显出优于基准的证据）" if passed else "FAIL（未显出优于基准的证据）"

    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "prereg_file": PREREG.name,
        "frozen_params": {
            "W": W, "n_min": N_MIN, "perms": PERMS, "boots": BOOTS,
            "alpha": ALPHA, "seed": SEED, "topk": TOPK, "rule": "recent_hot",
            "baseline": "marginal(cumulative phat)",
        },
        "n_obs_period_position": n_obs,
        "observed": {"delta_cov": obs_cov, "delta_rank": obs_rank,
                     "fold_delta_cov": folds},
        "null_N1_permutation": {"mean": float(n1.mean()), "sd": float(n1.std(ddof=1)),
                                "p_one_sided": p1, "z": float(z1), "mde": mde1},
        "null_N2_rowbootstrap": {"mean": float(n2.mean()), "sd": float(n2.std(ddof=1)),
                                 "p_one_sided": p2, "mde": mde2},
        "secondary_rank": {"delta_rank": obs_rank,
                           "p_one_sided_N1": p_rank1},
        "passed": passed,
        "n2_only_sensitive": n2_only,
        "verdict": verdict,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    jpath = OUT_DIR / "p1-prereg-v3-inertia-2026-10-01.json"
    jpath.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "",
        "## 六、结果（已执行，单一主终点）",
        "",
        f"- 执行时间：{payload['generated_at']}",
        f"- 样本量：{n_obs} 期 × 5 位 = {n_obs * NPOS}（t ≥ {max(N_MIN, W + 1)}）",
        "",
        "| 指标 | 值 | 零均值±SD | z | 单侧 p | 判定 |",
        "|---|---:|---:|---:|---:|:--:|",
        f"| **Δ_cov（主终点）** | {obs_cov:+.5f} | "
        f"N1 置换 {float(n1.mean()):+.5f}±{float(n1.std(ddof=1)):.5f} | {z1:+.2f} | "
        f"**{p1:.4f}** | **{'PASS' if passed else 'FAIL'}** |",
        f"| Δ_cov vs N2 行自助 | — | {float(n2.mean()):+.5f}±{float(n2.std(ddof=1)):.5f} | — | "
        f"{p2:.4f} | 仅披露 |",
        f"| Δ_rank（次要·描述） | {obs_rank:+.5f} | N1 {float(nr1.mean()):+.5f}±{float(nr1.std(ddof=1)):.5f} | — | "
        f"{p_rank1:.4f} | 不参与判定 |",
        "",
        "### 检出能力核算",
        "",
        f"- MDE(N1) = 2.80 × {float(n1.std(ddof=1)):.5f} = **{mde1:.5f}**；"
        f"MDE(N2) = {mde2:.5f}",
        f"- 观察效应 / MDE(N1) = **{obs_cov / mde1:.2f}**"
        f"（预注册第四节预估 0.55–0.69；≥1 才达到该设计可稳定检出的水平）",
        "",
        "### 逐段方向（描述，不作判定）",
        "",
        "| 段 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 正向段数 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        "| Δ_cov | " + " | ".join(f"{v:+.4f}" for v in folds)
        + f" | {sum(1 for v in folds if v > 0)}/{K_FOLDS} |",
        "",
        f"### 判定：**{verdict}**",
        "",
    ]
    if passed:
        lines += [
            "- 惯性规则在保守零分布下**显出**优于静态边际基准的证据。",
            "- 仅取得进入**影子 A/B** 的资格，⛔ 不写回生产。",
        ]
    else:
        lines += [
            "- 保守零分布（N1 置换）下**未显出**优于基准的证据。",
        ]
        if n2_only:
            lines += [
                "- ⚠️ N2（行自助，无 FPC 侧）p<0.025 但 N1 未过 ⇒ **零分布校准敏感**，"
                "按预注册第三节 ⛔ **不作为通过依据**；仅登记 v4 候选"
                "（窗口化基线设计以结构性消除 FPC 失配）。",
            ]
        else:
            lines += [
                "- N2（行自助）同样未过 ⇒ 双零分布一致，无零分布校准敏感性。",
            ]
        lines += [
            "- 按预注册第四节：**惯性假设线就此封存，不再 v4**（除非未来出现新数据）；",
            "- ⛔ 不得表述为「惯性无效/取向不存在」——只陈述证据状态，"
            "并连同「效应 / MDE」一起阅读。",
        ]
    lines += [
        "",
        "### 纪律核对",
        "",
        "- [x] W/基线/α/零分布/样本定义运行前冻结，未事后调参",
        "- [x] 单一主终点；次要指标（Δ_rank、逐段方向）不参与判定",
        "- [x] 双零分布并列报告，判定以保守者（N1 置换）为准",
        "- [x] 结论只用证据型措辞",
        "",
        f"- 机器可读产物：{jpath.name}",
    ]
    with PREREG.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    logger.info(
        "[P1-V3] 主终点 Δ_cov=%+.5f p_N1=%.4f p_N2=%.4f MDE=%.5f ratio=%.2f → %s",
        obs_cov, p1, p2, mde1, obs_cov / mde1, verdict,
    )
    print(f"Δ_cov={obs_cov:+.5f} p_N1={p1:.4f} p_N2={p2:.4f} "
          f"MDE={mde1:.5f} ratio={obs_cov / mde1:.2f} → {verdict}")
    print("folds: " + " ".join(f"{v:+.4f}" for v in folds))
    return 0


if __name__ == "__main__":
    sys.exit(main())
