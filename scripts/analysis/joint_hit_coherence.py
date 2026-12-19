#!/usr/bin/env python
"""多位置 Top-k 联合覆盖：依赖检验 + 偏差分解 + MEJ 校正（样本外）

回答四个问题，全部基于仓库内 Git 跟踪的真源（无需本地生产机）：

1) **位置间是否真的存在依赖**？——对 7794 期原始开奖做 10 组位置两两
   10×10 列联表 G 检验 + BH-FDR；同时看归档期命中指示变量的 φ 相关。
2) **联合过度自信来自哪里**？——用可加分解
   ``joint_q - joint_hit = (joint_q - Πp̂) + (Πp̂ - joint_hit)``
   把现行 ``cal_top8_all5`` 的偏差拆成「边际校准项」与「依赖项」。
3) **放大律是否成立**？——核对 amp_abs=∑_p Π_{r≠p} q̄_r 与实测
   marginal_gap/单位置偏差 的一致性。
4) **MEJ（边际指数校正）能否改善样本外联合置信**？——walk-forward：
   每期只用该期之前的数据重拟合 isotonic 与 MEJ 指数，比较四个估计量的
   Brier / LogLoss：现行连乘 / MEJ / 直接经验频率（Jeffreys）/ 二者 EB 凸组合。

口径与纪律：
- 排序一律用**原始** fused_probs（与生产一致：校准只改置信口径不改排序）；
- 所有参数（isotonic knots、MEJ 指数、直接频率、凸权重）只用 test 期之前数据；
- 报告差值给配对 bootstrap 95% CI；样本期数如实打印（当前 ~96 期，功效有限）。

用法：python scripts/analysis/joint_hit_coherence.py
产物：logs/joint_coherence/joint_coherence_<date>.{json,md}（logs/ 不入库）
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.models.joint_hit_coherence import (  # noqa: E402
    POSITIONS,
    amplification_decomposition,
    estimate_marginal_exponents,
    hit_dependence,
    joint_probability_mej,
    poisson_binomial_pmf,
    ranked_probability_score,
)

ARCHIVE = ROOT / "data" / "archive" / "prediction_archive.json"
HISTORY = ROOT / "data" / "raw" / "pl5_history.txt"
OUT_DIR = ROOT / "logs" / "joint_coherence"
TOP_K = 8
MIN_TRAIN = 20  # MEJ/直接频率需要的最小历史期数
BOOT = 2000
RNG = np.random.default_rng(20261219)


# ── 数据装载 ────────────────────────────────────────────────────────────
def load_archive() -> list[tuple[int, dict[str, list[float]], dict[str, int]]]:
    arch = json.loads(ARCHIVE.read_text(encoding="utf-8"))
    rows = []
    for rec in arch.values():
        if not (rec.get("reconciled") and rec.get("actual")):
            continue
        preds = rec.get("predictions") or {}
        fps = {p: (preds.get(p) or {}).get("fused_probs") or [] for p in POSITIONS}
        if not all(len(fps[p]) >= 10 for p in POSITIONS):
            continue
        try:
            actual = {p: int(rec["actual"][p]) for p in POSITIONS}
        except (KeyError, TypeError, ValueError):
            continue
        rows.append((int(rec["period"]), fps, actual))
    rows.sort(key=lambda r: r[0])
    return rows


def load_history() -> np.ndarray:
    draws = []
    for line in HISTORY.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split()
        if len(parts) < 7:
            continue
        try:
            draws.append([int(x) for x in parts[2:7]])
        except ValueError:
            continue
    return np.asarray(draws, dtype=int)


def topk_set(probs: Sequence[float], k: int = TOP_K) -> set[int]:
    arr = np.asarray(probs[:10], dtype=float)
    return set(np.argsort(-arr)[:k].tolist())


# ── 依赖检验（开奖层）────────────────────────────────────────────────────
def pairwise_g_test(draws: np.ndarray) -> list[dict[str, float]]:
    from scipy import stats

    n = len(draws)
    out = []
    for i in range(5):
        for j in range(i + 1, 5):
            tab = np.zeros((10, 10), dtype=float)
            for row in draws:
                tab[row[i], row[j]] += 1.0
            exp = np.outer(tab.sum(axis=1), tab.sum(axis=0)) / tab.sum()
            mask = tab > 0
            g = 2.0 * float(np.sum(tab[mask] * np.log(tab[mask] / exp[mask])))
            p = float(stats.chi2.sf(g, 81))
            out.append({"pair": f"{POSITIONS[i]}-{POSITIONS[j]}", "g": round(g, 2), "p": p, "n": n})
    # BH-FDR
    ps = np.array([r["p"] for r in out])
    order = np.argsort(ps)
    m = len(ps)
    q = np.empty(m)
    prev = 1.0
    for rank, idx in enumerate(reversed(order), start=1):
        val = min(prev, ps[idx] * m / (m - rank + 1))
        q[idx] = val
        prev = val
    for r, qv in zip(out, q, strict=True):
        r["q_bh"] = round(float(qv), 4)
    return out


# ── 滚动校准 ────────────────────────────────────────────────────────────
def rolling_calibrated_rows(rows, min_periods: int) -> tuple[list[int], np.ndarray, np.ndarray]:
    """walk-forward：每期只用之前数据拟合 isotonic，产出 OOS 的 q 行与命中行。

    Returns:
        (periods, q_rows, hit_rows)，仅包含可评估的测试期。
    """
    from sklearn.isotonic import IsotonicRegression

    periods: list[int] = []
    q_rows: list[list[float]] = []
    hit_rows: list[list[int]] = []
    for idx, (period, fps, actual) in enumerate(rows):
        hist = rows[:idx]
        if len(hist) < min_periods:
            continue
        q_row, hit_row = [], []
        ok = True
        for pos in POSITIONS:
            xs = np.array([v for _, hf, _ in hist for v in hf[pos][:10]], dtype=float)
            ys = np.array(
                [1.0 if d == aa[pos] else 0.0 for _, hf, aa in hist for d in range(10)],
                dtype=float,
            )
            if xs.size < 50:
                ok = False
                break
            ir = IsotonicRegression(out_of_bounds="clip")
            ir.fit(xs, ys)
            cal = np.clip(ir.predict(np.asarray(fps[pos][:10], dtype=float)), 0.0, 1.0)
            q_row.append(float(min(1.0, np.sort(cal)[-TOP_K:].sum())))
            hit_row.append(1 if actual[pos] in topk_set(fps[pos]) else 0)
        if not ok:
            continue
        periods.append(period)
        q_rows.append(q_row)
        hit_rows.append(hit_row)
    return periods, np.asarray(q_rows, dtype=float), np.asarray(hit_rows, dtype=float)


# ── 估计量 ──────────────────────────────────────────────────────────────
def direct_frequency(hits: np.ndarray, j: int) -> float:
    """Jeffreys 平滑的直接全中频率（只用 j 之前的期）。"""
    past = hits[:j].prod(axis=1)
    n = past.size
    return float((past.sum() + 0.5) / (n + 1.0))


def eb_blend(p_mej: float, p_direct: float, q_prev: np.ndarray, y_prev: np.ndarray) -> tuple[float, float]:
    """在历史期上网格搜索凸权重 w：min Σ (w·MEJ + (1-w)·direct − y)²。"""
    best_w, best_sse = 0.5, None
    for w in np.linspace(0.0, 1.0, 21):
        pred = w * q_prev + (1.0 - w) * y_prev.mean()
        sse = float(np.sum((pred - y_prev) ** 2))
        if best_sse is None or sse < best_sse:
            best_w, best_sse = float(w), sse
    return float(best_w * p_mej + (1.0 - best_w) * p_direct), best_w


def brier(pred: np.ndarray, obs: np.ndarray) -> float:
    return float(np.mean((pred - obs) ** 2))


def logloss(pred: np.ndarray, obs: np.ndarray) -> float:
    p = np.clip(pred, 1e-6, 1 - 1e-6)
    return float(-np.mean(obs * np.log(p) + (1 - obs) * np.log(1 - p)))


def paired_bootstrap(
    pred_new: np.ndarray, pred_base: np.ndarray, obs: np.ndarray, n_boot: int = BOOT
) -> tuple[float, float, float]:
    """配对 bootstrap：逐期平方误差之差 (new−obs)² − (base−obs)² 的均值与 95% CI。

    返回 (ΔMSE, 2.5%, 97.5%)；ΔMSE < 0 表示新估计量更优。
    """
    d = (pred_new - obs) ** 2 - (pred_base - obs) ** 2
    idx = RNG.integers(0, d.size, size=(n_boot, d.size))
    means = d[idx].mean(axis=1)
    return float(d.mean()), float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def main() -> int:
    rows = load_archive()
    if not rows:
        print("归档无可用期（需 reconciled + fused_probs）")
        return 1
    draws = load_history()
    periods, q, x = rolling_calibrated_rows(rows, MIN_TRAIN)
    n = len(periods)

    print(f"归档可用期: {len(rows)}（{rows[0][0]}–{rows[-1][0]}）；"
          f"walk-forward 可评估期: {n}（{periods[0] if n else '-'}–{periods[-1] if n else '-'}）")
    print(f"原始开奖样本: {len(draws)} 期")

    result: dict[str, object] = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "archive_periods": len(rows),
        "walk_forward_periods": n,
        "history_draws": int(len(draws)),
    }

    # 1) 依赖检验（开奖层）
    gtest = pairwise_g_test(draws) if len(draws) > 0 else []
    result["digit_pairwise_g"] = gtest
    print("\n[1] 位置两两 10×10 列联表 G 检验（df=81，BH-FDR）")
    for r in gtest:
        print(f"    {r['pair']}: G={r['g']:.1f} p={r['p']:.3f} q_bh={r['q_bh']:.3f}")
    sig = sum(1 for r in gtest if r["q_bh"] < 0.05)
    print(f"    FDR 显著对数: {sig}/10")

    if n >= 5:
        # 2) 三分解（全 OOS 期）
        dec = amplification_decomposition(q, x)
        result["decomposition"] = dec
        print("\n[2] 联合过度自信三分解（walk-forward OOS）")
        print(f"    期数 n={int(dec['n'])}  连乘均值={dec['joint_q']:.4f}  "
              f"实测边际独立基准={dec['joint_indep']:.4f}  实测全中率={dec['joint_hit']:.4f}")
        print(f"    总偏差={dec['total_gap']:+.4f} = 边际校准项 {dec['marginal_gap']:+.4f} "
              f"+ 依赖项 {dec['dependence_gap']:+.4f}（SE {dec['dependence_se']:.4f}, z={dec['dependence_z']:+.2f}）")
        print(f"    放大因子: 绝对 {dec['amp_abs']:.2f}×（k·q^(k-1) 口径）/ 相对 {dec['amp_rel']:.0f}×")
        print(f"    各位置 q̄={dec['q_mean']}  p̂={dec['p_hat']}")

        dep = hit_dependence(q, x)
        result["hit_dependence"] = dep
        print(f"    命中指示 φ: max|φ|={dep.get('max_abs_phi')}（噪声尺度 {dep.get('noise_scale')}）")

        # 3) 命中数分布（独立泊松二项 vs 实测）
        k_emp = np.bincount(x.sum(axis=1).astype(int), minlength=6) / n
        pmf_rows = [poisson_binomial_pmf(row) for row in q]
        k_ind = np.mean(pmf_rows, axis=0)
        rps_ind = float(np.mean([ranked_probability_score(pmf_rows[i], int(x[i].sum())) for i in range(n)]))
        rps_emp = float(np.sum((np.cumsum(k_emp) - np.cumsum(k_ind))[:5] ** 2) / 5)
        result["k_distribution"] = {
            "emp": [round(float(v), 4) for v in k_emp],
            "indep": [round(float(v), 4) for v in k_ind],
            "rps_pointwise_mean": round(rps_ind, 6),
            "rps_emp_vs_indep": round(rps_emp, 6),
        }
        print("\n[3] 命中数 K 分布（0..5）")
        print(f"    实测   {np.round(k_emp, 4).tolist()}")
        print(f"    独立   {np.round(k_ind, 4).tolist()}")
        print(f"    逐期 RPS 均值={rps_ind:.5f}；整体 RPS={rps_emp:.5f}")

        # 4) 四个估计量的样本外比较
        y = x.prod(axis=1)
        pred_a = q.prod(axis=1)
        pred_b = np.full(n, np.nan)
        pred_c = np.full(n, np.nan)
        pred_d = np.full(n, np.nan)
        weights: list[float] = []
        s_hist: list[list[float]] = []
        for j in range(n):
            if j < MIN_TRAIN:
                continue
            s, _ = estimate_marginal_exponents(q[:j], x[:j])
            s_hist.append([round(float(v), 3) for v in s])
            pred_b[j] = joint_probability_mej(q[j], s)
            pred_c[j] = direct_frequency(x, j)
            mej_past = np.array([joint_probability_mej(q[i], s) for i in range(j)])
            pred_d[j], w = eb_blend(pred_b[j], pred_c[j], mej_past, y[:j])
            weights.append(w)
        mask = ~np.isnan(pred_b)
        ev = {
            "n": int(mask.sum()),
            "current_product": {
                "brier": round(brier(pred_a[mask], y[mask]), 6),
                "logloss": round(logloss(pred_a[mask], y[mask]), 6),
                "mean_pred": round(float(pred_a[mask].mean()), 4),
            },
            "mej": {
                "brier": round(brier(pred_b[mask], y[mask]), 6),
                "logloss": round(logloss(pred_b[mask], y[mask]), 6),
                "mean_pred": round(float(pred_b[mask].mean()), 4),
            },
            "direct_freq": {
                "brier": round(brier(pred_c[mask], y[mask]), 6),
                "logloss": round(logloss(pred_c[mask], y[mask]), 6),
                "mean_pred": round(float(pred_c[mask].mean()), 4),
            },
            "eb_blend": {
                "brier": round(brier(pred_d[mask], y[mask]), 6),
                "logloss": round(logloss(pred_d[mask], y[mask]), 6),
                "mean_pred": round(float(pred_d[mask].mean()), 4),
            },
            "realized_joint": round(float(y[mask].mean()), 4),
            "eb_weight_mean": round(float(np.mean(weights)), 3) if weights else None,
            "mej_exponents_last": s_hist[-1] if s_hist else None,
            "mej_exponents_mean": (
                [round(float(np.mean([s[i] for s in s_hist])), 3) for i in range(5)] if s_hist else None
            ),
        }
        # 配对 bootstrap（逐期平方误差差）：MEJ / direct / blend vs 现行
        for name, arr in (("mej", pred_b), ("direct_freq", pred_c), ("eb_blend", pred_d)):
            d, lo, hi = paired_bootstrap(arr[mask], pred_a[mask], y[mask])
            ev[f"bootstrap_mse_{name}_minus_current"] = {
                "delta": round(d, 6), "ci95": [round(lo, 6), round(hi, 6)],
                "better": bool(hi < 0),
            }
        result["estimators"] = ev

        print(f"\n[4] 联合置信估计量样本外比较（n={ev['n']}，越低越好）")
        print(f"    {'估计量':<16}{'Brier':>10}{'LogLoss':>10}{'预测均值':>10}")
        for key, label in (
            ("current_product", "现行连乘"),
            ("mej", "MEJ 指数校正"),
            ("direct_freq", "直接频率(Jeffreys)"),
            ("eb_blend", "EB 凸组合"),
        ):
            v = ev[key]
            print(f"    {label:<16}{v['brier']:>10.5f}{v['logloss']:>10.5f}{v['mean_pred']:>10.4f}")
        print(f"    实测全中率={ev['realized_joint']}；EB 平均权重 w(MEJ)={ev['eb_weight_mean']}")
        print(f"    MEJ 指数（最近/均值）={ev['mej_exponents_last']} / {ev['mej_exponents_mean']}")
        for name in ("mej", "direct_freq", "eb_blend"):
            b = ev[f"bootstrap_mse_{name}_minus_current"]
            print(f"    ΔMSE({name} − current) = {b['delta']:+.5f}  95%CI [{b['ci95'][0]:+.5f}, {b['ci95'][1]:+.5f}]"
                  f" {'✔显著更优' if b['better'] else '↔ 噪声内'}")

        # 生产口径对照（用生产 calibration_matrix.json，非 OOS）
        prod_path = ROOT / "models" / "calibration_matrix.json"
        if prod_path.exists():
            from src.core.models.calibration_matrix import CalibrationMatrix

            cm = CalibrationMatrix.load(prod_path, max_age_days=None)
            if cm is not None:
                q_prod, x_prod = [], []
                for _, fps, actual in rows:
                    row_q = []
                    for p in POSITIONS:
                        cal = cm.calibrate_probs(p, fps[p])
                        if cal is None:
                            row_q = []
                            break
                        row_q.append(float(min(1.0, np.sort(np.asarray(cal))[-TOP_K:].sum())))
                    if not row_q:
                        continue
                    q_prod.append(row_q)
                    x_prod.append([1 if actual[p] in topk_set(fps[p]) else 0 for p in POSITIONS])
                dec_prod = amplification_decomposition(np.asarray(q_prod), np.asarray(x_prod))
                result["production_insample"] = dec_prod
                print("\n[5] 生产矩阵（in-sample 口径，仅供对照）")
                print(f"    n={int(dec_prod['n'])} 连乘={dec_prod['joint_q']:.4f} "
                      f"独立基准={dec_prod['joint_indep']:.4f} 实测={dec_prod['joint_hit']:.4f} "
                      f"总偏差={dec_prod['total_gap']:+.4f}")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_json = OUT_DIR / f"joint_coherence_{datetime.now().strftime('%Y-%m-%d')}.json"
    out_json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已写出: {out_json.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
