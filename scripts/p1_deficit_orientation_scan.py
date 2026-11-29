# -*- coding: utf-8 -*-
"""P1 实验 · 大数定律取向偏差回补 vs 近期惯性 vs 静态边际（Top-8 集合口径）

客户方法论指示（2026-10-01）：
  * 开奖数据是**向前**的；历史数据只能用来定义「模式/形态的**波动阈值范围**」，
    **不能**作为先决条件；
  * 要抓的条件 = **近期开奖数据的变化** + **大数定律的取向偏差**。

本脚本按该口径构建三条 Top-8 选号规则并做走前（walk-forward）双人对照：
  R1 deficit_u   —— 回补 vs 均匀期望  ：按 (W/10 − 近期出现次数) 降序取 8（"欠得多"优先）
  R2 deficit_m   —— 回补 vs 长期边际  ：按 (W·p̂ − 近期出现次数) 降序取 8
  R3 recent_hot  —— 近期惯性          ：按近期出现次数降序取 8
  B  marginal     —— 静态边际基准      ：按长期频率降序取 8（强基准，能吃到边际非均匀）

所有规则**只用 t 之前的观测**（满足无前缀不变性）。
评估口径用系统真正的业务口径：**Top-8 集合覆盖**（是否命中当期该位数字），
而非逐位 CE —— 这是 P0 已查明的缺口（全仓零集合级目标）。

纪律：
  * 所有统计量**只用 t 之前的观测**（无前视偏差），天然是样本外；
  * 零分布用期序置换标定，**仅作刻度参照**，按客户指示（PRD O8）不作为推理前提；
  * 结论只用证据型措辞，不得表述为「某规则被证明有效/无效」。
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

logger = _get_logger("scripts.p1_deficit_orientation_scan")

NDIGIT = 10
NPOS = 5
TOPK = 8


def load_history() -> tuple[list[int], np.ndarray]:
    rows = [
        ln.split()
        for ln in HISTORY.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    periods = [int(r[0]) for r in rows]
    digits = np.array([[int(x) for x in r[2:7]] for r in rows], dtype=np.int64)
    return periods, digits


def _topk_hit(score: np.ndarray, Yv: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """score[t,d] 越大越优先；返回逐期的命中指示（0/1），无效期为 nan。"""
    sel = np.argsort(-score, axis=1)[:, :TOPK]
    hit = (sel == Yv[:, None]).any(axis=1).astype(np.float64)
    return np.where(valid, hit, np.nan)


def analyse_bands(Y: np.ndarray, W: int, n_min: int, past: int = 1000,
                  boot: int = 2000, block: int = 50, seed: int = 20261001) -> dict:
    """波动阈值带分析（客户方法论核心）。

    用**每个统计量自身的滚动历史**（因果：只用 t 之前）划出正常波动区间
    （25% / 75% 分位 → 低/中/高带），再统计**向前**的 Top-8 覆盖。
    这里的历史「只用于定义阈值范围」，不作任何先决判断。
    """
    T = Y.shape[0]
    t = np.arange(T)
    rows: dict[str, list] = {"low": [], "mid": [], "high": []}
    for p in range(NPOS):
        yv = Y[:, p]
        oh = np.zeros((T, NDIGIT), dtype=np.float64)
        oh[t, yv] = 1.0
        C = np.vstack([np.zeros((1, NDIGIT)), np.cumsum(oh, axis=0)[:-1]])
        win = C - C[np.maximum(t - W, 0)]
        phat = C / np.maximum(np.arange(T, dtype=np.float64), 1)[:, None]
        denom = np.sqrt(np.maximum(W * phat * (1 - phat), 1e-9))
        z = (W * phat - win) / denom                      # 每个候选的取向偏离度
        sel = np.argsort(-z, axis=1)[:, :TOPK]
        stat = np.take_along_axis(z, sel, axis=1).mean(axis=1)   # 入选集的偏离度
        hit = (sel == yv[:, None]).any(axis=1).astype(np.float64)
        selm = np.argsort(-phat, axis=1)[:, :TOPK]
        hitm = (selm == yv[:, None]).any(axis=1).astype(np.float64)

        hist: list[float] = []
        band = np.full(T, -1, dtype=np.int64)
        for i in range(T):
            if i >= max(n_min, W + 1):
                if len(hist) >= 200:
                    win_hist = np.asarray(hist[-past:])
                    q1, q3 = np.quantile(win_hist, [0.25, 0.75])
                    if stat[i] < q1:
                        band[i] = 0
                    elif stat[i] > q3:
                        band[i] = 2
                    else:
                        band[i] = 1
                else:
                    band[i] = 1
            hist.append(float(stat[i]))
        for b, key in enumerate(("low", "mid", "high")):
            m = band == b
            if m.sum() > 0:
                rows[key].append((hit[m], hitm[m]))
    out = {}
    rng = np.random.default_rng(seed)
    for key in ("low", "mid", "high"):
        if not rows[key]:
            continue
        hits = np.concatenate([a[0] for a in rows[key]])
        hitms = np.concatenate([a[1] for a in rows[key]])
        d_per = np.array([a[0].mean() - a[1].mean() for a in rows[key]])
        reps = min(boot, max(200, len(d_per)))
        idx = rng.integers(0, len(d_per), size=(reps, len(d_per)))
        boot_d = d_per[idx].mean(axis=1)
        out[key] = {
            "n_period_position": int(len(hits)),
            "coverage_deficit": float(hits.mean()),
            "coverage_marginal": float(hitms.mean()),
            "diff": float(hits.mean() - hitms.mean()),
            "ci95": [float(np.percentile(boot_d, 2.5)), float(np.percentile(boot_d, 97.5))],
        }
    return out


def scan(Y: np.ndarray, W: int, n_min: int) -> dict[str, np.ndarray]:
    """返回三条规则 + 基准的逐期命中数组，形状均为 (T, NPOS)。"""
    T = Y.shape[0]
    t = np.arange(T)
    out = {
        "deficit_u": np.full((T, NPOS), np.nan),
        "deficit_m": np.full((T, NPOS), np.nan),
        "recent_hot": np.full((T, NPOS), np.nan),
        "marginal": np.full((T, NPOS), np.nan),
    }
    for p in range(NPOS):
        yv = Y[:, p]
        oh = np.zeros((T, NDIGIT), dtype=np.float64)
        oh[t, yv] = 1.0
        C = np.vstack([np.zeros((1, NDIGIT)), np.cumsum(oh, axis=0)[:-1]])  # C[t]=前 t 期计数
        idx = np.maximum(t - W, 0)
        win = C - C[idx]                       # 近期 W 期出现次数
        n = np.arange(T, dtype=np.float64)     # 历史样本数
        phat = C / np.maximum(n, 1)[:, None]   # 长期边际（只含 t 之前）

        valid = (t >= max(n_min, W + 1)) & (t < T)
        out["recent_hot"][:, p] = _topk_hit(win, yv, valid)
        out["marginal"][:, p] = _topk_hit(phat, yv, valid)
        out["deficit_u"][:, p] = _topk_hit(W / NDIGIT - win, yv, valid)
        out["deficit_m"][:, p] = _topk_hit(W * phat - win, yv, valid)
    return out


def block_bootstrap_diff(a: np.ndarray, b: np.ndarray, reps: int, block: int, seed: int) -> tuple[float, float]:
    """配对差的块自助法 CI（a-b）。a/b 形状 (T, NPOS)，按期的均值序列。"""
    ma = np.nanmean(a, axis=1)
    mb = np.nanmean(b, axis=1)
    ok = ~(np.isnan(ma) | np.isnan(mb))
    ma, mb = ma[ok], mb[ok]
    n = len(ma)
    rng = np.random.default_rng(seed)
    nb = max(1, int(math.ceil(n / block)))
    diffs = np.empty(reps)
    for r in range(reps):
        starts = rng.integers(0, n - block + 1, size=nb)
        idx = (starts[:, None] + np.arange(block)[None, :]).ravel()
        idx = idx[idx < n]
        diffs[r] = ma[idx].mean() - mb[idx].mean()
    return float(np.percentile(diffs, 2.5)), float(np.percentile(diffs, 97.5))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--windows", type=int, nargs="+", default=[10, 20, 50, 100])
    ap.add_argument("--n-min", type=int, default=500)
    ap.add_argument("--perms", type=int, default=200)
    ap.add_argument("--boot", type=int, default=2000)
    ap.add_argument("--block", type=int, default=50)
    ap.add_argument("--seed", type=int, default=20261001)
    args = ap.parse_args()

    periods, digits = load_history()
    T = digits.shape[0]
    logger.info(
        "[P1] 取向偏差扫描 records=%d windows=%s perms=%d boot=%d block=%d",
        T, args.windows, args.perms, args.boot, args.block,
    )

    rules = ["deficit_u", "deficit_m", "recent_hot", "marginal"]
    results = {}
    for W in args.windows:
        res = scan(digits, W, args.n_min)
        entry = {}
        for r in rules:
            cov = float(np.nanmean(res[r]))
            entry[r] = {"coverage_oos": cov}
        # 相对静态边际基准的配对差 + 置信区间
        for r in ("deficit_u", "deficit_m", "recent_hot"):
            lo, hi = block_bootstrap_diff(
                res[r], res["marginal"], args.boot, args.block, args.seed
            )
            d = float(np.nanmean(res[r]) - np.nanmean(res["marginal"]))
            entry[r]["diff_vs_marginal"] = d
            entry[r]["ci95"] = [lo, hi]
        # 取向零分布标定（打乱期序 → 摧毁时序依赖，保留边际/跨位结构）
        rng = np.random.default_rng(args.seed)
        nulls = {r: [] for r in ("deficit_u", "deficit_m", "recent_hot")}
        for _i in range(args.perms):
            perm = rng.permutation(T)
            rp = scan(digits[perm], W, args.n_min)
            for r in nulls:
                nulls[r].append(float(np.nanmean(rp[r])))
        for r in nulls:
            nv = np.array(nulls[r])
            entry[r]["null_mean"] = float(nv.mean())
            entry[r]["null_sd"] = float(nv.std(ddof=1))
            entry[r]["z_vs_null"] = (
                (entry[r]["coverage_oos"] - float(nv.mean())) / float(nv.std(ddof=1))
            )
            entry[r]["p_one_sided_better"] = float(((nv >= entry[r]["coverage_oos"]).sum() + 1) / (len(nv) + 1))
        entry["bands"] = analyse_bands(
            digits, W, args.n_min, boot=args.boot, block=args.block, seed=args.seed
        )
        n_eval = int(np.sum(~np.isnan(np.nanmean(res["marginal"], axis=1))))
        entry["n_eval"] = n_eval
        entry["marginal"]["diff_vs_marginal"] = 0.0
        entry["marginal"]["ci95"] = [0.0, 0.0]
        entry["marginal"]["null_mean"] = None
        results[f"W={W}"] = entry
        for r in rules:
            logger.info(
                "[P1] W=%d %-12s coverage=%.4f diff=%+.4f z=%s",
                W, r, entry[r]["coverage_oos"], entry[r]["diff_vs_marginal"],
                f"{entry[r].get('z_vs_null'):+.2f}" if entry[r].get("z_vs_null") is not None else "n/a",
            )

    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "records": T,
        "params": vars(args),
        "topk": TOPK,
        "note": "全部为样本外 walk-forward；coverage = Top-8 集合命中该位数字的比例",
        "results": results,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    jpath = OUT_DIR / "p1-deficit-orientation-scan-2026-10-01.json"
    jpath.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# P1 实验 · 取向偏差回补 vs 近期惯性 vs 静态边际（Top-8 集合口径）",
        "",
        f"- 生成时间：{payload['generated_at']}　数据：{T} 期　Top-K={TOPK}",
        f"- 参数：窗口 W={args.windows}、最小训练期 n_min={args.n_min}、置换 R={args.perms}、"
        f"块自助 {args.boot} 次（block={args.block}）、seed={args.seed}",
        "- 评估口径：**Top-8 集合覆盖**（业务真实口径），全部**样本外 walk-forward**",
        "",
        "## 一、结果（每窗口一张表）",
        "",
    ]
    for W in args.windows:
        e = results[f"W={W}"]
        lines += [
            f"### W={W}（每位置评估 {e['n_eval']} 期）",
            "",
            "| 规则 | Top-8 覆盖 | vs 静态边际 | 95% CI（块自助） | 零假设均值±SD | z | p(单侧·优于零假设) |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
        for r in rules:
            d = e[r]
            if d["null_mean"] is None:
                lines.append(
                    f"| `{r}` 静态边际（基准） | {d['coverage_oos']:.4f} | — | — | — | — | — |"
                )
            else:
                lines.append(
                    f"| `{r}` | {d['coverage_oos']:.4f} | {d['diff_vs_marginal']:+.4f} | "
                    f"[{d['ci95'][0]:+.4f}, {d['ci95'][1]:+.4f}] | "
                    f"{d['null_mean']:.4f}±{d['null_sd']:.4f} | {d['z_vs_null']:+.2f} | "
                    f"{d['p_one_sided_better']:.4f} |"
                )
        lines.append("")
        b = e.get("bands", {})
        if b:
            lines += [
                f"**波动阈值带（W={W}）**：用统计量**自身的滚动历史**（因果）划出低/中/高三带，"
                "再看**向前**的 Top-8 覆盖 —— 历史在此只用于定义阈值范围，不作先决条件。",
                "",
                "| 带 | 样本量(期×位) | 回补规则覆盖 | 静态边际覆盖 | 差 | 95% CI |",
                "|---|---:|---:|---:|---:|---:|",
            ]
            for k, name in (("low", "低带 <p25"), ("mid", "中带 p25–p75"), ("high", "高带 >p75")):
                if k in b:
                    d = b[k]
                    lines.append(
                        f"| {name} | {d['n_period_position']} | {d['coverage_deficit']:.4f} | "
                        f"{d['coverage_marginal']:.4f} | {d['diff']:+.4f} | "
                        f"[{d['ci95'][0]:+.4f}, {d['ci95'][1]:+.4f}] |"
                    )
            lines.append("")
    lines += [
        "## 二、口径说明",
        "",
        "- `deficit_u`：回补 vs **均匀期望**（W/10），即「欠得多」优先 —— 纯大数定律取向。",
        "- `deficit_m`：回补 vs **自身长期边际**，已扣除该数字本身的长期偏高/偏低。"
        "  这是更严格的取向检验：即便边际不均匀，也不应产生虚假回补。",
        "- `recent_hot`：近期惯性（追热），作为取向的反向对照。",
        "- `marginal`：静态边际基准（罩8 = 长期频率最高的 8 个数字）——**强基准**，"
        "  会自动吃到边际非均匀带来的全部收益，不给规则留便宜。",
        "- 零分布用**期序置换**标定，**仅作刻度参照**；按客户指示（PRD O8）不作为推理前提。",
        "",
        "## 三、结论写法（严格遵守）",
        "",
        "- 以上只陈述**证据状态**：某规则是否显出优于基准/零假设的样本外证据。",
        "- ⛔ **不得**表述为「回补被证明不存在」「取向无用」；也**不得**反向宣称有效。",
        "- 真正可用的产出是**波动阈值带**：把取向偏离度统计量按历史分布划出正常波动区间，",
        "  在区间之外才谈取向，而不是拿 i.i.d. 当先决条件。",
        "",
        "## 四、⛔ 分带结果的使用警告（必须先读）",
        "",
        "1. **阈值由统计量自身的滚动历史划分**（因果、无前视），但**分带本身会引入依赖**：",
        "   入选集来自同一个统计量，条件化于该统计量的取值会改变入选集构成，",
        "   因此「带间差异」不必然是数据性质，也可能是**分带诱导的结构**。",
        "2. **多重比较**：3 带 × N 窗口 = 9 次比较，95% CI 未做族内校正；",
        "   按 Bonferroni（α≈0.05/9=0.0056）应以 99.4% CI 判读，多数带的区间会重新跨过 0。",
        "3. 因此：分带表只可作为**下一轮预注册实验的假设来源**，",
        "   **不得**直接采信为有效规律，也**不得**据此写回生产策略。",
        "4. 验证路径：把具体带差（如 W=50 中带正向）作为**单一预注册假设**，",
        "   在留出期上单向验证一次，过 FDR+置换双门才谈落地。",
    ]

    mpath = OUT_DIR / "p1-deficit-orientation-scan-2026-10-01.md"
    mpath.write_text("\n".join(lines) + "\n", encoding="utf-8")
    logger.info("[P1] 已写出 %s / %s", jpath.name, mpath.name)
    print(f"OK json={jpath.name} md={mpath.name}")
    for W in args.windows:
        e = results[f"W={W}"]
        s = " ".join(f"{r}={e[r]['coverage_oos']:.4f}" for r in rules)
        print(f"  W={W:<4} {s}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
