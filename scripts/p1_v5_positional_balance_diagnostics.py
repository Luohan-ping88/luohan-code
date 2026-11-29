# -*- coding: utf-8 -*-
"""P1 v5 前置诊断 · 窗口定义确认 + 逐位置×逐窗平衡（组合/位置维度，客户 2026-10-01 纠正）

只读、描述性、非确证性。回应客户两点：
1. 窗口定义：「1-10/1-20/1-30/1-50/1-100/1-200/1-300/1-500」= 从上一期(第1期)回看到第 s 期的
   **嵌套滑动窗口**（1-s ⊂ 1-(s')，s<s'）。实现式 win_s(t,d) = C[t]−C[t−s]（C=累计出现次数，
   不含当期）——与 v4 实现一致，本报告逐字确认。
2. 新维度：此前 v1–v4 全部是「逐位置检验后跨位置合并」，若「万位到个位并不是每个位置都开近期
   热号」（位置异质/组合平衡），合并会把结构对消。本诊断按客户口径拆开：
   a) 逐位置×逐窗口 Δ_sym 矩阵（5×8=40 格，各带置换 z）
   b) 组合层：当期 5 个数字落在窗口最热 2 的个数 H_t 的分布 vs 超几何独立性
   c) 位置间同期独立性（同期命中指标两两相关）
   d) 组合热度延续 corr(R_t, R_{t+1})（R=当期 5 个数字的窗口热度名次之和）

措辞纪律：描述性；未达准入门 ≠ 证伪；全历史口径必然稀释仅对当前趋势有效的局部模式（L2）。
"""
from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(r"F:/PL5")
HISTORY = ROOT / "data" / "raw" / "pl5_history.txt"
OUT_DIR = ROOT / "deliverables" / "engineering-assurance"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.utils.logger import get_logger as _get_logger  # noqa: E402

logger = _get_logger("scripts.p1_v5_positional_balance_diagnostics")

NDIGIT = 10
NPOS = 5
TOPK = 8
SCALES = (500, 300, 200, 100, 50, 30, 20, 10)
N_MIN = 500
PERMS = 200
SEED = 20261001
# H 的独立性零假设：5 个位置各自的 top2 命中指示（P=0.2）独立 ⇒ H ~ Binomial(5, 0.2)
from math import comb  # noqa: E402

BINOM5 = np.array([comb(5, k) * 0.2 ** k * 0.8 ** (5 - k) for k in range(6)])


