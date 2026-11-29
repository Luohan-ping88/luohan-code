# -*- coding: utf-8 -*-
"""P1 预注册 v4 · 多尺度对称辩断（惯性信号有无的终局裁决）

预注册文件：deliverables/engineering-assurance/p1-prereg-v4-multiscale-2026-10-01.md
尺度族 {500,300,200,100,50,30,20,10}、max-T 族校正、双零分布以保守者为准；
假设/参数/判据已在运行前冻结，本脚本只负责执行。

主统计量：Z = max_s z_s，z_s = (Δ_sym,s − 置换零均值_s)/置换零SD_s。
判据：Z > 0 且 p_maxT(N1) < 0.0125。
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
PREREG = OUT_DIR / "p1-prereg-v4-multiscale-2026-10-01.md"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.utils.logger import get_logger as _get_logger  # noqa: E402

logger = _get_logger("scripts.p1_prereg_v4_multiscale_symmetric")

# ── 冻结参数（与预注册 v4 一致，不得在本轮修改）────────────
NDIGIT = 10
NPOS = 5
TOPK = 8
SCALES = (500, 300, 200, 100, 50, 30, 20, 10)
N_MIN = 500
K_FOLDS = 7
FOLD_LEN = 1000
PERMS = 200
BOOTS = 200
ALPHA = 0.0125
SEED = 20261001
ANCHOR_S = 100  # 段描述锚尺度（= v3 尺度，仅对照）

T_EVAL_MIN = N_MIN + 1  # 覆盖最大尺度 s=500 的窗口要求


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
    """返回 (D, DR)。

    D  形状 (T, NPOS, NSCALE)：Δ_sym = hit_hot − hit_cold（同窗对称覆盖差）
    DR 形状 (T, NPOS, NSCALE)：rank_cold − rank_hot（真实数字在 cold/hot 降序中的位次差）
    t < T_EVAL_MIN 处为 nan。
    """
    T = Y.shape[0]
    t = np.arange(T)
    valid = t >= T_EVAL_MIN
    ns = len(SCALES)
    D = np.full((T, NPOS, ns), np.nan)
    DR = np.full((T, NPOS, ns), np.nan)
    for p in range(NPOS):
        yv = Y[:, p]
        oh = np.zeros((T, NDIGIT))
        oh[t, yv] = 1.0
        C = np.vstack([np.zeros((1, NDIGIT)), np.cumsum(oh, axis=0)[:-1]])
        for si, s in enumerate(SCALES):
            win = C - C[np.maximum(t - s, 0)]  # 最近 s 期计数
            ord_hot = np.argsort(-win, axis=1)  # 并列按数字序号破缺
            ord_cold = np.argsort(win, axis=1)
            hit_hot = (ord_hot[:, :TOPK] == yv[:, None]).any(axis=1).astype(np.float64)
            hit_cold = (ord_cold[:, :TOPK] == yv[:, None]).any(axis=1).astype(np.float64)
            D[:, p, si] = np.where(valid, hit_hot - hit_cold, np.nan)
            rank_hot = (ord_hot == yv[:, None]).argmax(axis=1).astype(np.float64)
            rank_cold = (ord_cold == yv[:, None]).argmax(axis=1).astype(np.float64)
            DR[:, p, si] = np.where(valid, rank_cold - rank_hot, np.nan)
    return D, DR


def fold_means(d2d: np.ndarray) -> list[float]:
    """d2d: (T, NPOS) 单尺度差阵列 → 7 段均值"""
    T = d2d.shape[0]
    out = []
    for k in range(K_FOLDS):
        st = T - FOLD_LEN * (K_FOLDS - k)
        out.append(float(np.nanmean(d2d[st:st + FOLD_LEN])))
    return out


def main() -> int:
    periods, digits = load_history()
    T = digits.shape[0]
    ns = len(SCALES)
    logger.info(
        "[P1-V4] 冻结参数 scales=%s PERMS=%d BOOTS=%d alpha=%.4f records=%d",
        list(SCALES), PERMS, BOOTS, ALPHA, T,
    )

    D_obs, DR_obs = compute(digits)
    obs = np.array([float(np.nanmean(D_obs[:, :, si])) for si in range(ns)])
    obs_rank = np.array([float(np.nanmean(DR_obs[:, :, si])) for si in range(ns)])
    n_obs = int(np.sum(~np.isnan(D_obs[:, 0, 0])))
    folds_anchor = fold_means(D_obs[:, :, SCALES.index(ANCHOR_S)])
    logger.info(
        "[P1-V4] 观测 Δ_sym=%s n=%d 锚段(100)=%s",
        ["%+.5f" % v for v in obs], n_obs, ["%+.4f" % v for v in folds_anchor],
    )

    # N1 置换 / N2 行自助；同一随机序列跨尺度成对（保留跨尺度相关 ⇒ max-T 正确）
    rng1 = np.random.default_rng(SEED + 1)
    rng2 = np.random.default_rng(SEED + 2)
    n1 = np.empty((PERMS, ns))
    n2 = np.empty((BOOTS, ns))
    nr1 = np.empty((PERMS, ns))
    nr2 = np.empty((BOOTS, ns))
    for i in range(PERMS):
        d1, r1 = compute(digits[rng1.permutation(T)])
        n1[i] = [np.nanmean(d1[:, :, si]) for si in range(ns)]
        nr1[i] = [np.nanmean(r1[:, :, si]) for si in range(ns)]
        d2, r2 = compute(digits[rng2.integers(0, T, size=T)])
        n2[i] = [np.nanmean(d2[:, :, si]) for si in range(ns)]
        nr2[i] = [np.nanmean(r2[:, :, si]) for si in range(ns)]

    mu1 = n1.mean(axis=0)
    sd1 = n1.std(axis=0, ddof=1)
    mu2 = n2.mean(axis=0)
    sd2 = n2.std(axis=0, ddof=1)
    z_obs = (obs - mu1) / sd1
    Z_obs = float(z_obs.max())
    # max-T 零分布（用同一批置换的自标准化 z）
    z_perm = (n1 - mu1) / sd1
    z_boot = (n2 - mu2) / sd2
    max_perm = z_perm.max(axis=1)
    max_boot = z_boot.max(axis=1)
    p_maxT_n1 = float(((max_perm >= Z_obs).sum() + 1) / (PERMS + 1))
    p_maxT_n2 = float(((max_boot >= Z_obs).sum() + 1) / (BOOTS + 1))
    p_unadj = [
        float(((n1[:, si] >= obs[si]).sum() + 1) / (PERMS + 1)) for si in range(ns)
    ]

    # 次要：rank 的锚尺度单侧 p（仅描述）
    si_a = SCALES.index(ANCHOR_S)
    p_rank_anchor = float(((nr1[:, si_a] >= obs_rank[si_a]).sum() + 1) / (PERMS + 1))

    passed = bool(Z_obs > 0 and p_maxT_n1 < ALPHA)
    n2_only = bool(not passed and p_maxT_n2 < ALPHA and Z_obs > 0)
    verdict = "PASS（显出排序信号的证据）" if passed else "FAIL（未显出排序信号的证据）"

    mde1 = 2.80 * sd1
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "prereg_file": PREREG.name,
        "frozen_params": {
            "scales": list(SCALES), "perms": PERMS, "boots": BOOTS,
            "alpha": ALPHA, "seed": SEED, "topk": TOPK, "t_eval_min": T_EVAL_MIN,
        },
        "n_obs_period_position": n_obs,
        "per_scale": [
            {
                "s": int(s),
                "delta_sym": float(obs[si]),
                "null1_mean": float(mu1[si]), "null1_sd": float(sd1[si]),
                "z": float(z_obs[si]), "p_unadj": p_unadj[si],
                "mde1": float(mde1[si]), "ratio": float(obs[si] / mde1[si]) if mde1[si] else None,
                "delta_rank": float(obs_rank[si]),
                "null2_mean": float(mu2[si]), "null2_sd": float(sd2[si]),
            }
            for si, s in enumerate(SCALES)
        ],
        "primary": {"stat": "max_T", "Z": Z_obs, "p_maxT_N1": p_maxT_n1,
                    "p_maxT_N2": p_maxT_n2, "alpha": ALPHA, "passed": passed},
        "anchor_folds_s100": folds_anchor,
        "secondary": {"delta_rank_s100": float(obs_rank[si_a]),
                      "p_one_sided_N1": p_rank_anchor},
        "n2_only_sensitive": n2_only,
        "verdict": verdict,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    jpath = OUT_DIR / "p1-prereg-v4-multiscale-2026-10-01.json"
    jpath.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "",
        "## 七、结果（已执行，单一主终点 max-T）",
        "",
        f"- 执行时间：{payload['generated_at']}",
        f"- 样本量：{n_obs} 期 × 5 位 = {n_obs * NPOS}（t ≥ {T_EVAL_MIN}，各尺度共用）",
        "",
        "| s | Δ_sym | 置换零均值±SD | z_s | p(未校正) | MDE(N1) | 效应/MDE | Δ_rank |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for si, s in enumerate(SCALES):
        e = payload["per_scale"][si]
        lines.append(
            f"| {s} | {e['delta_sym']:+.5f} | {e['null1_mean']:+.5f}±{e['null1_sd']:.5f} | "
            f"{e['z']:+.2f} | {e['p_unadj']:.4f} | {e['mde1']:.5f} | {e['ratio']:.2f} | "
            f"{e['delta_rank']:+.4f} |"
        )
    lines += [
        "",
        f"### 主终点（max-T，已族校正）",
        "",
        f"- **Z = {Z_obs:+.3f}**（z 最大尺度 = {SCALES[int(np.argmax(z_obs))]}）",
        f"- **p_maxT(N1 置换) = {p_maxT_n1:.4f}**　p_maxT(N2 行自助) = {p_maxT_n2:.4f}",
        f"- α = {ALPHA}　⇒ **{'PASS' if passed else 'FAIL'}**",
        "",
        f"### 锚尺度 s=100 逐段（仅与 v3 对照，不作判定）",
        "",
        "| 段 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 正向段数 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        "| Δ_sym | " + " | ".join(f"{v:+.4f}" for v in folds_anchor)
        + f" | {sum(1 for v in folds_anchor if v > 0)}/{K_FOLDS} |",
        "",
        f"- Δ_rank(s=100) = {obs_rank[si_a]:+.4f}（置换单侧 p={p_rank_anchor:.4f}，仅描述）",
        "",
        f"### 判定：**{verdict}**",
        "",
    ]
    if passed:
        lines += [
            "- 多尺度对称辩断下**显出**「近期计数排序信号」的证据（max-T 已族校正）。",
            "- 仅作为 **P1 主体 Δ-head 的特征选择依据**；⛔ 不产生可部署规则、不写回生产。",
        ]
    else:
        lines += [
            "- 多尺度对称辩断下**未显出**排序信号证据；按预注册第四节：**取向-规则对照线终局封存**。",
        ]
        if n2_only:
            lines += [
                "- ⚠️ 仅 N2 过门 ⇒ 零分布校准敏感，⛔ 不作为通过依据。",
            ]
        lines += [
            "- ⛔ 不得表述为「惯性无效/取向不存在」；唯一后续路径 = P1 主体 Δ-head"
            "（取向统计量作特征交给模型学权重）。",
        ]
    lines += [
        "",
        "### 纪律核对",
        "",
        "- [x] 尺度族/α/零分布/样本定义运行前冻结，未事后调参",
        "- [x] 主判定只用 max-T 零分布；逐尺度 z 仅作剖面描述（max 纪律）",
        "- [x] 双零分布并列，以保守者（N1 置换）为准",
        "- [x] 结论只用证据型措辞",
        "",
        f"- 机器可读产物：{jpath.name}",
    ]
    with PREREG.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    logger.info(
        "[P1-V4] 主终点 Z=%+.3f p_maxT_N1=%.4f p_maxT_N2=%.4f → %s",
        Z_obs, p_maxT_n1, p_maxT_n2, verdict,
    )
    print(f"Z={Z_obs:+.3f} p_maxT_N1={p_maxT_n1:.4f} p_maxT_N2={p_maxT_n2:.4f} → {verdict}")
    print("z_s: " + " ".join(f"{s}:{z:+.2f}" for s, z in zip(SCALES, z_obs)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
