#!/usr/bin/env python3
"""信息哨兵「工作特性标定台」（只读 + Monte Carlo，不写 logs/）。

为什么必须有这个东西
--------------------
哨兵每轮报 `NO_INFORMATION`。这个结论的信息量**完全取决于检测器的灵敏度**，
而灵敏度此前从未被测量过。没有正对照（已知效应量 δ 的 spike-in），
「没发现信号」与「检测器是瞎的」在数学上不可区分 —— 典型的分析敏感性缺失。

本脚本用**生产自身的统计量**（`information_sentinel.main()` 全路径：SPRT 界、
3 档 H1、5 个位置子检验）在**真值已知的合成数据**上跑 Monte Carlo：

  · 负对照（γ=0）：实际开奖号相对模型分布**完全随机** ⇒ 真效应严格 ≡ 0。
    期望：家族告警率应落在标称 α 附近；**实测**而非假设。
  · 正对照（γ>0）：真实抽球分布 q_d ∝ f_d^γ（power-tilt 注入族）。
    γ=0 ⇒ 均匀（H0）；γ→∞ ⇒ 模型完全预知。
    注入强度用 γ 解析标定到目标 δ：δ(γ)=E_f[Σ_d f_d^(γ+1)/Σ_d f_d^γ] − 0.1（单调，二分求解）。

注入族的先验界（关键设计约束）
------------------------------
δ_max = E_f[max_d f_d] − 0.1（γ→∞，"模型是完美先知"）。
任何声称能检出 δ > δ_max 的门都在描述物理上不存在的世界 —— 必须实测该上界。

死区（sign-flip dead zone）—— 正态 SPRT 的结构性盲点
---------------------------------------------------
单步 LLR ∝ (μ1−μ0)/σ² · (x − (μ0+μ1)/2)。当真实均值 μ 落在
    μ0 < μ < (μ0+μ1)/2
时，LLR 的**期望为负** ⇒ 证据朝「无信息」方向累积，甚至可能触下界宣告 NO_INFORMATION。
SPRT 标称 β=0.20 只针对 H1 成立，**对区间内的中间 δ 无任何保证**。
本脚本逐档实测：H1=0.105 ⇒ 死区 δ<0.0025；0.110 ⇒ δ<0.005；0.120 ⇒ δ<0.010。

零分布构造纪律（见 iid-gain-test-trap）
--------------------------------------
本场景是「i.i.d. 前提守护监控」，不是「增益检验」：
MDE 表在此**合法且必要**（声明能检出多大的前提漂移），
但**禁止**读成「攒样本就能发现增益」。锁住 = 正确稳态。

用法
----
    python scripts/_validate_sentinel_oc.py --reps 200 --n 64
    python scripts/_validate_sentinel_oc.py --sweep-n 64,100,200,400 --deltas 0,0.001,0.003,0.01

输出：表格 + JSON 落 --json-out（默认 %TEMP%）。恒 exit 0（标定台不做门禁）。
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
from datetime import datetime

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import information_sentinel as IS  # noqa: E402  —— 生产自身的哨兵实现（唯一被标定的对象）
import prediction_quality_audit as PQ  # noqa: E402

REAL_ARCHIVE = PQ.ARCHIVE_PATH


# ────────────────────────── 合成数据生成 ──────────────────────────
def build_pool(archive):
    """抽出 (period -> {pos: fused_probs[10]}) 池；整期抽取以保留期内位置相关。"""
    pool = []
    for per in sorted(archive.keys()):
        entry = archive[per] or {}
        preds = entry.get("predictions") or {}
        vec = {}
        ok = True
        for pos in PQ.POSITIONS:
            f = (preds.get(pos) or {}).get("fused_probs")
            if not f or len(f) != 10:
                ok = False
                break
            v = np.asarray(f, dtype=float)
            vec[pos] = v / v.sum()
        if ok:
            pool.append(vec)
    return pool


def delta_of_gamma(pool, gamma):
    """power-tilt 注入下 E[p_actual] − 0.1 的解析值（对池求均值）。"""
    tot, cnt = 0.0, 0
    for vec in pool:
        for f in vec.values():
            if gamma == 0:
                q = np.full(10, 0.1)
            else:
                # 先按 max 归一再取幂：避免 f**γ 在大 γ 下整体下溢为 0 产生 nan
                w = (f / f.max()) ** gamma
                q = w / w.sum()
            tot += float(np.dot(f, q))
            cnt += 1
    return tot / max(1, cnt) - 0.1


def solve_gamma(pool, target_delta, hi=400.0):
    """二分求 γ 使 δ(γ)=target。δ 随 γ 单调增，γ=0 ⇒ δ=0。"""
    if target_delta <= 0:
        return 0.0
    dmax = delta_of_gamma(pool, hi)
    if target_delta >= dmax:
        return hi
    lo, h = 0.0, hi
    for _ in range(60):
        mid = (lo + h) / 2
        if delta_of_gamma(pool, mid) < target_delta:
            lo = mid
        else:
            h = mid
    return (lo + h) / 2


def synthesize(pool, n, rng, gamma):
    """生成合成归档。actual 为 dict{pos: digit}（与生产归档同构）。"""
    arch, realized = {}, []
    for i in range(n):
        vec = pool[int(rng.integers(0, len(pool)))]
        actual, ps = {}, []
        for pos in PQ.POSITIONS:
            f = vec[pos]
            if gamma == 0:
                q = np.full(10, 0.1)
            else:
                w = (f / f.max()) ** gamma
                q = w / w.sum()
            d = int(rng.choice(10, p=q))
            actual[pos] = d
            ps.append(float(f[d]))
        arch[f"9000{i:04d}"] = {
            "actual": actual,
            "predictions": {
                pos: {"fused_probs": [float(x) for x in vec[pos]],
                      "top_k": [int(v) for v in np.argsort(-vec[pos])[:8]]}
                for pos in PQ.POSITIONS
            },
        }
        realized.append(float(np.mean(ps)))
    return arch, realized


# ────────────────────────── 单次标定实验 ──────────────────────────
def run_one(pool, n, rng, gamma, tmpdir, tag, alpha=None, rule="any"):
    """跑一次生产哨兵。alpha 用于实测不同界设计；rule 用于实测不同判定族。

    rule=any     : 现状 —— 3 个 H1 臂 ∪ 5 个位置臂，任一触上界即告警（8 重）
    rule=primary : 预注册主臂（最低 H1=0.105）单独判定（1 重）
    """
    old_alpha = PQ.SPRT_ALPHA
    if alpha is not None:
        PQ.SPRT_ALPHA = alpha  # IS.main 内部按 PQ.SPRT_ALPHA 现算界，可安全改
    try:
        arch, realized = synthesize(pool, n, rng, gamma)
        a_path = os.path.join(tmpdir, f"synth_{tag}.json")
        with open(a_path, "w", encoding="utf-8") as fh:
            json.dump(arch, fh)
        j_path = os.path.join(tmpdir, f"sent_{tag}.json")
        rc = IS.main(["--archive", a_path, "--json-out", j_path,
                      "--no-history", "--quiet"])
    finally:
        PQ.SPRT_ALPHA = old_alpha
    with open(j_path, encoding="utf-8") as fh:
        res = json.load(fh)
    os.remove(a_path)
    os.remove(j_path)
    arms = res["overall"]
    detected = [g["verdict"] == "INFORMATION_DETECTED" for g in arms]
    pos_det = [d["verdict"] == "INFORMATION_DETECTED"
               for d in res["positions"].values()]
    if rule == "primary":
        alarm = bool(detected) and detected[0]      # 预注册主臂 = 最低 H1
    elif rule == "shipped":
        alarm = bool(res["alert"])                  # 生产当前实现（唯一真源）
    else:
        alarm = bool(any(detected) or any(pos_det))  # 旧 8 重并集（design A 基线）
    return {
        "exit": rc,
        "alarm": alarm,
        "arm_verdicts": [g["verdict"] for g in arms],
        "arm_mu1": [g["mu1"] for g in arms],
        "llr_mid": arms[len(arms) // 2]["llr"],
        "n_noinfo": sum(1 for g in arms if g["verdict"] == "NO_INFORMATION"),
        "pos_alerts": int(sum(pos_det)),
        "realized_delta": float(np.mean(realized)) - 0.1,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="信息哨兵工作特性标定台")
    ap.add_argument("--reps", type=int, default=200)
    ap.add_argument("--n", type=int, default=64)
    ap.add_argument("--sweep-n", default="")
    ap.add_argument("--deltas", default="0,0.001,0.0025,0.005,0.01,0.02")
    ap.add_argument("--seed", type=int, default=20261029)
    ap.add_argument("--alpha", type=float, default=None,
                    help="覆盖每臂 α（用于实测 Bonferroni 等界设计的真实告警率）")
    ap.add_argument("--rule", choices=("any", "primary", "shipped"), default="any",
                    help="判定族：any=旧8重并集；primary=主臂1重；shipped=直接采用生产 res[alert]")
    ap.add_argument("--real-compare", action="store_true",
                    help="额外用真实归档跑一次，报告其主臂 LLR 在 H0 零分布中的分位")
    ap.add_argument("--json-out", default=os.path.join(tempfile.gettempdir(),
                                                       "pl5_sentinel_oc.json"))
    args = ap.parse_args(argv)

    with open(REAL_ARCHIVE, encoding="utf-8") as fh:
        real = json.load(fh)
    pool = build_pool(real)
    if not pool:
        print("[OC] 真实归档无可用 fused_probs，无法标定", file=sys.stderr)
        return 3

    dmax = delta_of_gamma(pool, 400.0)
    print(f"[OC] 标定池：{len(pool)} 期 × 5 位（真实模型输出分布，保留期内相关）")
    print(f"[OC] 注入族上界 δ_max = E[max_d f_d] − 0.1 = {dmax:.6f} "
          f"（γ→∞：模型是完美先知）")
    print("[OC] 死区（LLR 期望为负 ⇒ 证据朝『无信息』累积）："
          + "；".join(f"H1={m} ⇒ δ<{(m - PQ.SPRT_H0_MU) / 2:.4f}"
                      for m in PQ.SPRT_H1_GRID))

    ns = [int(x) for x in args.sweep_n.split(",") if x.strip()] or [args.n]
    deltas = [float(x) for x in args.deltas.split(",") if x.strip() != ""]
    tmpdir = tempfile.gettempdir()
    rng = np.random.default_rng(args.seed)

    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "reps": args.reps, "seed": args.seed, "pool_size": len(pool),
           "delta_max": dmax, "h1_grid": list(PQ.SPRT_H1_GRID),
           "alpha": args.alpha if args.alpha is not None else PQ.SPRT_ALPHA,
           "rule": args.rule, "beta": PQ.SPRT_BETA, "grid": []}

    hdr = (f"{'n':>5} | {'δ目标':>7} | {'δ实测':>9} | {'γ':>7} | {'告警率':>7} "
           f"| {'家族告警':>8} | {'触下界臂':>8} | {'LLR中位':>9}")
    print("\n" + hdr)
    print("-" * len(hdr))

    for n in ns:
        for d in deltas:
            g = solve_gamma(pool, d)
            rows = [run_one(pool, n, rng, g, tmpdir, f"{n}_{int(d*1e6)}_{r}",
                            alpha=args.alpha, rule=args.rule)
                    for r in range(args.reps)]
            al = sum(x["alarm"] for x in rows) / len(rows)
            fam = al  # 家族口径已含 overall 三臂 + 5 位置
            noinf = float(np.mean([x["n_noinfo"] for x in rows]))
            dreal = float(np.mean([x["realized_delta"] for x in rows]))
            llr = float(statistics.median([x["llr_mid"] for x in rows]))
            print(f"{n:>5} | {d:>7.4f} | {dreal:>+9.5f} | {g:>7.2f} | {al:>7.3f} "
                  f"| {fam:>8.3f} | {noinf:>8.2f} | {llr:>+9.2f}")
            out["grid"].append({
                "n": n, "delta_target": d, "delta_realized": dreal, "gamma": g,
                "alarm_rate": al, "family_alarm_rate": fam,
                "mean_arms_noinfo": noinf, "llr_median": llr,
                "arm_alarm_rate": {
                    f"H1={m:.3f}": sum(
                        1 for x in rows
                        if x["arm_verdicts"][i] == "INFORMATION_DETECTED") / len(rows)
                    for i, m in enumerate(rows[0]["arm_mu1"])
                },
            })

    if args.real_compare:
        # ── 真实数据 vs H0 零分布：把「无信号」变成可复核的分位数陈述 ──
        n0 = ns[0]
        # 主臂 LLR 需单独取：重跑一次真实归档
        j_real = os.path.join(tmpdir, "sent_real_oc.json")
        IS.main(["--archive", REAL_ARCHIVE, "--json-out", j_real,
                 "--no-history", "--quiet"])
        with open(j_real, encoding="utf-8") as fh:
            rr = json.load(fh)
        os.remove(j_real)
        idx = rr["primary_arm"]["index"]
        real_llr = rr["overall"][idx]["llr"]
        # 零分布用「同臂」口径重建：此处用 llr_mid 不可比，故单独取主臂
        null_primary = []
        for r in range(max(200, args.reps)):
            arch, _ = synthesize(pool, n0, rng, 0.0)
            a_p = os.path.join(tmpdir, f"np_{r}.json")
            with open(a_p, "w", encoding="utf-8") as fh:
                json.dump(arch, fh)
            j_p = os.path.join(tmpdir, f"npj_{r}.json")
            IS.main(["--archive", a_p, "--json-out", j_p, "--no-history", "--quiet"])
            with open(j_p, encoding="utf-8") as fh:
                null_primary.append(json.load(fh)["overall"][idx]["llr"])
            os.remove(a_p)
            os.remove(j_p)
        pct = float(np.mean(np.array(null_primary) <= real_llr)) * 100.0
        print(f"\n[OC] 真实数据校准（n={rr['n_period']}）")
        print(f"      主臂 H1={rr['overall'][idx]['mu1']} LLR = {real_llr:+.3f} "
              f"({rr['overall'][idx]['verdict']})")
        print(f"      H0 零分布：中位 {float(np.median(null_primary)):+.2f}，"
              f"[{float(np.percentile(null_primary, 5)):+.2f}, "
              f"{float(np.percentile(null_primary, 95)):+.2f}] (5~95%)")
        print(f"      ⇒ 真实值落在 H0 分布的 P{pct:.1f} 分位")
        print("         分位定义 = P(H0 零分布 ≤ 真实值)："
              "接近 100 ⇒ 比典型无信息样本更「像有信息」；"
              "接近 0 ⇒ 比典型无信息样本更「像反信息」。"
              "只有贴近 0 或 100 才是异常；中段（≈5~95）即「与纯随机不可区分」。")
        out["real_compare"] = {
            "n": rr["n_period"], "primary_mu1": rr["overall"][idx]["mu1"],
            "real_llr": real_llr, "verdict": rr["overall"][idx]["verdict"],
            "null_median": float(np.median(null_primary)),
            "null_p5": float(np.percentile(null_primary, 5)),
            "null_p95": float(np.percentile(null_primary, 95)),
            "percentile_of_real": pct, "reps": len(null_primary),
        }

    with open(args.json_out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=2)
    print(f"\n[OC] → {args.json_out}")

    print("\n[OC] MDE80（家族告警率 ≥ 80% 的最小 δ）")
    for n in ns:
        gg = sorted([x for x in out["grid"] if x["n"] == n],
                    key=lambda z: z["delta_target"])
        hit = next((x for x in gg if x["family_alarm_rate"] >= 0.80), None)
        if hit:
            print(f"      n={n:>4} ⇒ δ ≈ {hit['delta_target']:.4f} "
                  f"(实测 {hit['delta_realized']:+.5f})，"
                  f"即 p_actual ≳ {0.1 + hit['delta_target']:.4f}")
        else:
            print(f"      n={n:>4} ⇒ 扫描内未达 80%"
                  f"（最大 {max((x['family_alarm_rate'] for x in gg), default=0):.3f}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
