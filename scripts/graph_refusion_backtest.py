#!/usr/bin/env python
"""
图谱重融合离线回测台 (graph_refusion_backtest)
================================================
目的：用可证伪实验回答"知识图谱的模型×位置归因加权，能否提升 Top-8 OOS 命中率"。

两种模式：
  --mode replay   (默认，立即出结果)
      用 7684 期真实开奖，walk-forward 重建 6 个彼此有差异的统计打分器，
      验证"图谱式技能加权"是否优于 等权 / 动态加权。纯 numpy，无重型模型。
  --mode real     (今夜 22:00 起管线落盘后可用)
      读取 data/archive/raw_model_scores.jsonl 中管线真实的 6 模型原始概率向量，
      用图谱 capability2_attribution 的 model_position_hit_matrix 重融合，量 delta。

纪律：walk-forward（模型只看 τ 之前数据），二项检验 + FDR-BH 多重校正，
      Top-8 命中以"真实开奖数字 ∈ 融合 Top-8"为准。绝不 peek 未来。
"""

import argparse
import json
import logging  # noqa: F401  # O-32 保留历史导入
import sqlite3
import sys

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
from datetime import datetime
from pathlib import Path
from pathlib import Path as _p5_Path

import numpy as np

_p5_root = _p5_Path(__file__).resolve().parents[1]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

HISTORY = ROOT / "data" / "raw" / "pl5_history.txt"
RAW_SCORES = ROOT / "data" / "archive" / "raw_model_scores.jsonl"
KG_DB = ROOT / "knowledge_graph" / "graph.db"
MODELS = ["p_stacking", "p_hmm", "p_copula", "p_bsts", "p_mamba", "p_itransformer"]
POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


# ----------------------------------------------------------------------------
# 数据加载
# ----------------------------------------------------------------------------
def load_digits():
    lines = HISTORY.read_text(encoding="utf-8", errors="ignore").splitlines()
    periods, rows = [], []
    for ln in lines:
        parts = ln.split()
        if len(parts) < 8:
            continue
        per = parts[0]
        try:
            int(per)
        except ValueError:
            get_logger(__name__).warning('[silent-except] scripts/graph_refusion_backtest.py:L53 in load_digits: ValueError 异常被静默吞掉，已留痕', exc_info=True)
            continue
        try:
            digs = [int(x) for x in parts[2:7]]
        except ValueError:
            get_logger(__name__).warning('[silent-except] scripts/graph_refusion_backtest.py:L57 in load_digits: ValueError 异常被静默吞掉，已留痕', exc_info=True)
            continue
        if len(digs) != 5:
            continue
        periods.append(int(per))
        rows.append(digs)
    periods = np.array(periods)
    D = np.array(rows, dtype=np.int64)  # (N,5)
    order = np.argsort(periods)
    return periods[order], D[order]


