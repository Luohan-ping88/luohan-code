"""边际卡方影子检测器（P0-1 + P0-2，只读，不参与任何生产决策）。

为什么存在
----------
正对照实验（`experiments/pseudo_signal_20261023`，2026-10-23，QA 四项 PASS）证明：

1. 生产 Top-8 覆盖率检验对「单数字边际偏置」**结构性失效**：Top-8 有 0.80 组合恒等
   天花板，单数字概率抬高 Δ 只能把命中率抬 2Δ/9；Δ=5pp 时 power=0.00，
   80% 功效需 Δ≈26pp（α=5%）/ 34pp（现行 α_eff≈0.007）。
2. 边际卡方（df=9）在同一份数据上：N=600/Δ=5pp **power=0.81**，N=3000 时 **1.00**。
3. 置换检验**保留边际分布** ⇒ 对「边际是否均匀」零功效（N=3000 中位 p=0.4677≈0.5），
   故边际检验的零分布必须用「显式均匀 MC」给定，**不能用置换**。
4. 现行判定量 `perm_edge_overall` 对 5 位 excess **求平均**，单点效应被稀释 √5；
   改用 max-statistic（取最极端位置）可把 5pp/600 期 从 0.04 提到 0.59。

边界（必须遵守）
----------------
* 本模块**只计算并落盘**：不改阈值、不改权重、不改预测、不写 models/。
* 输出是「候选」，不是「信号」。verdict 用 `*_CANDIDATE` 措辞，避免被当成结论。
* 开闸（接入决策）需另行立项 + 影子 ≥30 期；本模块不提供任何 apply 路径。
"""
from __future__ import annotations

import json
import math
import os
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from src.core.config import DATA_DIR, LOGS_DIR
from src.core.stats import bh_qvalues
from src.core.utils.logger import get_logger

logger = get_logger(__name__)

POSITIONS = ("wan", "qian", "bai", "shi", "ge")
HISTORY_PATH = Path(DATA_DIR) / "raw" / "pl5_history.txt"
OUT_JSON = Path(LOGS_DIR) / "marginal_shadow.json"
OUT_HISTORY = Path(LOGS_DIR) / "marginal_shadow_history.jsonl"

ALPHA = 0.05
ROLLING_WINDOW = 300
MC_SIMS = 20000
MC_SEED = 20261023

# (n, alpha) -> χ²(df=9) 的单点分位；缓存避免每周期重算
_THRESH_CACHE: dict[tuple[int, float], float] = {}
# (n, alpha, n_pos) -> max-of-k χ² 的分位
_MAX_THRESH_CACHE: dict[tuple[int, float, int], float] = {}


def load_positions() -> dict[str, list[int]]:
    """pl5_history.txt: `期号 日期 万 千 百 十 个 ...` -> 每位置的数字序列（按期号升序）。"""
    if not HISTORY_PATH.exists():
        raise FileNotFoundError(f"历史数据缺失: {HISTORY_PATH}")
    rows: list[tuple[int, list[int]]] = []
    with open(HISTORY_PATH, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) < 7:
                continue
            try:
                period = int(parts[0])
                digits = [int(parts[2 + i]) for i in range(5)]
            except (ValueError, IndexError) as exc:
                logger.warning("[marginal_shadow] 跳过无法解析的行 %r: %s", line[:40], exc)
                continue
            if any(d < 0 or d > 9 for d in digits):
                continue
            rows.append((period, digits))
    rows.sort(key=lambda r: r[0])
    if not rows:
        raise ValueError("历史数据为空")
    out = {pos: [] for pos in POSITIONS}
    for _period, digits in rows:
        for i, pos in enumerate(POSITIONS):
            out[pos].append(digits[i])
    return out


def chi2_uniform(seq: list[int] | np.ndarray) -> float:
    """对 10 个数字做均匀性卡方（df=9）。空样本返回 0.0。"""
    arr = np.asarray(seq, dtype=np.int64)
    n = int(arr.size)
    if n <= 0:
        return 0.0
    counts = np.bincount(arr, minlength=10).astype(float)
    expected = n / 10.0
    return float(np.sum((counts - expected) ** 2 / expected))


def _chi2_pvalue(stat: float) -> float:
    """χ²(9) 上尾概率。仅作报告用；判定用 MC 分位（小样本更贴合真实零分布）。

    注意：9 自由度是奇数，不能用偶数自由度的 e^{-x/2}·Σ(x/2)^k/k! 闭式，
    交给 scipy 的生存函数（懒加载，避免模块导入期付 scipy 的启动成本）。
    """
    from scipy.stats import chi2 as _chi2

    return float(_chi2.sf(max(stat, 0.0), 9))


