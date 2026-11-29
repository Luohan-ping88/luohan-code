# -*- coding: utf-8 -*-
"""P0 · 条件 vs 无条件 log-lift 基线扫描（范式升级前置）

目的：回答「在排除边际频率之后，历史状态是否携带关于下一期的条件信息」，
为 P1（Δ-head / 目标可辨识化）提供立项依据。

方法学纪律（与项目铁律一致）：
  * 状态只依赖 t 之前的观测 —— 满足无前缀不变性（无前视偏差）；
  * **双报**：表观（全样本拟合）+ 样本外（扩展窗 walk-forward），以样本外为准；
  * 零分布用**置换标定**（打乱期序 = 保留边际与跨位结构、摧毁时序依赖），
    不做参数化假设；
  * 族内多重比较 Bonferroni：alpha_family = 0.05 / K；
  * MDE 表显式声明「不可检出区」。

输出：JSON + Markdown（只写 deliverables/，不碰任何生产文件）。
"""
from __future__ import annotations

import argparse
import json
import math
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

logger = _get_logger("scripts.p0_loglift_scan")  # PL5 命名空间 → INFO 可落盘 system.log

NDIGIT = 10
NPOS = 5


# ── 数据 ────────────────────────────────────────────────
def load_history() -> tuple[list[int], np.ndarray]:
    rows = [
        ln.split()
        for ln in HISTORY.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    periods = [int(r[0]) for r in rows]
    digits = np.array([[int(x) for x in r[2:7]] for r in rows], dtype=np.int64)
    return periods, digits


# ── 状态族（全部因果：只依赖 t 之前的观测）────────────────
def _prev_mean(Y: np.ndarray, win: int) -> np.ndarray:
    """前 win 期均值（不含当期，无前视）。cs[i] = sum(Y[:i])。"""
    T = Y.shape[0]
    cs = np.vstack([np.zeros((1, NPOS)), np.cumsum(Y, axis=0)])
    t = np.arange(T)
    lo = np.clip(t - win, 0, None)
    sums = cs[t] - cs[lo]
    cnt = np.clip(t, 0, win)  # t<win 时只有 t 个样本
    with np.errstate(invalid="ignore", divide="ignore"):
        m = np.where(cnt[:, None] > 0, sums / np.maximum(cnt, 1)[:, None], np.nan)
    return m


FAMILIES: dict[str, tuple[int, str]] = {
    "prev_digit": (NDIGIT, "上期同位数字"),
    "prev_half": (2, "上期同位数字的大小半区"),
    "skew20": (3, "前 20 期同位均值的偏移方向"),
    "parity_prev": (2, "上期同位数字的奇偶"),
    "cross_repeat_prev": (2, "上期是否出现跨位重复数字"),
    "streak_prev": (2, "同位是否连续两期相同"),
}


def compute_states(name: str, Y: np.ndarray) -> np.ndarray:
    """返回形状 (T, NPOS) 的状态索引数组（因果）。"""
    T = Y.shape[0]
    if name == "prev_digit":
        S = np.vstack([np.zeros((1, NPOS), dtype=np.int64), Y[:-1]])
        return S
    if name == "prev_half":
        prev = np.vstack([np.zeros((1, NPOS), dtype=np.int64), Y[:-1]])
        return (prev >= 5).astype(np.int64)
    if name == "skew20":
        m = _prev_mean(Y, 20)
        S = np.full((T, NPOS), 0, dtype=np.int64)
        S[m > 4.7] = 2
        S[(m >= 4.3) & (m <= 4.7)] = 1
        return S
    if name == "parity_prev":
        prev = np.vstack([np.zeros((1, NPOS), dtype=np.int64), Y[:-1]])
        return (prev % 2).astype(np.int64)
    if name == "cross_repeat_prev":
        prev = np.vstack([np.zeros((1, NPOS), dtype=np.int64), Y[:-1]])
        has_dup = np.array(
            [1 if len(set(row.tolist())) < NPOS else 0 for row in prev]
        )
        return np.repeat(has_dup.reshape(-1, 1), NPOS, axis=1).astype(np.int64)
    if name == "streak_prev":
        S = np.zeros((T, NPOS), dtype=np.int64)
        if T >= 3:
            eq = (Y[1:-1] == Y[:-2]).astype(np.int64)
            S[2:] = eq
        return S
    raise ValueError(f"unknown family: {name}")


# ── 核心统计 ─────────────────────────────────────────────
def _loglift(S: np.ndarray, Yv: np.ndarray, n_states: int, m: float, n_min: int,
             baseline: str = "expanding", roll_win: int = 1000):
    """返回 (oos_ll, apparent_ll)：逐期 log-lift 数组（长度 T），未评估位置为 nan。

    baseline:
      expanding —— 条件分布与边际均用 t 之前的**全部**历史估计（P0 主口径）
      rolling   —— 两者均只用 t 之前最近 roll_win 期估计（平稳估计器，P1 对照）
    """
    T = Yv.shape[0]
    oh = np.zeros((T, n_states, NDIGIT), dtype=np.float32)
    np_idx = np.arange(T)
    oh[np_idx, S, Yv] = 1.0
    cum = np.cumsum(oh, axis=0)                       # cum[t] 含 t
    counts_before = np.vstack([np.zeros((1, n_states, NDIGIT), dtype=np.float32), cum[:-1]])
    bcum = np.cumsum(oh.sum(axis=1), axis=0)          # (T,10)
    b_before = np.vstack([np.zeros((1, NDIGIT), dtype=np.float32), bcum[:-1]])

    if baseline == "rolling":
        idx = np.maximum(np.arange(T) - roll_win, 0)
        counts_before = counts_before - counts_before[idx]
        b_before = b_before - b_before[idx]

    row = counts_before[np_idx, S]                    # (T,10)
    tot = row.sum(axis=1)                             # (T,)
    btot = np.maximum(counts_before.sum(axis=(1, 2)), 1.0)
    base = b_before / btot[:, None]                   # (T,10)
    p_cond = (row + m * base) / (tot + m)[:, None]
    p_cond = np.maximum(p_cond, 1e-12)

    # 样本外
    ll_oos = np.log(p_cond[np_idx, Yv]) - np.log(np.maximum(base[np_idx, Yv], 1e-12))
    ll_oos = np.where(np.arange(T) >= n_min, ll_oos, np.nan)

    # 表观（全样本拟合后回测同一批数据）
    full_row = cum[T - 1][S]
    full_tot = full_row.sum(axis=1)
    full_base = bcum[T - 1] / max(T, 1)
    p_app = (full_row + m * full_base) / (full_tot + m)[:, None]
    p_app = np.maximum(p_app, 1e-12)
    ll_app = np.log(p_app[np_idx, Yv]) - np.log(np.maximum(full_base[Yv], 1e-12))
    ll_app = np.where(np.arange(T) >= n_min, ll_app, np.nan)
    return ll_oos.astype(np.float64), ll_app.astype(np.float64)


def scan_series(Y: np.ndarray, families: list[str], m: float, n_min: int,
                baseline: str = "expanding", roll_win: int = 1000) -> dict:
    """对一条序列计算每个族的统计量。"""
    out = {}
    for fam in families:
        n_states = FAMILIES[fam][0]
        S = compute_states(fam, Y)
        per_pos_oos, per_pos_app = [], []
        for p in range(NPOS):
            o, a = _loglift(
                S[:, p], Y[:, p], n_states, m, n_min,
                baseline=baseline, roll_win=roll_win,
            )
            per_pos_oos.append(np.nanmean(o))
            per_pos_app.append(np.nanmean(a))
        out[fam] = {
            "oos": float(np.mean(per_pos_oos)),
            "apparent": float(np.mean(per_pos_app)),
            "per_position_oos": [float(x) for x in per_pos_oos],
        }
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--perms", type=int, default=200)
    ap.add_argument("--m", type=float, default=5.0, help="shrinkage pseudo-count")
    ap.add_argument("--n-min", type=int, default=500, help="扩展窗最小训练样本")
    ap.add_argument("--seed", type=int, default=20261001)
    ap.add_argument("--baseline", choices=("expanding", "rolling"), default="expanding",
                    help="基线估计器：扩展窗 or 滚动窗（P1 对照实验）")
    ap.add_argument("--roll-win", type=int, default=1000)
    ap.add_argument("--no-null", action="store_true",
                    help="只算观察值、跳过置换（用于参数扫描，秒级）")
    ap.add_argument("--sweep-out", type=str, default="",
                    help="扫描模式下把单行结果追加到该 CSV")
    args = ap.parse_args()

    periods, digits = load_history()
    T = digits.shape[0]
    logger.info(
        "[P0] 开始 log-lift 扫描 records=%d perms=%d m=%s n_min=%d",
        T, args.perms, args.m, args.n_min,
    )

    families = list(FAMILIES.keys())
    K = len(families)
    obs = scan_series(
        digits, families, args.m, args.n_min, baseline=args.baseline, roll_win=args.roll_win
    )

    if args.no_null:
        # 扫描模式：只输出观察值，不标定零分布（秒级）
        import csv

        line = f"{args.baseline},{args.roll_win},{args.m}"
        for fam in families:
            line += f",{obs[fam]['oos']:+.6f}"
        print("SCAN " + line)
        if args.sweep_out:
            p = Path(args.sweep_out)
            new = not p.exists()
            with p.open("a", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                if new:
                    w.writerow(["baseline", "roll_win", "m"] + families)
                w.writerow(
                    [args.baseline, args.roll_win, args.m]
                    + [f"{obs[fam]['oos']:+.6f}" for fam in families]
                )
        logger.info("[P0] 扫描模式完成（无零分布） baseline=%s win=%s m=%s",
                    args.baseline, args.roll_win, args.m)
        return 0

    # 置换零分布（打乱期序：保留边际与跨位联合，摧毁时序依赖）
    rng = np.random.default_rng(args.seed)
    null_vals: dict[str, list[float]] = {f: [] for f in families}
    for _r in range(args.perms):
        perm = rng.permutation(T)
        res = scan_series(
            digits[perm], families, args.m, args.n_min,
            baseline=args.baseline, roll_win=args.roll_win,
        )
        for f in families:
            null_vals[f].append(res[f]["oos"])

    alpha_family = 0.05 / K
    rows = []
    for fam in families:
        nv = np.array(null_vals[fam], dtype=np.float64)
        sd = float(nv.std(ddof=1))
        o = obs[fam]["oos"]
        z = (o - float(nv.mean())) / sd if sd > 0 else float("nan")
        pct = float((nv < o).mean())
        # 双侧经验 p（置换）
        p_two = float(min(1.0, 2 * min(pct, 1 - pct)))
        # 单侧 p：「观察值是否优于零假设」——这才是「可利用与否」关心的方向
        p_one = float(((nv >= o).sum() + 1) / (len(nv) + 1))
        rows.append(
            {
                "family": fam,
                "desc": FAMILIES[fam][1],
                "n_states": FAMILIES[fam][0],
                "oos_loglift": o,
                "apparent_loglift": obs[fam]["apparent"],
                "optimism": obs[fam]["apparent"] - o,
                "null_mean": float(nv.mean()),
                "null_sd": sd,
                "z": z,
                "p_two_sided_perm": p_two,
                "p_one_sided_better": p_one,
                "better_than_zero": bool(o > 0),
                "below_gate": bool(p_one >= alpha_family),
                "per_position_oos": obs[fam]["per_position_oos"],
            }
        )

    n_eval = T - args.n_min
    mde_rows = []
    for fam in families:
        nv = np.array(null_vals[fam], dtype=np.float64)
        sd_full = float(nv.std(ddof=1))
        r = {"family": fam}
        for n in (500, 1000, 2000, 4000, n_eval):
            sd_n = sd_full * math.sqrt(n_eval / n)
            r[f"N={n}"] = 2.80 * sd_n
        mde_rows.append(r)

    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "records": T,
        "periods": {"first": periods[0], "last": periods[-1]},
        "params": {
            "perms": args.perms,
            "m": args.m,
            "n_min": args.n_min,
            "seed": args.seed,
            "baseline": args.baseline,
            "roll_win": args.roll_win if args.baseline == "rolling" else None,
        },
        "eval_window": {
            "n_eval_per_position": n_eval,
            "note": "walk-forward（估计器由 --baseline 决定：expanding=全部历史 / rolling=最近窗口）",
        },
        "n_families": K,
        "alpha_family_bonferroni": alpha_family,
        "families": rows,
        "mde_nats_per_period_per_position": mde_rows,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    suffix = f"m{int(args.m)}_{args.baseline}"
    if args.baseline == "rolling":
        suffix += f"{args.roll_win}"
    jpath = OUT_DIR / f"p0-loglift-baseline-2026-10-01_{suffix}.json"
    jpath.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("[P0] JSON 已写出 %s", jpath.name)

    lines = [
        "# P0 · 条件 vs 无条件 log-lift 基线扫描",
        "",
        f"- 生成时间：{payload['generated_at']}　数据：{T} 期（{periods[0]}–{periods[-1]}）",
        f"- 参数：置换 R={args.perms}、shrinkage m={args.m}、最小训练窗 n_min={args.n_min}、seed={args.seed}",
        f"- 评估方式：**扩展窗 walk-forward**，每位置评估样本 N={n_eval}",
        f"- 族数 K={K}，Bonferroni α_family={alpha_family:.5f}",
        "",
        "## 一、结果总表（单位：nats / 期 / 位置）",
        "",
        "| 状态族 | 含义 | 状态数 | 样本外 log-lift | 是否优于 0 | 表观 log-lift | 乐观量 | 零假设均值±SD | z | p(双侧) | **p(单侧·优于零假设)** | 判定 |",
        "|---|---|---:|---:|:--:|---:|---:|---:|---:|---:|---:|:--:|",
    ]
    for r in rows:
        judge = "BELOW_GATE（未达门）" if r["below_gate"] else "**拒绝零假设**"
        lines.append(
            f"| `{r['family']}` | {r['desc']} | {r['n_states']} | "
            f"{r['oos_loglift']:+.5f} | {'是' if r['better_than_zero'] else '**否**'} | "
            f"{r['apparent_loglift']:+.5f} | {r['optimism']:+.5f} | "
            f"{r['null_mean']:+.5f}±{r['null_sd']:.5f} | {r['z']:+.2f} | "
            f"{r['p_two_sided_perm']:.3f} | **{r['p_one_sided_better']:.4f}** | {judge} |"
        )
    lines += [
        "",
        "> 「表观」= 全样本拟合后回测自身；「样本外」= walk-forward。**以样本外为准**。",
        "> 「乐观量」= 表观 − 样本外，量化选择/拟合带来的账面幻觉。",
        "> 判定用**单侧 p**（方向 = 观察值优于置换零假设）。双侧 p 只说明「分布不同」，"
        "不代表可利用——样本外为负时的「显著不同」是**有害方向**，不可读作信号。",
        "",
        "## 一·补充 为什么多数族的零假设均值也是负的",
        "",
        "置换数据上同样要估计条件分布，估计噪声本身会产生负的样本外 log-lift"
        "（过拟合代价 > 捕获的信息）。因此**绝对值为负 ≠ 异常**，应与同一零分布比较；",
        "而要与「不用该特征」相比，看的是**是否优于 0**一列。",
        "",
        "## 二、MDE 表（不可检出区声明）",
        "",
        "以族为单位的逐期 log-lift 标准差（由置换零分布实测），MDE = 2.80·σ_N",
        "（α=0.05 双侧、power=80%）。**真效应低于下表数值时，当前样本量无法可靠检出。**",
        "",
        "| 状态族 | N=500 | N=1000 | N=2000 | N=4000 | "
        f"N={n_eval} |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for r in mde_rows:
        lines.append(
            f"| `{r['family']}` | {r['N=500']:.5f} | {r['N=1000']:.5f} | "
            f"{r['N=2000']:.5f} | {r['N=4000']:.5f} | {r[f'N={n_eval}']:.5f} |"
        )
    lines += [
        "",
        "## 三、逐位置样本外 log-lift",
        "",
        "| 状态族 | 万位 | 千位 | 百位 | 十位 | 个位 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        pp = r["per_position_oos"]
        lines.append(
            f"| `{r['family']}` | " + " | ".join(f"{v:+.5f}" for v in pp) + " |"
        )
    lines += [
        "",
        "## 四、口径与局限（务必连同结论一起阅读）",
        "",
        "1. 零分布用**期序置换**标定：保留边际频率与同期跨位联合结构，摧毁时序依赖。",
        "   因此本检验针对的是「**时序条件结构**」，不针对边际非均匀性（后者已被 baseline 吸收）。",
        "2. σ 取自完整评估窗的置换分布，已隐含吸收估计误差的自相关；外推到其他 N 时假设 σ ∝ 1/√N，",
        "   属近似，小 N 一侧偏乐观。",
        "3. 状态族是**人工先验候选**（6 个），不构成对全部可能条件的穷举；未检出 ≠ 不存在。",
        "4. 本扫描**不用于否决任何架构/特征**（PRD O8）；其作用是为 P1 提供效应量尺度参照。",
        "",
        "## 五、结论（证据型措辞）",
        "",
    ]
    weakest = min(rows, key=lambda r: r["p_one_sided_better"])
    weakest_mde = next(
        r[f"N={n_eval}"] for r in mde_rows if r["family"] == weakest["family"]
    )
    n_below1 = sum(1 for r in rows if r["p_one_sided_better"] >= alpha_family)
    n_neg = sum(1 for r in rows if r["oos_loglift"] <= 0)
    lines += [
        f"- K={K} 个族中，**{n_below1} 个**未达单侧门（p ≥ Bonferroni 阈值 {alpha_family:.5f}）；"
        f"**{n_neg} 个**的样本外 log-lift ≤ 0（即条件模型**不优于**无条件边际）。",
        f"- 单侧 p 最小者 `{weakest['family']}`：p={weakest['p_one_sided_better']:.4f}，"
        f"样本外 log-lift={weakest['oos_loglift']:+.5f} nats/期/位置，同族 MDE(N={n_eval})={weakest_mde:.5f}。",
        "- 上述只陈述**证据状态**：是否显出可拒绝「时序条件不带来样本外增益」的证据。",
        "  **不得**据此表述为「某族被证明是噪声」，亦**不得**据此否决任何架构/特征立项（PRD O8）。",
        "",
        f"- 产物：{jpath.name}",
    ]
    mpath = OUT_DIR / f"p0-loglift-baseline-2026-10-01_{suffix}.md"
    mpath.write_text("\n".join(lines) + "\n", encoding="utf-8")
    logger.info("[P0] Markdown 已写出 %s", mpath.name)
    print(f"OK json={jpath.name} md={mpath.name}")
    for r in rows:
        print(
            f"  {r['family']:<20} oos={r['oos_loglift']:+.5f} "
            f"app={r['apparent_loglift']:+.5f} "
            f"z={r['z']:+.2f} p_two={r['p_two_sided_perm']:.3f} "
            f"p_one={r['p_one_sided_better']:.4f} {'BELOW_GATE' if r['below_gate'] else '**REJECT_H0**'}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