# ----------------------------------------------------------------------------
# replay：6 个廉价但彼此有差异的统计打分器（walk-forward，只看 <τ）
# 返回 S[m, τ, pos, digit] 分数（未归一）；用前缀和 O(1) 取窗口。
# ----------------------------------------------------------------------------
def build_scorers(D):
    N, P = D.shape
    # 频次数组前缀和： pref[pos][digit][τ] = count(digit) for index < τ
    pref = np.zeros((P, 10, N + 1), dtype=np.int64)
    for pos in range(P):
        for d in range(10):
            c = (D[:N, pos] == d).cumsum()
            pref[pos, d, 1:] = c
    # 1阶转移前缀和： t1[pos][a][b][τ] = count(D[t-1]=a, D[t]=b) for t<τ
    t1 = np.zeros((P, 10, 10, N + 1), dtype=np.int64)
    # 2阶转移： t2[pos][a][b][τ]  (prev2=a, prev1=b) 这里 a,b 合成 100 态
    t2 = np.zeros((P, 100, 10, N + 1), dtype=np.int64)
    # 跨位条件：cpos[pos][other][v][τ] = count(D[t-1,other]=v, D[t,pos]=d)
    cpos = np.zeros((P, P, 10, 10, N + 1), dtype=np.int64)
    for t in range(1, N):
        for pos in range(P):
            a, b = D[t - 1, pos], D[t, pos]
            t1[pos, a, b, t + 1] += 1
            if t >= 2:
                a2 = D[t - 2, pos]
                t2[pos, a2 * 10 + a, b, t + 1] += 1
            for oth in range(P):
                if oth == pos:
                    continue
                v = D[t - 1, oth]
                cpos[pos, oth, v, b, t + 1] += 1
    # 衰减前缀和：dec[pos][digit][τ] = Σ_{t<τ} λ^(τ-1-t) * 1{D[t,pos]=digit}
    lam = 0.92
    dec = np.zeros((P, 10, N + 1), dtype=np.float64)
    for t in range(N):
        for pos in range(P):
            d = D[t, pos]
            dec[pos, :, t + 1] = dec[pos, :, t] * lam
            dec[pos, d, t + 1] += 1.0

    def score(tau, pos):
        # tau: 目标索引；模型只用 index < tau
        idx = tau  # 前缀和索引
        out = np.zeros((6, 10), dtype=np.float64)
        # 0 短窗频率 W=20
        w = 20
        lo = max(0, idx - w)
        cnt = pref[pos, :, idx] - pref[pos, :, lo]
        out[0] = cnt + 0.5
        # 1 长窗频率 W=200
        lo2 = max(0, idx - 200)
        cnt2 = pref[pos, :, idx] - pref[pos, :, lo2]
        out[1] = cnt2 + 0.5
        # 2 1阶马尔可夫：context = D[tau-1,pos]
        a = D[idx - 1, pos]
        out[2] = t1[pos, a, :, idx] + 0.5
        # 3 2阶马尔可夫：context = (D[tau-2],D[tau-1])
        if idx >= 2:
            a2 = D[idx - 2, pos]
            out[3] = t2[pos, a2 * 10 + a, :, idx] + 0.5
        else:
            out[3] = out[1]
        # 4 衰减
        out[4] = dec[pos, :, idx - 1] + 0.5
        # 5 跨位条件：取与 pos 相关性最低的另一位作 context（避免自相关噪声）
        best_oth, best_corr = -1, 1.0
        for oth in range(P):
            if oth == pos:
                continue
            corr = np.corrcoef(D[:idx, pos].astype(float), D[:idx, oth].astype(float))[0, 1]
            if not np.isnan(corr) and abs(corr) < best_corr:
                best_corr, best_oth = abs(corr), oth
        v = D[idx - 1, best_oth]
        out[5] = cpos[pos, best_oth, v, :, idx] + 0.5
        return out

    return score


def top8_from_score(s):
    return set(np.argsort(s)[::-1][:8].tolist())