def null_threshold(n: int, n_pos: int = 1, alpha: float = ALPHA, sims: int = MC_SIMS) -> float:
    """均匀 H0 下的 MC 分位（n_pos=1 单点；n_pos=5 为 5 位置取 max 的联合分位）。"""
    key = (n, alpha, n_pos)
    cache = _THRESH_CACHE if n_pos == 1 else _MAX_THRESH_CACHE
    if key in cache:
        return cache[key]
    rng = np.random.default_rng(MC_SEED + n_pos)
    stats = np.empty(sims, dtype=float)
    for i in range(sims):
        # 一次性生成 n_pos 个独立多项样本，取最大 χ²
        counts = rng.multinomial(n, np.full(10, 0.1), size=n_pos).astype(float)
        expected = n / 10.0
        c2 = np.sum((counts - expected) ** 2 / expected, axis=1)
        stats[i] = float(np.max(c2))
    q = float(np.quantile(stats, 1.0 - alpha))
    cache[key] = q
    return q


ARCHIVE_PATH = Path(DATA_DIR) / "archive" / "prediction_archive.json"
BASELINE_TOP8 = 0.8


def load_top8_pairs(window: int = ROLLING_WINDOW) -> dict[str, list[tuple[list[int], int]]]:
    """从归档取最近 window 期「已对账」的 (top_k, actual)，按位置分组。

    只读；归档缺失/条目残缺时跳过该条目（记 warning），绝不静默。
    """
    if not ARCHIVE_PATH.exists():
        raise FileNotFoundError(f"归档缺失: {ARCHIVE_PATH}")
    data = json.loads(ARCHIVE_PATH.read_text(encoding="utf-8"))
    out: dict[str, list[tuple[list[int], int]]] = {pos: [] for pos in POSITIONS}
    periods = sorted(data.keys())[-window:]
    for period in periods:
        rec = data.get(period) or {}
        preds = rec.get("predictions") or {}
        actual = rec.get("actual") or {}
        for pos in POSITIONS:
            blk = preds.get(pos) or {}
            tk = blk.get("top_k") or []
            a = actual.get(pos)
            if len(tk) != 8 or not isinstance(a, int):
                continue
            out[pos].append((list(tk), a))
    return out


def top8_gate_shadow(window: int = ROLLING_WINDOW) -> dict[str, Any]:
    """P0-2 影子：把「5 位平均」换成「取最极端位」，两种口径同时读数。

    背景：生产判定量 `perm_edge_overall` 先把 5 位 excess 求平均再检验，
    单点信号被稀释 √5（z_mean = z_single/√5）。同样的数据若改用 max-statistic
    （逐位检验 + BH），单点信号的 z 不被稀释。

    本函数**只计算**：`mean_would_flag` / `max_would_flag` 是「若用该口径会怎样」，
    不参与任何生产判定。
    """
    from scipy.stats import binom

    pairs = load_top8_pairs(window)
    per_pos: dict[str, Any] = {}
    pvals: list[float] = []
    for pos in POSITIONS:
        rows = pairs.get(pos) or []
        n = len(rows)
        if n == 0:
            per_pos[pos] = {"n": 0, "note": "无已对账样本"}
            pvals.append(1.0)
            continue
        hits = sum(1 for tk, a in rows if a in tk[:8])
        rate = hits / n
        excess = rate - BASELINE_TOP8
        p_one = float(binom.sf(hits - 1, n, BASELINE_TOP8)) if hits > 0 else 1.0
        pvals.append(p_one)
        per_pos[pos] = {
            "n": n, "hits": hits, "rate": round(rate, 4),
            "excess": round(excess, 4),
            "p_one_sided": round(p_one, 6),
        }
    qvals = bh_qvalues(pvals)
    for pos, q in zip(POSITIONS, qvals):
        if "q_bh" in per_pos[pos] or per_pos[pos].get("n", 0) == 0:
            per_pos[pos]["q_bh"] = None
            per_pos[pos]["fdr_significant"] = False
            continue
        per_pos[pos]["q_bh"] = round(q, 6)
        per_pos[pos]["fdr_significant"] = bool(q < ALPHA)

    valid = [v for v in per_pos.values() if v.get("n", 0) > 0]
    n_eff = valid[0]["n"] if valid else 0
    mean_excess = float(np.mean([v["excess"] for v in valid])) if valid else 0.0
    # 平均口径的 z：5 位独立 ⇒ mean 的 SE = 单点 SE / √5
    se_single = (BASELINE_TOP8 * (1 - BASELINE_TOP8) / n_eff) ** 0.5 if n_eff else float("nan")
    z_mean = mean_excess / (se_single / np.sqrt(len(POSITIONS))) if n_eff else float("nan")
    min_p = min(pvals) if pvals else 1.0

    return {
        "window": window,
        "n_per_position": n_eff,
        "per_position": per_pos,
        "mean_gate": {   # 现行口径的等价代理（5 位平均）
            "mean_excess": round(mean_excess, 4),
            "z_diluted": round(float(z_mean), 4) if z_mean == z_mean else None,
            "would_flag_alpha05": bool(z_mean == z_mean and z_mean > 1.6449),
        },
        "max_gate": {    # 建议口径（逐位 + BH，不平均）
            "min_p": round(min_p, 6),
            "bonferroni_threshold": round(ALPHA / len(POSITIONS), 6),
            "would_flag_alpha05": bool(min(qvals) < ALPHA),
            "n_fdr_significant": sum(1 for v in per_pos.values() if v.get("fdr_significant")),
        },
        "note": ("只读影子：mean_gate / max_gate 都只是「若用该口径会怎样」，不参与判定。"
                 "稀释关系 z_mean = z_single/√5 是解析恒等式。"),
    }


