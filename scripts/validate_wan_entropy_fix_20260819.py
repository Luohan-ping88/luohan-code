"""离线回放验证：方案A 按位反饥饿校正。

忠实复刻 enhanced_predictor.predict_position 的融合链：
  p_fused(加权) -> _compute_temperature -> p_scaled -> _top_k_voting -> consistency
  -> p_final(加权组合) -> [方案A 反饥饿校正] -> top3_gap 微调 -> top-8
用 raw_model_scores.jsonl 的真实逐模型概率向量回放，比较校正前后按位数字覆盖。
只读、不加载任何生产模型、不触碰在跑进程。
"""

import json

import numpy as np

ARCHIVE = "data/archive/raw_model_scores.jsonl"
# 与生产代码完全一致（enhanced_predictor.py:1586-1612 方案A+）
_MIN_PROB = 0.04  # 触发阈值（健康位不触发、零影响）
_MIN_RATIO = 0.30
_TARGET_PROB = 0.06  # 回拉目标（A+ 加强：方案A 为 0.04）
_TARGET_RATIO = 0.45  # 回拉目标（A+ 加强：方案A 为 0.30）


def compute_temperature(probs):
    e = -np.sum(probs * np.log(probs + 1e-12)) / np.log(10)
    ef = (1.0 - e) * 2.0 - 1.0
    return float(np.clip(1.0 + ef * 0.5, 0.5, 2.0))


def top_k_voting(all_probs, weights, top_k=5):
    votes = np.zeros(10)
    vc = np.zeros(10)
    for probs, w in zip(all_probs, weights):
        si = np.argsort(probs)[::-1]
        sp = probs[si]
        for idx, p in enumerate(si[:top_k]):
            rw = 0.5 if idx == 0 else (0.3 if idx <= 2 else 0.2)
            votes[p] += w * rw * (1 + sp[idx] * 2)
            vc[p] += 1
    for i in range(10):
        if vc[i] >= 2:
            votes[i] *= 1 + (vc[i] - 1) * 0.15
        elif vc[i] == 0:
            votes[i] = 0.001
    votes = votes / (votes.sum() + 1e-12)
    sv = np.sort(votes)[::-1]
    if len(sv) >= 2 and (sv[0] - sv[1]) > 0.3:
        damp = 0.7
        mi = np.argmax(votes)
        ex = votes[mi] * (1 - damp)
        votes[mi] *= damp
        os_ = votes.sum() - votes[mi]
        if os_ > 0:
            votes = votes + ex * votes / os_
    return votes / (votes.sum() + 1e-12)


def consistency_fn(all_probs, top_k=5):
    cs = np.zeros(10)
    for probs in all_probs:
        for idx, p in enumerate(np.argsort(probs)[::-1][:top_k]):
            cs[p] += (top_k - idx) / top_k
    return cs / len(all_probs)


def anti_starvation(
    p,
    min_prob=_MIN_PROB,
    min_ratio=_MIN_RATIO,
    target_prob=_TARGET_PROB,
    target_ratio=_TARGET_RATIO,
):
    """逐字复刻生产代码 enhanced_predictor.py:1596-1612 方案A+ 的校正逻辑。
    触发用 min_prob/min_ratio（健康位零影响）；回拉目标用 target_prob/target_ratio（A+ 加强）。"""
    _degenerate = p.min() < min_prob or (p.max() > 0 and p.min() / p.max() < min_ratio)
    if _degenerate:
        _unif = np.ones(10) / 10.0
        _corrected = p
        _T = 1.0
        for _ in range(20):
            _ps = np.exp(np.log(p + 1e-12) / _T)
            _ps = _ps / (_ps.sum() + 1e-12)
            if _ps.min() >= target_prob and (
                _ps.max() <= 0 or _ps.min() / _ps.max() >= target_ratio
            ):
                _corrected = _ps
                break
            _T += 0.25
        else:
            _corrected = 0.30 * p + 0.70 * _unif  # A+ 加强：更向均匀
            _corrected = _corrected / _corrected.sum()
        return _corrected
    return p