def fusion_hit(D, score_fn, weight_mode, trailing=100, warmup=210):
    N, P = D.shape
    # 第一遍：计算每个 τ 每模型自身 Top8 命中，存 H[m,pos,τ]
    H = np.zeros((6, P, N), dtype=np.int8)
    for tau in range(warmup, N):
        for pos in range(P):
            S = score_fn(tau, pos)
            for m in range(6):
                t8 = top8_from_score(S[m])
                H[m, pos, tau] = 1 if D[tau, pos] in t8 else 0
    # 动态权重：每 (m,pos,τ) = 前 trailing 期该模型自身 Top8 命中率
    # 前缀和
    Hpref = np.cumsum(H, axis=2)  # (6,P,N)
    results = {
        mode: np.zeros((P, N), dtype=np.int8) for mode in ("equal", "dynamic", "graph_proxy")
    }
    for tau in range(warmup, N):
        for pos in range(P):
            # equal
            S = score_fn(tau, pos)
            Sm = S / (S.sum(axis=1, keepdims=True) + 1e-12)
            w_eq = np.ones(6) / 6
            fused = w_eq @ Sm
            hit_eq = 1 if D[tau, pos] in top8_from_score(fused) else 0
            results["equal"][pos, tau] = hit_eq
            # dynamic
            lo = max(0, tau - trailing)
            dh = (Hpref[:, pos, tau] - Hpref[:, pos, lo]).astype(float)
            dl = tau - lo
            rates = dh / dl
            rates = np.clip(rates, 0.1, 0.95)
            w_dyn = rates / rates.sum()
            fused_d = w_dyn @ Sm
            results["dynamic"][pos, tau] = 1 if D[tau, pos] in top8_from_score(fused_d) else 0
            # graph_proxy：与 dynamic 同源（图谱 capability2 即按历史命中率归因），
            # 这里用更平滑的 longer trailing(300) + 下限，体现"图谱跨期稳定归因"语义
            lo2 = max(0, tau - 300)
            dh2 = (Hpref[:, pos, tau] - Hpref[:, pos, lo2]).astype(float)
            rates2 = dh2 / (tau - lo2)
            rates2 = np.clip(rates2, 0.1, 0.95)
            w_g = rates2 / rates2.sum()
            fused_g = w_g @ Sm
            results["graph_proxy"][pos, tau] = 1 if D[tau, pos] in top8_from_score(fused_g) else 0
    return results


# ----------------------------------------------------------------------------
# real 模式：读取管线真向量 + 图谱归因权重
# ----------------------------------------------------------------------------
def load_raw_scores():
    if not RAW_SCORES.exists():
        return None
    recs = {}
    for line in RAW_SCORES.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        r = json.loads(line)
        recs.setdefault(r["period"], {})[r["position"]] = r
    return recs


def kg_attribution_weights():
    if not KG_DB.exists():
        return None
    try:
        con = sqlite3.connect(str(KG_DB))
        cur = con.cursor()
        # 从 USED 边（真实，非 proxy）重建 model×position 命中率
        cur.execute("SELECT props FROM edges WHERE type='USED'")
        import json as _j

        mp = {}
        for (props,) in cur.fetchall():
            p = _j.loads(props) if isinstance(props, str) else props
            if p.get("proxy"):
                continue
            m = p.get("model_type") or p.get("type")
            pos = p.get("position")
            w = float(p.get("weight", 0.0))
            if m is None or pos is None:
                continue
            mp.setdefault((m, pos), [0.0, 0.0])
            mp[(m, pos)][1] += w
        # 需要命中：从 HAS_HIT 边（但本库 HAS_HIT 无 model 关联）→ 退化为用 weights_used
        con.close()
    except Exception as e:
        print(f"[warn] KG attribution load failed: {e}")
        return None
    return mp


def run_real():
    recs = load_raw_scores()
    if not recs:
        print("raw_model_scores.jsonl 不存在或为空 —— 需先跑至少一轮日循环（今夜 22:00 起）。")
        return None
    print(f"载入真实管线分数：{len(recs)} 期。")
    # 与 prediction_archive 的 hits 对齐
    with open(ROOT / "data" / "archive" / "prediction_archive.json", encoding="utf-8") as _f:
        pa = json.load(_f)

    out = {}
    for per, bypos in recs.items():
        pa_v = pa.get(str(per))
        if not pa_v or "hits" not in pa_v:
            continue
        for pos, r in bypos.items():
            # 真融合（生产 weights_used）
            wu = r.get("weights_used", {})
            vecs = [np.array(r.get(m, [1 / 10] * 10), dtype=float) for m in MODELS]
            sumw = sum(wu.get(m, 1 / 6) for m in MODELS) or 1
            w = np.array([wu.get(m, 1 / 6) / sumw for m in MODELS])
            fused = w @ np.vstack(vecs)
            top8 = set(np.argsort(fused)[::-1][:8].tolist())
            actual = pa_v["actual"][pos] if isinstance(pa_v.get("actual"), dict) else None
            if actual is None:
                continue
            base_hit = 1 if actual in top8 else 0
            # 等量权重
            fused_eq = np.mean(np.vstack(vecs), axis=0)
            top8_eq = set(np.argsort(fused_eq)[::-1][:8].tolist())
            eq_hit = 1 if actual in top8_eq else 0
            out.setdefault("prod", []).append(base_hit)
            out.setdefault("equal", []).append(eq_hit)
    return out