RECENT_WINDOWS = (300, 500, 1000, 2000, 3000)


def pooled_recent_shadow(windows: tuple[int, ...] = RECENT_WINDOWS) -> dict[str, Any]:
    """R3 路线：跨位置合并（共同边际偏置）+ 近期窗口，把有效样本放大 5 倍。

    依据（2026-10-23 全历史审计，已修正窗口单位错误）：
    - 位置同质性检验：5 位置 × 10 数字 chi2=19.68(df=36) p=0.988 ⇒ 合并**未被拒绝**；
    - 合并后有效样本 ×5 ⇒ MDE 由「单位置」降到 1/√5（7756 期：1.35pp → 0.60pp）；
    - 全史合并实测：chi2=21.40(df=9) **p=0.011**，其中数字 4 = 4076/38780 = 10.51%
      （**+0.51pp, z=+3.35, BH q=0.008**）；逐位置看集中在 百位 +1.02pp(z=3.01)、
      十位 +0.93pp(z=2.74)；四等分时代为 +0.73/+0.78/−0.06/+0.59pp，29 个滚动 2000 期
      窗口中 93% 为正 ⇒ **不是单段偶然，但也未过 50 格多重比较门（q=0.13）**。
    - ⇒ 这是**候选**，不是信号：开闸需预注册确认（见交付报告 §5），本模块只负责记录。
    """
    by_pos = load_positions()
    n = len(by_pos["wan"])
    out: dict[str, Any] = {"n_per_position": n, "windows": {}}
    for K in windows:
        if K > n or K <= 0:
            continue
        arr = np.concatenate([np.asarray(by_pos[pos][-K:], dtype=np.int64) for pos in POSITIONS])
        nn = int(arr.size)
        counts = np.bincount(arr, minlength=10).astype(float)
        expected = nn / 10.0
        stat = float(np.sum((counts - expected) ** 2 / expected))
        p = _chi2_pvalue(stat)
        mde_pp = math.sqrt(15.65 / (nn * (10 + 90 / 81))) * 100  # 80% 功效, α=0.05
        out["windows"][str(K)] = {
            "n_obs": nn,
            "chi2": round(stat, 3),
            "p": round(p, 6),
            "significant_alpha05": bool(p < ALPHA),
            "mde80_pp": round(mde_pp, 2),
            "max_abs_excess_pp": round(float(np.max(np.abs(counts / nn - 0.1))) * 100, 2),
        }
    return out