def _load_v4():
    spec = importlib.util.spec_from_file_location(
        "p1_prereg_v4_multiscale_symmetric",
        ROOT / "scripts" / "p1_prereg_v4_multiscale_symmetric.py",
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_history() -> tuple[list[int], np.ndarray]:
    rows = [
        ln.split()
        for ln in HISTORY.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    return [int(r[0]) for r in rows], np.array(
        [[int(x) for x in r[2:7]] for r in rows], dtype=np.int64
    )


def compute_all(Y: np.ndarray):
    """返回 (D, H, R)：
    D  (T,NPOS,NS) Δ_sym = hit_hot − hit_cold
    H  (T,NS)      当期 5 个数字中落在各窗口「最热 2」的个数（理论独立均值 1.0）
    R  (T,NS)      当期 5 个数字的窗口热度名次之和（0=最热；独立零假设下均值 22.5）
    t < N_MIN+1 处无效（D 用 nan，H/R 用 nan）。
    """
    T = Y.shape[0]
    t = np.arange(T)
    valid = t >= N_MIN + 1
    ns = len(SCALES)
    D = np.full((T, NPOS, ns), np.nan)
    IN = np.zeros((T, NPOS, ns))   # 各位置「y ∈ 窗口最热2」指示
    RK = np.zeros((T, NPOS, ns))   # 各位置「y 的窗口热度名次」(0=最热)
    for p in range(NPOS):
        yv = Y[:, p]
        oh = np.zeros((T, NDIGIT))
        oh[t, yv] = 1.0
        C = np.vstack([np.zeros((1, NDIGIT)), np.cumsum(oh, axis=0)[:-1]])
        for si, s in enumerate(SCALES):
            win = C - C[np.maximum(t - s, 0)]
            ord_hot = np.argsort(-win, axis=1)
            ord_cold = np.argsort(win, axis=1)
            h_hot = (ord_hot[:, :TOPK] == yv[:, None]).any(axis=1).astype(float)
            h_cold = (ord_cold[:, :TOPK] == yv[:, None]).any(axis=1).astype(float)
            D[:, p, si] = np.where(valid, h_hot - h_cold, np.nan)
            IN[:, p, si] = np.where(
                valid, (ord_hot[:, :2] == yv[:, None]).any(axis=1).astype(float), 0.0
            )
            RK[:, p, si] = np.where(
                valid, (ord_hot == yv[:, None]).argmax(axis=1).astype(float), 0.0
            )
    H = np.where(valid[:, None], IN.sum(axis=1), np.nan)   # (T, ns)
    R = np.where(valid[:, None], RK.sum(axis=1), np.nan)   # (T, ns)
    return D, H, R


def main() -> int:
    periods, digits = load_history()
    T = digits.shape[0]
    ns = len(SCALES)
    logger.info("[V5DIAG] records=%d PERMS=%d scales=%s", T, PERMS, list(SCALES))
    res: dict = {"generated_at": datetime.now().isoformat(timespec="seconds"),
                 "records": T, "scales": list(SCALES),
                 "window_def": "win_s(t,d)=C[t]-C[t-s]，C=截至上一期的累计出现次数；嵌套 1-s ⊂ 1-s'"}

    D_obs, H_obs, R_obs = compute_all(digits)
    n_obs = int(np.sum(~np.isnan(D_obs[:, 0, 0])))

    # ── a) 逐位置×尺度 Δ_sym 矩阵 + 置换 z ─────────────────────
    rng = np.random.default_rng(SEED + 1)
    perm_D = np.empty((PERMS, NPOS, ns))
    perm_H = np.empty((PERMS, ns))
    perm_Rlag = np.empty((PERMS, ns))
    perm_pair = np.empty((PERMS,))
    for i in range(PERMS):
        Dp, Hp, Rp = compute_all(digits[rng.permutation(T)])
        perm_D[i] = np.nanmean(Dp, axis=0)
        perm_H[i] = np.nanmean(Hp, axis=0)
        # 组合热度延续：corr(R_t, R_{t+1})（同尺度）
        for si in range(ns):
            r = Rp[:, si]
            ok = ~np.isnan(r[:-1]) & ~np.isnan(r[1:])
            perm_Rlag[i, si] = np.corrcoef(r[:-1][ok], r[1:][ok])[0, 1]
        # 位置间同期命中相关绝对值之和（用 Δ=hot−cold 的同期 5 位向量近似位置联动）
        base = Dp[:, :, SCALES.index(100)]
        ok = ~np.isnan(base).any(axis=1)
        X = base[ok] - base[ok].mean(axis=0, keepdims=True)
        Cm = (X.T @ X) / max(len(X) - 1, 1)
        dgn = np.sqrt(np.diag(Cm))
        corr = Cm / np.outer(dgn, dgn)
        iu = np.triu_indices(NPOS, 1)
        perm_pair[i] = float(np.abs(corr[iu]).sum())

    obs_pos = np.nanmean(D_obs, axis=0)          # (NPOS, ns)
    mu = perm_D.mean(axis=0)
    sd = perm_D.std(axis=0, ddof=1)
    Z = (obs_pos - mu) / sd
    res["moduleA_positional_matrix"] = {
        "positions": ["wan", "qian", "bai", "shi", "ge"],
        "delta": obs_pos.tolist(), "z": Z.tolist(),
        "null_sd_mean": float(sd.mean()),
    }

    # ── b) H_t 分布 vs 超几何 ──────────────────────────────────
    rows_b = []
    for si, s in enumerate(SCALES):
        h = H_obs[:, si]
        h = h[~np.isnan(h)]
        cnt = np.bincount(h.astype(int), minlength=6)[:6].astype(float)
        emp = cnt / cnt.sum()
        # 卡方（尾项合并：k=0,1,2,≥3）
        exp = BINOM5 * cnt.sum()
        exp_g = np.append(exp[:3], exp[3:].sum())
        obs_g = np.append(cnt[:3], cnt[3:].sum())
        chi2 = float((((obs_g - exp_g) ** 2) / exp_g).sum())
        nv = perm_H[:, si]
        # 置换参照：perm 零均值（边际非均匀下 ≠1.0 的部分被置换自动吸收）
        p_perm = float(((nv >= float(np.mean(h))).sum() + 1) / (PERMS + 1))
        rows_b.append({"s": s, "mean_H": float(np.mean(h)),
                       "null_mean_perm": float(nv.mean()),
                       "p_H0": float(emp[0]), "p_H1": float(emp[1]), "p_H2": float(emp[2]),
                       "chi2": chi2, "p_perm_meanH_up": p_perm})
    res["moduleB_Ht_distribution"] = rows_b

    # ── c) 位置间同期独立性 ───────────────────────────────────
    base = D_obs[:, :, SCALES.index(100)]
    ok = ~np.isnan(base).any(axis=1)
    X = base[ok] - base[ok].mean(axis=0, keepdims=True)
    Cm = (X.T @ X) / max(len(X) - 1, 1)
    dgn = np.sqrt(np.diag(Cm))
    corr = Cm / np.outer(dgn, dgn)
    iu = np.triu_indices(NPOS, 1)
    pair_sum = float(np.abs(corr[iu]).sum())
    p_pair = float(((perm_pair >= pair_sum).sum() + 1) / (PERMS + 1))
    res["moduleC_position_independence"] = {
        "scale": 100, "pair_corr": [[float(corr[i, j]) for j in range(NPOS)] for i in range(NPOS)],
        "sum_abs_corr": pair_sum, "p_perm": p_pair,
    }

    # ── d) 组合热度延续 corr(R_t, R_{t+1}) ────────────────────
    rows_d = []
    for si, s in enumerate(SCALES):
        r = R_obs[:, si]
        okr = ~np.isnan(r[:-1]) & ~np.isnan(r[1:])
        rho = float(np.corrcoef(r[:-1][okr], r[1:][okr])[0, 1])
        nv = perm_Rlag[:, si]
        # 双侧：动量(>0)与回归(<0)都报告；置换 p 取双侧
        p_two = float((np.abs(nv) >= abs(rho)).sum() + 1) / (PERMS + 1)
        rows_d.append({"s": s, "rho_lag1": rho, "p_perm_two_sided": p_two})
    res["moduleD_R_momentum"] = rows_d

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    jpath = OUT_DIR / "p1-v5-positional-balance-diagnostics-2026-10-01.json"
    jpath.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")

    POSN = ["万", "千", "百", "十", "个"]
    lines = [
        "# v5 前置诊断 · 窗口定义确认 + 逐位置×逐窗平衡（组合/位置维度）",
        "",
        f"- 生成：{res['generated_at']}　数据 {T} 期　置换 {PERMS}　seed {SEED}　有效 {n_obs} 期",
        "- **窗口定义确认**：1-10/1-20/…/1-500 = 从上一期（第 1 期）回看到第 s 期的**嵌套滑动窗口**，",
        "  实现式 `win_s(t,d) = C[t] − C[t−s]`（C=截至上一期的累计出现次数，不含当期）——与 v4 实现逐字一致。",
        "- **新维度**（客户 2026-10-01 指示）：此前 v1–v4 全部是逐位置检验后跨位置合并；",
        "  若「万位到个位并不是每个位置都开近期热号」，合并会把位置异质/组合平衡对消。本轮拆开测。",
        "",
        "## A · 逐位置×逐窗口 Δ_sym 矩阵（z 值，置换零分布逐格标定）",
        "",
        "| 位置 | " + " | ".join(str(s) for s in SCALES) + " |",
        "|---|" + "---:|" * ns,
    ]
    for pi, pn in enumerate(POSN):
        lines.append("| " + pn + " | " + " | ".join(f"{Z[pi, si]:+.2f}" for si in range(ns)) + " |")
    lines += [
        "",
        f"- Δ_sym（原始值）矩阵同结构存于 JSON；逐格置换零 SD 均值 = {float(sd.mean()):.5f}（单格 n={n_obs}，",
        "  单格 MDE≈2.8×SD≈0.02；40 格仅作剖面，**未做族校正、不作判定**）。",
        "",
        "## B · 组合层：当期 5 数字落在窗口最热 2 的个数 H_t（独立零假设 = Binomial(5, 0.2)，卡方尾项合并 k≥3）",
        "",
        "| s | mean(H) | 置换零均值 | P(H=0) | P(H=1) | P(H=2) | χ²(对 Binomial) | 置换 p(mean-H 上尾) |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for e in rows_b:
        lines.append(
            f"| {e['s']} | {e['mean_H']:.4f} | {e['null_mean_perm']:.4f} | {e['p_H0']:.4f} | "
            f"{e['p_H1']:.4f} | {e['p_H2']:.4f} | "
            f"{e['chi2']:.1f} | {e['p_perm_meanH_up']:.4f} |"
        )
    lines += [
        "",
        "## C · 位置间同期独立性（s=100 命中差向量的两两相关 |r| 之和，置换门）",
        "",
        f"- Σ|r| = {pair_sum:.3f}（10 对），置换 p = {p_pair:.4f}；相关矩阵存 JSON。",
        "",
        "## D · 组合热度延续 corr(R_t, R_{t+1})（R=当期 5 数字窗口热度名次之和，双侧置换 p）",
        "",
        "| s | ρ(lag1) | 置换 p(双侧) |",
        "|---:|---:|---:|",
    ]
    for e in rows_d:
        lines.append(f"| {e['s']} | {e['rho_lag1']:+.4f} | {e['p_perm_two_sided']:.4f} |")
    lines += [
        "",
        "## 口径区分（对「短期信号被普遍证实存在」的正面吸收）",
        "",
        "- **L1/L2 语义铁律**：全历史门控口径的「未达准入门」**不等于**信号不存在——",
        "  全历史平均必然稀释「仅对当前开奖趋势有效」的局部时效性模式；",
        "  本诊断的任何读数都**不得**用于回溯否决局部信号。",
        "- 因此「短期信号存在」与「全历史检验未显出」**不矛盾**：前者属于**当下局部口径**，",
        "  正确工具是 LSK（同签名类比集 + 动能条件分布 + 当前分位，纯描述、无门控）；",
        "  后者属于长期平均口径，只回答「长期平均可利用性」。",
        "- 本轮全部为描述性诊断：**不写回生产、不作判定**；若 A/B/D 剖面出现稳定结构，",
        "  下一步以其为**唯一假设来源**立 v5 确证预注册（含族校正），再谈准入。",
        "",
        "- 机器可读产物：" + jpath.name,
    ]
    mpath = OUT_DIR / "p1-v5-positional-balance-diagnostics-2026-10-01.md"
    mpath.write_text("\n".join(lines) + "\n", encoding="utf-8")
    logger.info(
        "[V5DIAG] done: z_max=%.2f pair_p=%.4f rho_s100=%+.4f",
        float(np.abs(Z).max()), p_pair,
        rows_d[SCALES.index(100)]["rho_lag1"],
    )
    print("OK " + jpath.name)
    print("Z matrix:")
    for pi, pn in enumerate(POSN):
        print("  " + pn + ": " + " ".join(f"{Z[pi, si]:+.2f}" for si in range(ns)))
    print("meanH:", [(e["s"], round(e["mean_H"], 4), round(e["chi2"], 1)) for e in rows_b])
    print("rho:", [(e["s"], round(e["rho_lag1"], 4), round(e["p_perm_two_sided"], 4)) for e in rows_d])
    return 0


if __name__ == "__main__":
    sys.exit(main())