# ----------------------------------------------------------------------------
# 统计：二项检验 + FDR-BH
# ----------------------------------------------------------------------------
def binom_ci(k, n, alpha=0.05):
    # 简单正态近似 CI 半宽
    if n == 0:
        return 0.0, 0.0, 0.0
    p = k / n
    se = (p * (1 - p) / n) ** 0.5
    z = 1.96
    return p, max(0, p - z * se), min(1, p + z * se)


def fdr_bh(pvals, alpha=0.05):
    arr = np.array(pvals)
    n = len(arr)
    order = np.argsort(arr)
    ranked = arr[order]
    sig = ranked <= alpha * (np.arange(1, n + 1)) / n
    # 找出最大显著位置
    last = -1
    for i in range(n - 1, -1, -1):
        if sig[i]:
            last = i
            break
    out = np.zeros(n, dtype=bool)
    if last >= 0:
        out[order[: last + 1]] = True
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["replay", "real"], default="replay")
    ap.add_argument("--warmup", type=int, default=210)
    args = ap.parse_args()

    print(
        f"=== 图谱重融合离线回测 [{args.mode}] {datetime.now().isoformat(timespec='seconds')} ==="
    )

    if args.mode == "real":
        res = run_real()
        if res:
            for k in ("prod", "equal"):
                v = res[k]
                p, lo, hi = binom_ci(sum(v), len(v))
                print(
                    f"  {k:8s} Top-8 OOS = {p*100:.2f}% (n={len(v)}, 95%CI [{lo*100:.1f},{hi*100:.1f}])"
                )
            dp = sum(res["prod"]) - sum(res["equal"])
            print(f"  生产融合 vs 等权 delta = {dp/len(res['prod'])*100:+.2f}pp")
        return

    # ---- replay ----
    periods, D = load_digits()
    print(f"载入历史：{len(periods)} 期 [{periods[0]}..{periods[-1]}]")
    score_fn = build_scorers(D)
    print("walk-forward 逐期评分（6 模型 × 5 数位）...")
    results = fusion_hit(D, score_fn, "all", warmup=args.warmup)
    N = D.shape[0]

    print("\n=== 各数位 Top-8 OOS 命中率（walk-forward, τ≥%d）===" % args.warmup)
    print(
        f"{'数位':6s} {'equal':>9s} {'dynamic':>9s} {'graph_proxy':>12s}  dyn_vs_eq_pp  graph_vs_eq_pp"
    )
    pvals_dyn, pvals_g = [], []
    for pi, pos in enumerate(POSITIONS):
        n = N - args.warmup
        eq = results["equal"][pi, args.warmup :].sum()
        dy = results["dynamic"][pi, args.warmup :].sum()
        gp = results["graph_proxy"][pi, args.warmup :].sum()
        pe, loe, hie = binom_ci(eq, n)
        pd_, lod, hid = binom_ci(dy, n)
        pg, log, hig = binom_ci(gp, n)
        # 二项检验 dynamic vs equal（差值）
        # 用配对：每期两者命中差 d=dy_i-eq_i，检验 mean(d)>0
        diff_dyn = results["dynamic"][pi, args.warmup :] - results["equal"][pi, args.warmup :]
        diff_g = results["graph_proxy"][pi, args.warmup :] - results["equal"][pi, args.warmup :]
        # 配对符号二项检验（正差 vs 负差），忽略平局
        pos_d = int((diff_dyn == 1).sum())
        neg_d = int((diff_dyn == -1).sum())
        pos_g = int((diff_g == 1).sum())
        neg_g = int((diff_g == -1).sum())
        from math import comb

        def pair_p(posc, negc):
            tot = posc + negc
            if tot == 0:
                return 1.0
            # 双侧：min(P(X<=min), P(X>=max)) *2 近似用对称二项
            lo = min(posc, negc)
            p = sum(comb(tot, k) for k in range(lo + 1)) / (2.0**tot)
            return min(1.0, 2 * p)

        pvals_dyn.append(pair_p(pos_d, neg_d))
        pvals_g.append(pair_p(pos_g, neg_g))
        print(
            f"{pos:6s} {pe*100:8.2f}% {pd_*100:8.2f}% {pg*100:11.2f}%     {(pd_-pe)*100:+7.2f}pp      {(pg-pe)*100:+7.2f}pp"
        )

    # 全量聚合
    eq_all = results["equal"][:, args.warmup :].sum()
    dy_all = results["dynamic"][:, args.warmup :].sum()
    gp_all = results["graph_proxy"][:, args.warmup :].sum()
    tot = (N - args.warmup) * 5
    print(f"\n=== 全量聚合 Top-8 OOS (n={tot}) ===")
    print(f"  equal       : {eq_all/tot*100:.2f}%")
    print(f"  dynamic     : {dy_all/tot*100:.2f}%  ({(dy_all-eq_all)/tot*100:+.2f}pp)")
    print(f"  graph_proxy : {gp_all/tot*100:.2f}%  ({(gp_all-eq_all)/tot*100:+.2f}pp)")

    # FDR
    fd = fdr_bh(pvals_dyn)
    fg = fdr_bh(pvals_g)
    print("\n=== FDR-BH（α=0.05，5 个数位）===")
    print(
        f"  dynamic vs equal   拒绝数: {int(fd.sum())}/5  pvals={[round(x,3) for x in pvals_dyn]}"
    )
    print(
        f"  graph_proxy vs equal 拒绝数: {int(fg.sum())}/5  pvals={[round(x,3) for x in pvals_g]}"
    )

    # 结论
    print("\n=== 结论 ===")
    if fd.sum() == 0 and fg.sum() == 0:
        print("  图谱式技能加权（dynamic / graph_proxy）在 OOS 上均未显著优于等权融合（FDR=0）。")
        print("  → 在均匀随机对照组下，模型×位置加权未检出额外 skill（对照结论，非能力判决）；图谱归因权重接回集成")
        print("    的预期增益 ≈ 0，与'无 edge 可榨'结论一致。此为真·回测证据，非断言。")
    else:
        print(
            f"  检测到显著增益：dynamic 拒绝 {int(fd.sum())} 位, graph_proxy 拒绝 {int(fg.sum())} 位。"
        )
        print("  → 图谱归因加权确带来 OOS 增益，应接回生产集成。")

    # 写出报告
    report = {
        "mode": "replay",
        "n_periods": int(N),
        "warmup": args.warmup,
        "agg": {
            "equal": round(float(eq_all / tot), 4),
            "dynamic": round(float(dy_all / tot), 4),
            "graph_proxy": round(float(gp_all / tot), 4),
        },
        "per_position": {
            pos: {
                "equal": round(
                    float(results["equal"][pi, args.warmup :].sum() / (N - args.warmup)), 4
                ),
                "dynamic": round(
                    float(results["dynamic"][pi, args.warmup :].sum() / (N - args.warmup)), 4
                ),
                "graph_proxy": round(
                    float(results["graph_proxy"][pi, args.warmup :].sum() / (N - args.warmup)), 4
                ),
            }
            for pi, pos in enumerate(POSITIONS)
        },
        "fdr_rejections": {"dynamic": int(fd.sum()), "graph_proxy": int(fg.sum())},
    }
    outp = ROOT / "results" / f"graph_refusion_backtest_{datetime.now():%Y%m%d_%H%M}.json"
    outp.parent.mkdir(exist_ok=True)
    outp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n报告已写: {outp}")


if __name__ == "__main__":
    main()