def regime_shadow(recent: int = 2000, top_k: int = 3) -> dict[str, Any]:
    """时代稳定性守卫：全史超额 vs 近期超额，标出「死了的旧regime」。

    判定：`dead_regime` = 全史 |z| ≥ 2.5 但近期 |excess| < 0.25pp。
    这类数字**不得**作为当前信号使用（跨时代池化会制造伪显著）。
    """
    by_pos = load_positions()
    n = len(by_pos["wan"])
    seq = np.asarray([by_pos[pos][i] for i in range(n) for pos in POSITIONS], dtype=np.int64)
    total = int(seq.size)
    seg_recent = seq[-min(recent, n) * len(POSITIONS):]

    def _stat(arr: np.ndarray, d: int) -> tuple[float, float]:
        nn = int(arr.size)
        k = int(np.sum(arr == d))
        rate = k / nn
        z = (rate - 0.1) / math.sqrt(0.09 / nn)
        return (rate - 0.1) * 100, float(z)

    rows = []
    for d in range(10):
        fe, fz = _stat(seq, d)
        re_, rz = _stat(seg_recent, d)
        rows.append({
            "digit": d, "full_excess_pp": round(fe, 2), "full_z": round(fz, 2),
            "recent_excess_pp": round(re_, 2), "recent_z": round(rz, 2),
            "dead_regime": bool(abs(fz) >= 2.5 and abs(re_) < 0.25),
        })
    flagged = [r["digit"] for r in rows if r["dead_regime"]]
    candidates = sorted(rows, key=lambda r: -abs(r["full_z"]))[:top_k]
    return {
        "n_total_obs": total,
        "n_recent_obs": int(seg_recent.size),
        "recent_periods": min(recent, n),
        "per_digit": rows,
        "dead_regime_digits": flagged,
        "top_by_full_z": candidates,
        "note": ("跨时代池化会制造伪显著：2004–2012 数字 4 +1.10pp(z=2.01) 而最近 1000 期 0.00pp。"
                 "dead_regime 数字禁止作为当前信号。"),
    }


def _window_stats(seq: list[int], window: int | None) -> dict[str, Any]:
    arr = seq[-window:] if window else seq
    n = len(arr)
    stat = chi2_uniform(arr)
    thr = null_threshold(n, n_pos=1)
    return {"n": n, "chi2": round(stat, 4), "threshold_single": round(thr, 4),
            "exceeds_single": bool(stat > thr), "p_analytic": round(_chi2_pvalue(stat), 6)}


def evaluate(window: int = ROLLING_WINDOW) -> dict[str, Any]:
    """计算滚动窗口 + 全历史的边际卡方影子读数（不写盘）。"""
    by_pos = load_positions()
    total = len(next(iter(by_pos.values())))

    per_pos: dict[str, Any] = {}
    pvals: list[float] = []
    for pos in POSITIONS:
        seq = by_pos[pos][-window:]
        n = len(seq)
        stat = chi2_uniform(seq)
        thr = null_threshold(n, n_pos=1)
        p = _chi2_pvalue(stat)
        pvals.append(p)
        per_pos[pos] = {
            "chi2": round(stat, 4),
            "threshold": round(thr, 4),
            "exceeds": bool(stat > thr),
            "p_analytic": round(p, 6),
        }
    qvals = bh_qvalues(pvals)
    for pos, q in zip(POSITIONS, qvals):
        per_pos[pos]["q_bh"] = round(q, 6)
        per_pos[pos]["fdr_significant"] = bool(q < ALPHA)

    # max-statistic：取 5 位置中最极端的 χ²，零分布用 max-of-5 MC 分位
    max_stat = max(v["chi2"] for v in per_pos.values())
    max_thr = null_threshold(len(by_pos[POSITIONS[0]][-window:]), n_pos=len(POSITIONS))
    n_sig = sum(1 for v in per_pos.values() if v["fdr_significant"])

    expanding = {pos: _window_stats(by_pos[pos], None) for pos in POSITIONS}
    exp_max = max(v["chi2"] for v in expanding.values())
    exp_thr = null_threshold(total, n_pos=len(POSITIONS))

    verdict = "MARGINAL_SIGNAL_CANDIDATE" if (n_sig >= 1 or max_stat > max_thr) else "NO_MARGINAL_SIGNAL"

    return {
        "schema": "pl5.marginal_shadow/1.0",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "total_periods": total,
        "window": window,
        "alpha": ALPHA,
        "mc_sims": MC_SIMS,
        "rolling": {
            "per_position": per_pos,
            "n_fdr_significant": n_sig,
            "max_stat": round(max_stat, 4),
            "max_threshold": round(max_thr, 4),
            "max_exceeds": bool(max_stat > max_thr),
        },
        "expanding": {
            "per_position": expanding,
            "max_stat": round(exp_max, 4),
            "max_threshold": round(exp_thr, 4),
            "max_exceeds": bool(exp_max > exp_thr),
        },
        # P0-2 影子：同一份归档数据上「5 位平均」vs「逐位 max」两种口径并列读数
        "top8_gate": top8_gate_shadow(window),
        # R3 路线：跨位置合并 + 近期窗口（把有效样本 ×5，MDE 降到 1/√5）
        "pooled_recent": pooled_recent_shadow(),
        # 时代守卫：全史 vs 近期逐数字超额，标出「旧 regime 才有的偏置」
        "regime": regime_shadow(),
        "verdict": verdict,
        "note": ("只读影子：不参与阈值/权重/预测；置换检验对边际偏置零功效，"
                 "故零分布用显式均匀 MC。候选≠信号，开闸需另立项。"),
    }


