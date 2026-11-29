"""LSK —— 局部状态条件动能评估 (Local State-Conditioned Kinetics)。

## 为什么要有这个模块

现有评估链路（`signal_gate` / `pl5_pattern_horizon` / `pl5_local_window_predictive` /
`knowledge_graph`）都是**全历史显著性裁决**范式：

    全历史 (阈值 × 位置) 网格 → FDR-BH → 置换门 → verdict = EDGE_DETECTED / BELOW_GATE

它回答的是「这个信号在全历史上能不能预测」。这带来三个已确认的缺陷：

1. **把出现的信号当噪声/伪信号判死**：verdict=BELOW_GATE（旧名 NO_EDGE）会被下游
   误读作「该信号是噪声」——而它只表示未达准入门。
2. **回溯性验证被误用为否决依据**：但排列五的局部模式（如万位连开 5 期奇数）
   **只对当前开奖数据的变化趋势有效**，其时效性会被全历史统计稀释，
   全局检验必然趋近「无信号」——这是稀释效应，不是信号不存在的证据。
3. **结论对历史切法高度敏感**（实测）：同一信号用「连长≥3」类比得分位 79%，
   用「连长≥5」类比得分位 54%——判据不稳定，不能承担准入/否决职责。

## 本模块的做法（不否决 · 条件类比 · 波动范围）

1. **状态签名**：`(位置, 特征, 当前状态, 最小连长)` —— 只描述**当下**状态。
2. **条件类比集**：历史中**同签名**的时刻（不是全历史），类比赛季样本量 n。
3. **条件分布 + 波动范围**：类比集上「动能」与「后续 K 期占比」的
   P10/P25/P50/P75/P90/min/max/带宽 —— 回答「极值的变化逻辑与波动范围」。
4. **当前分位与延续条件**：当前动能在该条件分布中的经验分位 + 是否 ≥ P75
   （延续条件）。**只描述位置，不做显著性检验。**

## 铁律（2026-09-10 客户范式修订）

- ⛔ **不产出任何否决型裁定**（如 NO_EDGE / BELOW_GATE / =噪声 / 伪信号）；
  本模块根本不产出 verdict 字段，`verdict_style` 恒为 `"descriptive"`。
- ⛔ **不做二项/FDR/置换显著性检验**；全局统计若需展示，另作「参考性背景」字段，
  不参与本模块判定。
- ⛔ **不回溯裁决**：本模块的历史对照只用于给出「条件分布与波动范围」，
  不用于回答「该信号历史上能否预测」。
- ✅ 只回答：**当下这个模式，动能是否还具备延续条件，波动范围有多大**。

纯只读：不改模型、不改 pkl、不碰运行中的生产进程、不接生产主链（DEFAULT OFF）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from src.core.adaptive.signal_gate import _load_history
from src.core.utils.time_utils import now_utc8

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
FEATURES = ("parity", "size")           # parity: 1=奇 ; size: 1=大(5-9)

DEFAULT_CFG: dict[str, Any] = {
    "kinetic_windows": [10, 20],        # 动能窗口 W（用户要求 10-20 期）
    "forward_k": 5,                     # 前瞻 K 期（用于波动范围，非预测）
    "min_run_options": [3, 5],          # 签名的连长档位
    "continuation_pct": 0.75,           # 延续条件: 动能 >= P(75)
    "min_analogue": 30,                 # 类比样本下限，低于此只描述不判定
    "primary_window": 10,               # 主窗口（分位/延续条件取此窗口）
}

# 【2026-10-06 零假设验伪】纯随机奇偶序列（不存在任何模式）喂真实 evaluate_signature，
# trials=400/N=1200（scripts/verify_selflearn_pattern_null.py）实测：
#     「延续条件 satisfied」率 = **47.37%**，而名义值 = 1-continuation_pct = 25.00%
#     band 分布：EXTREME_HIGH 21.19% + HIGH 22.88% = 44.07% 落在「高位」
#     percentile_now 均值 0.6113（>0.5，当前值系统性偏高）
# 成因：①动能取 k/w 离散值，`now >= p75` 遇并列时膨胀；
#       ②当前位置被 `idx + k_fwd <= n-1` 排除在类比集外，与类比集不同源。
# ⇒ 该字段纯随机下近半数即满足，**不得解读为「学到了模式」**。
#   随每条读数附带此基准，使下游（self_learning 观察族/知识简报）无法自欺。
NULL_CONTINUATION_SATISFIED_RATE = 0.4737   # 冻结：零假设下的满足率（回归锁用）

_ROOT = Path(__file__).resolve().parents[3]
_LOG_DIR = _ROOT / "logs"


# ── 基础算子 ────────────────────────────────────────────────────────────────
def build_series(hist: dict, pos: str, feature: str) -> np.ndarray:
    """按 sorted(期号) 取时序，映射为 0/1 状态序列。"""
    keys = sorted(hist.keys())
    a = np.asarray([hist[k][pos] for k in keys], dtype=int)
    if feature == "parity":
        return (a % 2).astype(int)
    if feature == "size":
        return (a >= 5).astype(int)
    raise ValueError("unknown feature: %s" % feature)


def run_lengths(b: np.ndarray) -> np.ndarray:
    """截至 t（含）的连续同状态长度。"""
    r = np.ones(len(b), dtype=int)
    for i in range(1, len(b)):
        r[i] = r[i - 1] + 1 if b[i] == b[i - 1] else 1
    return r


def kinetic(b: np.ndarray, w: int) -> np.ndarray:
    """最近 w 期内状态=1 的占比（动能）。前 w-1 个为 nan。"""
    c = np.concatenate([[0.0], np.cumsum(b)]).astype(float)
    out = np.full(len(b), np.nan)
    if len(b) >= w:
        out[w - 1:] = (c[w:] - c[:-w]) / w
    return out


def forward_ratio(b: np.ndarray, k: int) -> np.ndarray:
    """t 之后 k 期内状态=1 的占比（b[t+1..t+k]）。末尾 k 个为 nan。"""
    c = np.concatenate([[0.0], np.cumsum(b)]).astype(float)
    out = np.full(len(b), np.nan)
    if len(b) >= k + 1:
        out[: len(b) - k] = (c[k + 1:] - c[1:len(b) - k + 1]) / k
    return out


def dist_desc(x: np.ndarray) -> dict[str, float]:
    """条件分布 + 波动范围描述（含极值）。"""
    x = x[~np.isnan(x)]
    if x.size == 0:
        return {"n": 0}
    p10, p25, p50, p75, p90 = (float(np.percentile(x, q)) for q in (10, 25, 50, 75, 90))
    return {
        "n": int(x.size),
        "p10": p10, "p25": p25, "p50": p50, "p75": p75, "p90": p90,
        "min": float(x.min()), "max": float(x.max()),
        "mean": float(x.mean()),
        "std": float(x.std(ddof=1)) if x.size > 1 else 0.0,
        "band_width": p90 - p10,          # 波动带宽（极值变化逻辑）
        "range_width": float(x.max()) - float(x.min()),
    }


def percentile_rank(dist: np.ndarray, v: float) -> float:
    """v 在 dist 中的经验分位（0~1）。仅描述位置，不做检验。"""
    d = dist[~np.isnan(dist)]
    if d.size == 0 or np.isnan(v):
        return float("nan")
    return float((d <= v).mean())


def band_of(pr: float) -> str:
    if np.isnan(pr):
        return "NA"
    if pr >= 0.90:
        return "EXTREME_HIGH"
    if pr >= 0.75:
        return "HIGH"
    if pr >= 0.25:
        return "MID"
    if pr >= 0.10:
        return "LOW"
    return "EXTREME_LOW"


# ── 主评估 ──────────────────────────────────────────────────────────────────
def evaluate_signature(
    b: np.ndarray,
    cur_state: int,
    cur_run: int,
    min_run: int,
    cfg: dict[str, Any],
) -> dict[str, Any]:
    """对单一签名计算条件类比分布 + 当前分位 + 延续条件。"""
    rl = run_lengths(b)
    k_fwd = int(cfg["forward_k"])
    n = len(b)

    idx = np.where((rl >= min_run) & (b == cur_state))[0]
    idx = idx[idx + k_fwd <= n - 1]          # 需有完整前瞻 K 期
    idx = idx[idx < n - 1]                   # 排除最后一期（无前瞻）

    out: dict[str, Any] = {
        "min_run": int(min_run),
        "state": int(cur_state),
        "current_run": int(cur_run),
        "analogue_n": int(idx.size),
        "verdict_style": "descriptive",       # ⛔ 恒为描述式，无否决型裁定（无 NO_EDGE / BELOW_GATE）
    }
    if idx.size == 0:
        out["note"] = "历史无同类状态样本（该模式首次出现）"
        return out

    kin: dict[str, Any] = {}
    for w in cfg["kinetic_windows"]:
        kw = kinetic(b, int(w))
        cur = float(kw[-1])
        an = kw[idx]
        d = dist_desc(an)
        pr = percentile_rank(an, cur)
        kin["W%d" % w] = {
            "kinetic_now": round(cur, 4),
            "percentile_now": round(pr, 4) if not np.isnan(pr) else None,
            "band": band_of(pr),
            "cond_dist": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in d.items()},
        }
    out["kinetics"] = kin

    # 后续 K 期占比的波动范围（极值变化逻辑 —— 不是"能否预测"）
    fr = forward_ratio(b, k_fwd)
    out["forward_k"] = k_fwd
    out["forward_dist"] = {
        k: (round(v, 4) if isinstance(v, float) else v) for k, v in dist_desc(fr[idx]).items()
    }

    # 延续条件（主窗口）
    pw = "W%d" % int(cfg["primary_window"])
    if pw in kin and kin[pw]["cond_dist"].get("n", 0) >= int(cfg["min_analogue"]):
        p75 = kin[pw]["cond_dist"]["p75"]
        now = kin[pw]["kinetic_now"]
        out["continuation"] = {
            "rule": "kinetic >= P%.0f of analogue dist" % (cfg["continuation_pct"] * 100),
            "threshold": round(p75, 4),
            "kinetic_now": now,
            "satisfied": bool(now >= p75),
            "band": kin[pw]["band"],
            "percentile_now": kin[pw]["percentile_now"],
            # 【2026-10-06】自带零假设基准：纯随机下本条件的满足率（回归锁常量）
            "null_satisfied_rate": NULL_CONTINUATION_SATISFIED_RATE,
            "note": (
                "描述性读数：纯随机序列下本条件即有 %.1f%% 满足（名义 %.1f%%），"
                "故 satisfied=True 不构成「学到模式」的证据，不得解读为模式存在的证据"
                % (
                    NULL_CONTINUATION_SATISFIED_RATE * 100,
                    (1.0 - float(cfg["continuation_pct"])) * 100,
                )
            ),
        }
    else:
        out["continuation"] = {
            "rule": "样本不足(<min_analogue=%d)，仅描述不判定" % cfg["min_analogue"],
            "satisfied": None,
        }
    return out


def compute_lsk(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """全位置 × 全特征扫描。纯只读。"""
    c = dict(DEFAULT_CFG)
    if cfg:
        c.update(cfg)

    hist = _load_history()
    n_periods = len(hist)
    if n_periods < 200:
        return {"status": "NO_DATA", "n_periods": n_periods, "verdict_style": "descriptive"}

    results: list[dict[str, Any]] = []
    for pos in POSITIONS:
        for feat in FEATURES:
            b = build_series(hist, pos, feat)
            rl = run_lengths(b)
            cur_state, cur_run = int(b[-1]), int(rl[-1])
            sigs = []
            for mr in c["min_run_options"]:
                if cur_run < int(mr):
                    continue
                sigs.append(evaluate_signature(b, cur_state, cur_run, int(mr), c))
            results.append({
                "position": pos,
                "feature": feat,
                "current_state": cur_state,
                "current_run": cur_run,
                "signatures": sigs,
            })

    return {
        "status": "OK",
        "generated_at": now_utc8().isoformat(),
        "n_periods": n_periods,
        "config": {k: c[k] for k in DEFAULT_CFG},
        "verdict_style": "descriptive",     # ⛔ 无否决型裁定 / 无显著性裁决
        "disclaimer": (
            "本结果为【状态条件类比的描述性读数】：给出当前模式的历史同类条件分布、"
            "波动范围与当前动能所处位置。不做显著性检验、不判定信号真伪、"
            "不产出任何否决型裁定（如 NO_EDGE / BELOW_GATE），亦不得被下游用作否决依据。"
        ),
        "results": results,
    }


def write_report(res: dict[str, Any], date_str: str | None = None) -> tuple[Path, Path]:
    """落盘 json + markdown。只写 logs/，不碰生产状态文件。"""
    _LOG_DIR.mkdir(parents=True, exist_ok=True)
    ds = date_str or now_utc8().strftime("%Y%m%d")
    jp = _LOG_DIR / ("local_state_kinetics_%s.json" % ds)
    mp = _LOG_DIR / ("local_state_kinetics_%s.md" % ds)
    jp.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")

    L: list[str] = []
    L.append("# 局部状态条件动能 (LSK) 读数 · %s" % ds)
    L.append("")
    L.append("> %s" % res.get("disclaimer", ""))
    L.append("")
    L.append("- 历史期数：**%s**" % res.get("n_periods"))
    L.append("- 评估方式：**条件类比 + 波动范围**（无显著性检验、无否决型裁定）")
    L.append("- 配置：动能窗口 %s / 前瞻 K=%s / 连长档位 %s / 延续条件 P%s"
             % (res["config"]["kinetic_windows"], res["config"]["forward_k"],
                res["config"]["min_run_options"],
                int(res["config"]["continuation_pct"] * 100)))
    L.append("")
    L.append("## 当前触发的局部模式")
    L.append("")
    L.append("| 位置 | 特征 | 状态 | 当前连长 | 类比 n | 动能(W10) | 分位 | 带 | 延续条件 |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    any_sig = False
    for r in res.get("results", []):
        for s in r["signatures"]:
            any_sig = True
            k = s.get("kinetics", {}).get("W%d" % res["config"]["primary_window"], {})
            cont = s.get("continuation", {})
            sat = cont.get("satisfied")
            sat_s = "满足" if sat is True else ("不满足" if sat is False else "样本不足")
            L.append("| %s | %s | %s | %d | %d | %s | %s | %s | %s |"
                     % (r["position"], r["feature"], s["state"], s["current_run"],
                        s["analogue_n"], k.get("kinetic_now", "-"),
                        ("%.0f%%" % (k["percentile_now"] * 100)) if k.get("percentile_now") is not None else "-",
                        k.get("band", "-"), sat_s))
    if not any_sig:
        L.append("| — | — | — | — | — | — | — | — | 当前无位置处于连长≥%d 的局部模式 |"
                 % min(res["config"]["min_run_options"]))
    L.append("")
    L.append("## 条件分布与波动范围")
    L.append("")
    for r in res.get("results", []):
        for s in r["signatures"]:
            if s["analogue_n"] == 0:
                continue
            L.append("### %s / %s / 状态=%s / 连长≥%d（当前连长 %d，类比 n=%d）"
                     % (r["position"], r["feature"], s["state"], s["min_run"],
                        s["current_run"], s["analogue_n"]))
            for wk, kv in s.get("kinetics", {}).items():
                d = kv["cond_dist"]
                L.append("- 动能 %s：当前 %.2f → 分位 %s → **%s**；条件分布 P10=%.2f P50=%.2f P90=%.2f"
                         "（min=%.2f max=%.2f，带宽=%.2f）"
                         % (wk, kv["kinetic_now"],
                            ("%.0f%%" % (kv["percentile_now"] * 100)) if kv.get("percentile_now") is not None else "-",
                            kv["band"], d.get("p10", float("nan")), d.get("p50", float("nan")),
                            d.get("p90", float("nan")), d.get("min", float("nan")),
                            d.get("max", float("nan")), d.get("band_width", float("nan"))))
            fd = s.get("forward_dist", {})
            if fd.get("n"):
                L.append("- **后续 %d 期波动范围**：P10=%.2f P50=%.2f P90=%.2f"
                         "（min=%.2f max=%.2f，std=%.3f）← 极值变化逻辑的波动带，非预测结论"
                         % (s.get("forward_k", 5), fd["p10"], fd["p50"], fd["p90"],
                            fd["min"], fd["max"], fd["std"]))
            c = s.get("continuation", {})
            if c.get("satisfied") is not None:
                L.append("- 延续条件（动能 ≥ P75=%.2f）：**%s**"
                         % (c["threshold"], "满足 → 动能仍在同类状态高位，具备延续条件"
                            if c["satisfied"] else "不满足 → 动能已回落至同类状态中低位，延续条件不足"))
            L.append("")
    mp.write_text("\n".join(L), encoding="utf-8")
    return jp, mp


def main() -> int:
    res = compute_lsk()
    if res.get("status") != "OK":
        print("LSK: %s" % res.get("status"))
        return 1
    jp, mp = write_report(res)
    print("LSK 报告已生成: %s" % mp.name)
    print("LSK 数据已生成: %s" % jp.name)
    for r in res["results"]:
        for s in r["signatures"]:
            k = s.get("kinetics", {}).get("W%d" % res["config"]["primary_window"], {})
            c = s.get("continuation", {})
            sat = c.get("satisfied")
            print("  %-5s %-7s run=%d(≥%d) n=%-4d kin=%.2f 分位=%s %s 延续=%s"
                  % (r["position"], r["feature"], s["current_run"], s["min_run"],
                     s["analogue_n"], k.get("kinetic_now", float("nan")),
                     ("%.0f%%" % (k["percentile_now"] * 100)) if k.get("percentile_now") is not None else "-",
                     k.get("band", "-"),
                     "满足" if sat is True else ("不满足" if sat is False else "样本不足")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