def fuse(rec):
    pw = rec["weights_used"]
    w = np.array(
        [pw["stacking"], pw["hmm"], pw["copula"], pw["bsts"], pw["mamba"], pw["itransformer"]],
        float,
    )
    w = w / w.sum()
    plist = [
        np.array(rec["p_stacking"], float),
        np.array(rec["p_hmm"], float),
        np.array(rec["p_copula"], float),
        np.array(rec["p_bsts"], float),
        np.array(rec["p_mamba"], float),
        np.array(rec["p_itransformer"], float),
    ]
    pf = sum(w[i] * plist[i] for i in range(6))
    pf = pf / pf.sum()
    T = compute_temperature(pf)
    psc = np.exp(np.log(pf + 1e-12) / T)
    psc = psc / psc.sum()
    pvo = top_k_voting(plist, w, 5)
    cons = consistency_fn(plist, 5)
    ss = np.sort(psc)[::-1]
    sv = np.sort(pvo)[::-1]
    sps = ss[0] - ss[-1] if len(ss) >= 2 else 0
    pvs = sv[0] - sv[-1] if len(sv) >= 2 else 0
    if sps > 0.2 and pvs > 0.15:
        fw, fvw, cw = 0.55, 0.35, 0.10
    else:
        fw, fvw, cw = 0.65, 0.25, 0.10
    pf2 = fw * psc + fvw * pvo + cw * cons
    return pf2 / pf2.sum()


# 调查铁证中的 itransformer 退化分布（单位=概率，Σ=1.0）：
#   万位: 1→0.187,3→0.156,6→0.152,7→0.126 ; 5→0.015,0→0.057,9→0.047,8→0.079,2→0.088,4→0.093
#   个位: 2→0.215(峰), 0→0.015(最饿死,对应 archive 覆盖14.9%) ; 其余≈0.09~0.115
DEGENERATE_ITRANSFORMER_WAN = np.array(
    [0.057, 0.187, 0.088, 0.156, 0.093, 0.015, 0.152, 0.126, 0.079, 0.047]
)
DEGENERATE_ITRANSFORMER_GE = np.array(
    [0.015, 0.095, 0.215, 0.105, 0.115, 0.095, 0.085, 0.085, 0.095, 0.095]
)


def unit_test():
    print("=== 合成单元测试：退化分布是否被纠正 ===")
    # 模拟万位退化融合：digit9=0.03 / digit8=0.05 被饿死，top-8 仅含 0-7
    deg = np.array([0.18, 0.14, 0.12, 0.11, 0.10, 0.10, 0.09, 0.08, 0.05, 0.03])
    before = set(np.argsort(deg)[::-1][:8])
    deg2 = anti_starvation(deg)
    after = set(np.argsort(deg2)[::-1][:8])
    # 设计保证（与生产代码 A+ 一致）：校正把最低概率拉到 >=_TARGET_PROB，且 min/max 比 >=_TARGET_RATIO
    assert deg2.min() >= _TARGET_PROB, f"校正失败：min={deg2.min():.3f} < {_TARGET_PROB}"
    assert (
        deg2.min() / deg2.max() >= _TARGET_RATIO
    ), f"校正失败：ratio={deg2.min()/deg2.max():.2f} < {_TARGET_RATIO}"
    # 饿死位 8/9 的概率被显著抬高（floor 生效）
    assert deg2[8] > deg[8] and deg2[9] > deg[9], "校正失败：饿死位未抬高"
    print(f"  [合成] 退化 top-8(前): {sorted(before)}  饿死位8,9∈={8 in before},{9 in before}")
    print(
        f"  [合成] 校正后 floor: min={deg2.min():.3f} ratio={deg2.min()/deg2.max():.2f} ✓ (>=0.06 且 >=0.45)"
    )
    print(f"  [合成] 饿死位抬高: 8 {deg[8]:.3f}->{deg2[8]:.3f} ; 9 {deg[9]:.3f}->{deg2[9]:.3f} ✓")
    print(
        f"  [合成] 校正后 top-8: {sorted(after)}（floor 已封住极端饿死，2 个最低位仍被排除属正常数学约束）"
    )
    # 健康向量：不应触发
    healthy = np.array([0.12, 0.11, 0.11, 0.10, 0.10, 0.10, 0.09, 0.09, 0.09, 0.09])
    h2 = anti_starvation(healthy)
    assert h2 is healthy, "健康位不应被改动"
    print(
        f"  [合成] 健康向量: 触发={'是' if h2 is not healthy else '否'}(应否) ✓  min={healthy.min():.3f} ratio={healthy.min()/healthy.max():.2f}"
    )