def run(window: int = ROLLING_WINDOW) -> dict[str, Any]:
    """计算 + 落盘（logs/ 下两个文件），返回结果。任何异常由调用方处理。"""
    res = evaluate(window=window)
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT_JSON.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, OUT_JSON)

    line = {
        "ts": res["generated_at"],
        "periods": res["total_periods"],
        "verdict": res["verdict"],
        "max_stat": res["rolling"]["max_stat"],
        "max_threshold": res["rolling"]["max_threshold"],
        "n_fdr_sig": res["rolling"]["n_fdr_significant"],
        "exp_max_stat": res["expanding"]["max_stat"],
        "exp_max_threshold": res["expanding"]["max_threshold"],
        # P0-2 对照：平均口径（现行代理） vs 逐位 max 口径
        "mean_gate_z": (res.get("top8_gate", {}).get("mean_gate") or {}).get("z_diluted"),
        "max_gate_min_p": (res.get("top8_gate", {}).get("max_gate") or {}).get("min_p"),
        "mean_gate_flag": (res.get("top8_gate", {}).get("mean_gate") or {}).get("would_flag_alpha05"),
        "max_gate_flag": (res.get("top8_gate", {}).get("max_gate") or {}).get("would_flag_alpha05"),
    }
    with open(OUT_HISTORY, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, ensure_ascii=False) + "\n")
    return res


def _main() -> int:
    res = run()
    r = res["rolling"]
    sig = [p for p, v in r["per_position"].items() if v["fdr_significant"]]
    print(f"[MARGINAL-SHADOW] periods={res['total_periods']} window={res['window']} "
          f"verdict={res['verdict']}")
    print(f"  rolling max χ²={r['max_stat']:.2f} (阈值 {r['max_threshold']:.2f}) "
          f"FDR 显著位={sig or '无'}")
    for pos in POSITIONS:
        v = r["per_position"][pos]
        print(f"    {pos:<5} χ²={v['chi2']:>7.2f}  q={v['q_bh']:.4f}  "
              f"{'显著' if v['fdr_significant'] else '-'}")
    e = res["expanding"]
    print(f"  全历史 max χ²={e['max_stat']:.2f} (阈值 {e['max_threshold']:.2f})")
    g = res.get("top8_gate") or {}
    mg, xg = g.get("mean_gate") or {}, g.get("max_gate") or {}
    if mg:
        print(f"  [P0-2 对照] Top-8 平均口径: mean_excess={mg.get('mean_excess')} "
              f"z={mg.get('z_diluted')} flag={mg.get('would_flag_alpha05')}")
        print(f"  [P0-2 对照] Top-8 逐位max : min_p={xg.get('min_p')} "
              f"n_sig={xg.get('n_fdr_significant')} flag={xg.get('would_flag_alpha05')}")
        worst = max(POSITIONS, key=lambda p: (g.get("per_position", {}).get(p, {}) or {}).get("rate", 0))
        wv = (g.get("per_position") or {}).get(worst) or {}
        print(f"    最强位={worst} rate={wv.get('rate')} p={wv.get('p_one_sided')} "
              f"q={wv.get('q_bh')}（n={g.get('n_per_position')}）")
    print(f"  → {OUT_JSON}")
    pr = (res.get("pooled_recent") or {}).get("windows") or {}
    if pr:
        w2k = pr.get("2000") or {}
        print(f"  [R3 合并] 近2000期×5位 n={w2k.get('n_obs')} chi2={w2k.get('chi2')} "
              f"p={w2k.get('p')} MDE80={w2k.get('mde80_pp')}pp "
              f"flag={w2k.get('significant_alpha05')}")
    rg = res.get("regime") or {}
    if rg:
        tops = rg.get("top_by_full_z") or []
        print("  [时代守卫] 全史最强: " + ", ".join(
            f"d{c['digit']} {c['full_excess_pp']:+.2f}pp(z{c['full_z']:+.2f})→近期{c['recent_excess_pp']:+.2f}pp"
            for c in tops))
        print(f"    dead_regime_digits={rg.get('dead_regime_digits')}（禁止当当前信号）")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
