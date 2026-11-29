# -*- coding: utf-8 -*-
"""只读：量化「3-候选截断记录」对 regret 权重的污染幅度（修复前 vs 修复后）。"""
import json, collections

ARCH = 'data/archive/prediction_archive.json'
MODELS = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]
POS = ("wan", "qian", "bai", "shi", "ge")
WINDOW = 60

d = json.load(open(ARCH, encoding='utf-8'))
recs = [r for r in d.values()
        if r.get("reconciled") and r.get("actual") and r.get("predictions")]
recs.sort(key=lambda r: r.get("period", 0))
recs = recs[-WINDOW:]
print('窗口内记录数 = %d (window=%d)' % (len(recs), WINDOW))


def tally(strict):
    correct = {m: 0.0 for m in MODELS}
    total = {m: 0.0 for m in MODELS}
    n_short = 0
    for r in recs:
        actual = r["actual"]
        for pos in POS:
            av = actual.get(pos)
            if av is None:
                continue
            mt = (r["predictions"].get(pos, {}) or {}).get("model_top_k") or {}
            if not all(m in mt for m in MODELS):
                continue
            if strict and not all(isinstance(mt.get(m), list) and len(mt[m]) >= 8
                                  for m in MODELS):
                n_short += 1
                continue
            for m in MODELS:
                s = mt.get(m)
                if isinstance(s, list) and len(s) >= (8 if strict else 1):
                    total[m] += 1
                    if av in s[:8]:
                        correct[m] += 1
    return correct, total, n_short


c_old, t_old, _ = tally(False)
c_new, t_new, n_short = tally(True)
print('严格守卫跳过的(模型,位置)记录数 = %d' % n_short)
print()
print('  %-14s %10s %10s %10s %10s' % ('模型', '旧N', '旧命中率', '新N', '新命中率'))
for m in MODELS:
    print('  %-14s %10d %10.4f %10d %10.4f'
          % (m, t_old[m], c_old[m] / t_old[m], t_new[m], c_new[m] / t_new[m]))
print()
ro = sum(c_old[m] / t_old[m] for m in MODELS) / 6
rn = sum(c_new[m] / t_new[m] for m in MODELS) / 6
print('  六模型均值：修复前 %.4f  →  修复后 %.4f   (差 %+.4f)' % (ro, rn, rn - ro))
print()
print('  修复前相对均值偏离：', {m: round(c_old[m] / t_old[m] - ro, 4) for m in MODELS})
print('  修复后相对均值偏离：', {m: round(c_new[m] / t_new[m] - rn, 4) for m in MODELS})
print()
print('  ⇒ 截断记录使所有模型均值被压低约 %.1f pp；' % (100 * (ro - rn)))
print('     且因各模型被截出的候选不同，相对排名被随机扰动 ⇒ 权重含纯噪声成分。')