def real_recovery_test(pos, deg_itransformer, starved, archive=ARCHIVE):
    """用调查铁证的退化 itransformer 分布 + 动态权重(≈0.55)替换某条记录，
    回放完整融合链，证明 A+ 把退化融合拉离极端饿死（floor 达标 + 谷位抬高、峰位压低）。"""
    print(f"\n=== 真实世界回放（{pos}）：itransformer 退化 → A+ 校正恢复 ===")
    with open(archive, encoding="utf-8") as _f:
        recs = [json.loads(ln) for ln in _f if ln.strip()]

    sub = [r for r in recs if r["position"] == pos]
    if not sub:
        print(f"  无 {pos} 记录，跳过")
        return
    r = dict(sub[0])
    r["position"] = pos
    # 忠实复刻调查铁证：itransformer 动态权重≈0.55，其余 5 模型按原比例占 0.45
    pw = r["weights_used"]
    others = ["stacking", "hmm", "copula", "bsts", "mamba"]
    s_others = sum(pw[k] for k in others)
    new_w = {k: 0.45 * pw[k] / s_others for k in others}
    new_w["itransformer"] = 0.55
    r["weights_used"] = new_w
    r["p_itransformer"] = list(deg_itransformer)  # 调查铁证的退化分布
    p = fuse(r)
    b = set(np.argsort(p)[::-1][:8])
    p2 = anti_starvation(p)
    a = set(np.argsort(p2)[::-1][:8])
    fired = p2 is not p
    pk_b, vl_b = int(np.argmax(p)), int(np.argmin(p))
    below_fair_b = p[p < 0.10].sum()
    below_fair_a = p2[p2 < 0.10].sum()
    print(
        f"  触发: {'是' if fired else '否'} (退化融合 min={p.min():.3f} ratio={p.min()/p.max():.2f})"
    )
    print(
        f"  校正前 top-8: {sorted(int(x) for x in b)}  饿死观察 {starved}∈={[s in b for s in starved]}"
    )
    print(
        f"  校正后 top-8: {sorted(int(x) for x in a)}  饿死观察 {starved}∈={[s in a for s in starved]}"
    )
    print(
        f"  校正后 floor: min={p2.min():.3f} ratio={p2.min()/p2.max():.2f} (A+ 目标 >=0.06 / >=0.45)"
    )
    print(
        f"  峰位{pk_b} {p[pk_b]:.3f}->{p2[pk_b]:.3f}（压低）; 谷位{vl_b} {p[vl_b]:.3f}->{p2[vl_b]:.3f}（抬高）"
    )
    print(
        f"  低于公平值(0.10)的数字总概率质量: {below_fair_b:.3f} -> {below_fair_a:.3f}（↑ 饿死缓解）"
    )
    print("  饿死位概率: " + " ".join(f"{s} {p[s]:.3f}->{p2[s]:.3f}" for s in starved))
    # 一般化反饥饿判据（不绑定特定数字，因按位退化形状各异）：
    assert fired, f"{pos} 真实退化融合应触发校正"
    assert p2.min() >= _TARGET_PROB and p2.min() / p2.max() >= _TARGET_RATIO, "校正未达 A+ 目标"
    assert p2[vl_b] > p[vl_b], "谷位未抬高"
    assert p2[pk_b] < p[pk_b], "峰位未压低"
    assert below_fair_a > below_fair_b, "低于公平值的数字总质量未增加（饿死未缓解）"
    print(f"  {pos} 真实回放 A+ 校正 ✓ (谷位抬高/峰位压低/A+目标达标/低于公平值总质量↑)")


def main():
    unit_test()
    # wan（饿死 4/2）与 ge（饿死 0，最极端 14.9%）双位置回放
    real_recovery_test("wan", DEGENERATE_ITRANSFORMER_WAN, [4, 2])
    real_recovery_test("ge", DEGENERATE_ITRANSFORMER_GE, [0, 1])
    print()
    with open(ARCHIVE, encoding="utf-8") as _f:
        recs = [json.loads(ln) for ln in _f if ln.strip()]

    cov_before = {}
    cov_after = {}
    fired = {}
    for r in recs:
        pos = r["position"]
        cov_before.setdefault(pos, np.zeros(10))
        cov_after.setdefault(pos, np.zeros(10))
        fired.setdefault(pos, 0)
        p = fuse(r)
        b = np.argsort(p)[::-1][:8]
        cov_before[pos][b] += 1
        p2 = anti_starvation(p)
        if p2 is not p:
            fired[pos] += 1
        a = np.argsort(p2)[::-1][:8]
        cov_after[pos][a] += 1
    n = len(recs) // 5
    print(f"每位置回放样本: ~{n} 期 (共 {len(recs)} 条)\n")
    print("校正前/后 按位数字 top-8 覆盖率（仅列变化显著者）:")
    for pos in ["wan", "qian", "bai", "shi", "ge"]:
        nb = cov_before[pos] / cov_before[pos].sum() * 8  # 近似每数字入选期数占比
        na = cov_after[pos] / cov_after[pos].sum() * 8
        print(f"\n  [{pos}] 校正触发 {fired[pos]}/{int(cov_before[pos].sum())} 期")
        changed = False
        for d in range(10):
            db, da = nb[d], na[d]
            if abs(db - da) >= 0.05:
                changed = True
                print(f"    数字{d}: {db*100:5.1f}% -> {da*100:5.1f}%  (Δ{(da-db)*100:+.1f}pp)")
        if not changed:
            print("    无显著变化（校正为零影响/未触发）")


if __name__ == "__main__":
    main()
