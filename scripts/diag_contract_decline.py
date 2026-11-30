# -*- coding: utf-8 -*-
"""只读诊断：契约171锁定是否造成劣化 / 万位倾斜是否真有损失。"""
import collections
import json
import math
import os
import time

ARCH = 'data/archive/prediction_archive.json'
d = json.load(open(ARCH, encoding='utf-8'))
keys = sorted(d.keys())
POS = ['万', '千', '百', '十', '个']

print('=' * 78)
print('【A】pkl 与契约时间线')
print('=' * 78)
for p in ['models/enhanced_predictor_v10.pkl']:
    if os.path.exists(p):
        print('  %-40s mtime=%s' % (p, time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(os.path.getmtime(p)))))
try:
    import pickle
    st = pickle.load(open('models/enhanced_predictor_v10.pkl', 'rb'))
    if isinstance(st, dict):
        fc = st.get('feature_cols')
        print('  pkl feature_cols len =', len(fc) if fc else None)
        for k in ('trained_period', 'train_period', 'last_train', 'updated_at', 'trained_at', 'version'):
            if k in st:
                print('  pkl[%s] = %s' % (k, st[k]))
        print('  pkl top-level keys =', [k for k in st.keys()][:20])
except Exception as e:
    print('  pkl read ERR', e)

print()
print('=' * 78)
print('【B】万位：实际开奖数字分布 vs 我们 Top-8 覆盖分布（决定性检验）')
print('=' * 78)
print('  H0: 实际均匀 ⇒ 覆盖不均【不影响】期望命中率(恒=0.80)')
print('  H1: 实际与我们覆盖负相关 ⇒ 结构性损失')


PKEYS = ['wan', 'qian', 'bai', 'shi', 'ge']


def analyze(pkey, posname):
    actual_cnt = collections.Counter()
    cover_cnt = collections.Counter()
    hit_cnt = collections.Counter()
    n = 0
    for k in keys:
        r = d[k]
        preds = r.get('predictions')
        actual = r.get('actual')
        if not isinstance(preds, dict) or not isinstance(actual, dict):
            continue
        a = actual.get(pkey)
        if a is None:
            continue
        try:
            a = int(a)
        except Exception:
            continue
        node = preds.get(pkey)
        if not isinstance(node, dict):
            continue
        topk = node.get('top_k')
        if not topk:
            continue
        tk = [int(x) for x in topk[:8]]
        n += 1
        actual_cnt[a] += 1
        for dg in set(tk):
            cover_cnt[dg] += 1
        if a in tk:
            hit_cnt[a] += 1
    print()
    print('  ── 位置 %s (N=%d) ──' % (posname, n))
    print('  数字  实际出现  实际频率   我们覆盖率   该数字命中/出现')
    tot_act = sum(actual_cnt.values())
    exp_rate = 0.0
    for dg in range(10):
        ac = actual_cnt.get(dg, 0)
        cov = cover_cnt.get(dg, 0) / n if n else 0
        af = ac / tot_act if tot_act else 0
        exp_rate += af * cov
        hr = (hit_cnt.get(dg, 0) / ac) if ac else 0.0
        flag = '  ⚠️低覆盖高发' if (cov < 0.6 and af > 0.11) else ('' if cov >= 0.6 else '  ·低覆盖')
        print('   %d     %4d     %.3f      %.3f       %.3f%s' % (dg, ac, af, cov, hr, flag))
    # 相关性：实际频率 vs 覆盖率
    xs = [actual_cnt.get(dg, 0) / tot_act for dg in range(10)]
    ys = [cover_cnt.get(dg, 0) / n for dg in range(10)]
    mx, my = sum(xs) / 10, sum(ys) / 10
    cov_xy = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    sx = math.sqrt(sum((a - mx) ** 2 for a in xs))
    sy = math.sqrt(sum((b - my) ** 2 for b in ys))
    r = cov_xy / (sx * sy) if sx and sy else 0.0
    print('  实际频率×覆盖率 相关系数 r = %+.4f' % r)
    print('  ⇒ 若实际均匀且独立，期望命中率 = Σ p_actual(d)·cover(d) = %.4f  (理论 0.80)' % exp_rate)
    print('  实际命中率 = %.4f' % (sum(hit_cnt.values()) / n))
    return r, exp_rate, sum(hit_cnt.values()) / n


for pn in PKEYS:
    analyze(pn, pn)

print()
print('=' * 78)
print('【C】近期 10 期万位明细 —— 用户感知到的"明显下降"')
print('=' * 78)
print('  期号        万位开奖   万位Top-8                      命中')
for k in keys[-10:]:
    r = d[k]
    preds = r.get('predictions')
    actual = r.get('actual')
    if not isinstance(preds, dict) or not isinstance(actual, dict):
        continue
    a = int(actual['wan'])
    tk = [int(x) for x in preds['wan'].get('top_k', [])[:8]]
    print('  %s       %d       %-26s %s' % (k, a, ' '.join(map(str, tk)), 'HIT' if a in tk else 'miss'))
