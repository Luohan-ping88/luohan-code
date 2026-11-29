"""分片齐性 + 等价性审计 —— 固化 2026-10-30 会话的两次方法纠错。

## 背景

客户指出「i.i.d. 检验一律把数据拉到足够长做平均」。实测证实：200 期 +5pp 的局部偏移，
池化后仅剩 0.129pp，检出率 **0.000**。所以必须分片。

但在实现过程中踩了两个坑，本模块把修正后的做法固化，防止重犯：

### 坑一：自指分片（同义反复）

用「5 位和值」「奇数个数」做分片时，G 高达 1597–1908、15 项全过 FDR。
但和值/奇偶计数**本身包含被检验的那一位** ——「和值大的期 wan 位偏大」是定义上的必然。
⇒ 本模块的内部结构分片**一律 leave-one-out**（排除当前位后再算和/计数）。

### 坑二：极值统计量的样本量依赖

`D = max|p_seg − p_global|` 是极值统计量，分片越小越膨胀（k=60 时 D_p95 达 16pp），
据此判「等价」会得出统计假象。
⇒ 本模块的等价性检验**固定分片样本量**，并用 i.i.d. 零分布对照，而不是用可变 k。

## 提供

- `g_test` / `bh_fdr`：齐性检验与多重校正
- `scan_time` / `scan_intrinsic`：两类分片方案族
- `equivalence`：固定分片下的观测偏离 vs 零分布（回答「最坏偏离多大」）
- `main`：CLI，输出 JSON

纯只读，不接主链。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from scipy import stats

POSITIONS = ("wan", "qian", "bai", "shi", "ge")
DIGITS = 10
MIN_EXPECTED = 5.0


# ---------------------------------------------------------------- 基础统计


def contingency(values: np.ndarray, labels: np.ndarray) -> np.ndarray:
    """构造 (分片 × 数字) 计数矩阵。"""
    uniq = np.unique(labels)
    table = np.zeros((len(uniq), DIGITS), dtype=float)
    for i, lab in enumerate(uniq):
        table[i] = np.bincount(values[labels == lab].astype(int), minlength=DIGITS)
    return table


def g_test(table: np.ndarray) -> dict[str, Any]:
    """
    似然比（G）齐性检验。

    Returns:
        valid=True 时含 G/df/p/min_expected/n；期望计数不足时 valid=False 并给 reason。
    """
    table = table[table.sum(axis=1) > 0]
    if table.shape[0] < 2:
        return {"valid": False, "reason": "segments<2"}
    rs = table.sum(axis=1, keepdims=True)
    cs = table.sum(axis=0, keepdims=True)
    n = table.sum()
    expected = rs @ cs / n
    min_exp = float(expected.min())
    if min_exp < MIN_EXPECTED:
        return {"valid": False, "reason": f"min_expected={min_exp:.2f}<{MIN_EXPECTED}"}
    with np.errstate(divide="ignore", invalid="ignore"):
        term = np.where(table > 0, table * np.log(table / expected), 0.0)
    g = float(2.0 * term.sum())
    df = (table.shape[0] - 1) * (table.shape[1] - 1)
    return {
        "valid": True,
        "G": round(g, 3),
        "df": int(df),
        "p": float(stats.chi2.sf(g, df)),
        "min_expected": round(min_exp, 3),
        "n": int(n),
    }


def bh_fdr(pvals: Iterable[float], q: float = 0.05) -> list[bool]:
    """Benjamini-Hochberg。返回每条检验是否拒绝。"""
    p = list(pvals)
    m = len(p)
    if m == 0:
        return []
    order = np.argsort(p)
    thr = q * (np.arange(1, m + 1)) / m
    passed = np.asarray(p)[order] <= thr
    reject = np.zeros(m, dtype=bool)
    if passed.any():
        k = int(np.max(np.where(passed)[0]) + 1)
        reject[order[:k]] = True
    return reject.tolist()


# ---------------------------------------------------------------- 分片方案


def time_labels(n: int, k: int) -> np.ndarray:
    """把 n 个观测均分为 k 段。"""
    seg = n // k
    if seg < 1:
        raise ValueError(f"n={n} 无法分为 {k} 段")
    return np.repeat(np.arange(k), [seg] * (k - 1) + [n - seg * (k - 1)])


def sliding_labels(n: int, w: int, step: int | None = None) -> np.ndarray:
    """滑动窗口标签，未覆盖处为 -1。"""
    step = step or max(w // 2, 1)
    labels = np.full(n, -1, dtype=int)
    for i, start in enumerate(range(0, n - w + 1, step)):
        labels[start : start + w] = i
    return labels


def self_reference_guard(pos_values: np.ndarray, labels: np.ndarray) -> dict[str, Any]:
    """
    自指分片诊断（**仅能识别完全依赖，无法识别部分依赖**）。

    若 labels 几乎完全由 pos_values 决定（同一取值只对应一个标签），
    说明分片用到了被检验变量本身 ⇒ 齐性检验是同义反复。

    ⛔ 重要局限：自指是「标签的构造方式」的属性，不是数据属性。
    像「5 位和值」这类**部分依赖**（和值 = 被检验位 + 其余位）无法靠数据检出来 ——
    purity 不会接近 1，但检验照样是同义反复。
    所以本函数只作诊断辅助，**真正的防线是 API 结构**：
    `scan_intrinsic()` 只接受 df + 位置，内部自己调 `leave_one_out()`，
    调用方没有机会传入自己的和值/计数。

    Returns:
        {"self_referential": bool, "purity": float}
    """
    if len(pos_values) != len(labels):
        raise ValueError("长度不一致")
    purity_terms = []
    for d in np.unique(pos_values):
        sel = pos_values == d
        if sel.sum() < 30:
            continue
        _, counts = np.unique(labels[sel], return_counts=True)
        purity_terms.append(counts.max() / sel.sum())
    purity = float(np.mean(purity_terms)) if purity_terms else 1.0
    return {"self_referential": purity > 0.95, "purity": round(purity, 4)}


def leave_one_out(df: Any, exclude: str) -> tuple[np.ndarray, np.ndarray]:
    """
    排除 exclude 位后，其余 4 位的和、奇数个数、大数(>=5)个数。

    ⛔ 内部结构分片必须用这个，不能直接用「5 位和值」——后者含被检验位本身。
    """
    others = [p for p in POSITIONS if p != exclude]
    total = np.zeros(len(df), dtype=int)
    odd = np.zeros(len(df), dtype=int)
    big = np.zeros(len(df), dtype=int)
    for p in others:
        v = np.asarray(df[p]).astype(int)
        total += v
        odd += v % 2
        big += (v >= 5).astype(int)
    return total, odd


def scan_time(values: np.ndarray, scheme_name: str = "time") -> list[dict[str, Any]]:
    """时间/滑动窗口分片扫描。"""
    n = len(values)
    out: list[dict[str, Any]] = []
    for k in (2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 25, 30, 40, 50, 60):
        if n // k < 100:
            continue
        res = g_test(contingency(values, time_labels(n, k)))
        out.append({"scheme": f"{scheme_name}_k{k:02d}", "n_segments": k, **res})
    for w in (200, 300, 500, 800, 1000, 1500, 2000):
        lab = sliding_labels(n, w)
        mask = lab >= 0
        if mask.sum() < 200:
            continue
        res = g_test(contingency(values[mask], lab[mask]))
        out.append({"scheme": f"{scheme_name}_sliding_w{w}", "n_segments": int(lab.max() + 1), **res})
    return out


def scan_intrinsic(df: Any, pos: str, values: np.ndarray,
                   prev_values: np.ndarray | None = None) -> list[dict[str, Any]]:
    """
    内在结构分片扫描。

    ⛔ 安全设计：**签名里不接受外部 sum/odd 数组**，LOO 标签由内部 `leave_one_out()`
    构造，调用方在结构上没有机会传入「5 位和值」这类自指标签。
    （2026-10-30 曾因外部传入含被检验位的和值，跑出 15 项假 FDR 拒绝。）

    Args:
        df: 含 5 位开奖数据的表（需支持 df[位置] 与 len(df)）。
        pos: 被检验的位置名。
        values: 被检验位的取值序列。
        prev_values: 上期同位的取值（用于 lag-1 与重复旗标），可为 None。
    """
    if pos not in POSITIONS:
        raise ValueError(f"非法位置 {pos!r}")

    loo_sum, loo_odd = leave_one_out(df, pos)

    full_sum = np.zeros(len(df), dtype=int)
    for p in POSITIONS:
        full_sum += np.asarray(df[p]).astype(int)
    # 诊断：若内部 LOO 与「5 位和值」混淆（实现被改错），此处会失效
    if not np.array_equal(loo_sum + np.asarray(values).astype(int), full_sum):
        raise ValueError("leave_one_out 与全位和值不闭合，实现可能已损坏")

    out: list[dict[str, Any]] = []

    sum_bucket = np.digitize(loo_sum, [10, 15, 20, 25, 30])
    out.append({"scheme": "loo_sum_bucket", **g_test(contingency(values, sum_bucket))})
    out.append({"scheme": "loo_odd_count", **g_test(contingency(values, loo_odd))})

    if prev_values is not None and len(prev_values) == len(values):
        keep = ~np.isnan(np.asarray(prev_values).astype(float))
        v = values[keep].astype(int)
        pv = np.asarray(prev_values)[keep].astype(int)
        out.append({"scheme": "lag1_condition", **g_test(contingency(v, pv))})
        out.append({"scheme": "repeat_flag", **g_test(contingency(v, (v == pv).astype(int)))})

    return out


# ---------------------------------------------------------------- 等价性


def max_local_deviation(values: np.ndarray, labels: np.ndarray) -> float:
    """D = max over (分片, 数字) |p̂_seg,d − p̂_global,d|（单位 pp）。"""
    segs = np.unique(labels)
    n = len(values)
    glob = np.bincount(values.astype(int), minlength=DIGITS) / n
    best = 0.0
    for s in segs:
        v = values[labels == s]
        if len(v) < 30:
            continue
        p = np.bincount(v.astype(int), minlength=DIGITS) / len(v)
        best = max(best, float(np.abs(p - glob).max()))
    return best * 100.0


def equivalence(values: np.ndarray, seg_size: int, reps: int = 400,
                seed: int = 20261030) -> dict[str, Any]:
    """
    固定分片大小的等价性对照。

    ⛔ 分片大小必须固定（本函数强制），否则 D 受极值统计量的小样本膨胀污染。

    Returns:
        D_obs_max / D_null 的中位与 95% 分位 / 超零分片数 / verdict。
        verdict ∈ {"无结构证据", "边界内", "待追"}，**不产出否决型裁定**。
    """
    n = len(values)
    if seg_size < 200:
        raise ValueError("seg_size 过小（<200），极值统计量会失真")
    n_seg = n // seg_size
    if n_seg < 3:
        raise ValueError(f"分片数不足：{n_seg}")

    glob_p = np.bincount(values.astype(int), minlength=DIGITS) / n
    # ⛔ 每段必须与**全局**频率比较；不能把切片单独传给 max_local_deviation
    #    （那样 glob 会退化成该段自身频率，偏离恒为 0）
    d_obs = np.empty(n_seg, dtype=float)
    for s in range(n_seg):
        seg = values[s * seg_size : (s + 1) * seg_size].astype(int)
        p = np.bincount(seg, minlength=DIGITS) / len(seg)
        d_obs[s] = float(np.abs(p - glob_p).max()) * 100.0

    rng = np.random.default_rng(seed)
    null_max = np.empty(reps)
    for b in range(reps):
        best = 0.0
        for _ in range(n_seg):
            p = rng.multinomial(seg_size, glob_p) / seg_size
            best = max(best, float(np.abs(p - glob_p).max()) * 100.0)
        null_max[b] = best

    null_med = float(np.median(null_max))
    null_p95 = float(np.percentile(null_max, 95))
    obs_max = float(d_obs.max())

    if obs_max <= null_med:
        verdict = "无结构证据"
    elif obs_max <= null_p95:
        verdict = "边界内"
    else:
        verdict = "待追"

    return {
        "seg_size": seg_size,
        "n_segments": n_seg,
        "D_obs_median_pp": round(float(np.median(d_obs)), 3),
        "D_obs_max_pp": round(obs_max, 3),
        "D_null_median_pp": round(null_med, 3),
        "D_null_p95_pp": round(null_p95, 3),
        "ratio_obs_over_null_median": round(obs_max / max(null_med, 1e-9), 3),
        "n_segments_exceeding_null_p95": int((d_obs > null_p95).sum()),
        "verdict": verdict,
    }


# ---------------------------------------------------------------- CLI


def build_draws(csv_path: Path) -> Any:
    """读取开奖数据（需要 pandas）。"""
    import pandas as pd

    df = pd.read_csv(csv_path)
    for p in POSITIONS:
        df[p] = pd.to_numeric(df[p], errors="coerce")
    return df.dropna(subset=list(POSITIONS)).reset_index(drop=True)


def run_all(csv_path: Path, out_path: Path) -> dict[str, Any]:
    """完整审计：时间分片 + 内在结构分片 + 等价性。"""
    df = build_draws(csv_path)
    n = len(df)
    results: dict[str, Any] = {"n_periods": n, "by_position": {}}

    for pos in POSITIONS:
        v = df[pos].to_numpy().astype(int)
        prev = np.concatenate([[np.nan], v[:-1]])

        tests = scan_time(v) + scan_intrinsic(df, pos, v, prev)
        pool = [t for t in tests if t.get("valid")]
        rej = bh_fdr([t["p"] for t in pool], q=0.05)
        for t, f in zip(pool, rej):
            t["fdr_reject"] = bool(f)

        results["by_position"][pos] = {
            "n_tests": len(pool),
            "n_fdr_reject": int(sum(rej)),
            "equivalence": [equivalence(v, s) for s in (500, 1000, 2000)],
            "top5_by_p": sorted(pool, key=lambda x: x["p"])[:5],
        }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    return results


def main() -> int:
    root = Path(__file__).resolve().parents[3]
    csv_path = root / "data" / "processed" / "pl5_processed.csv"
    out_path = root / ".tmp" / "segmentation_equivalence_result.json"
    if not csv_path.exists():
        print(f"[跳过] 数据文件不存在: {csv_path}")
        return 1
    res = run_all(csv_path, out_path)
    print(f"[数据] {res['n_periods']} 期")
    for pos, r in res["by_position"].items():
        eq = r["equivalence"]
        ratios = [e["ratio_obs_over_null_median"] for e in eq]
        print(f"  {pos:5s} 检验={r['n_tests']:3d} FDR拒绝={r['n_fdr_reject']} "
              f"比值={ratios} 判读={[e['verdict'] for e in eq]}")
    print(f"[输出] {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
