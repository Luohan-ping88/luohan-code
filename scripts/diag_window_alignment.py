# -*- coding: utf-8 -*-
"""只读：缺陷与下滑是否同期 + 0.80 恒等式前提（实际数字均匀性）复验。"""
import collections
import json
import math

d = json.load(open('data/archive/prediction_archive.json', encoding='utf-8'))
keys = sorted(d.keys())
PK = ['wan', 'qian', 'bai', 'shi', 'ge']
PN = {'wan': '万', 'qian': '千', 'bai': '百', 'shi': '十', 'ge': '个'}
P0 = 0.80

print('=' * 90)
print('【M-A】model_top_k 从哪一期开始记录？（判断是否与下滑同期）')
print('=' * 90)
first = last = None
cnt = 0
for k in keys:
    mtk = d[k].get('predictions', {}).get('wan', {}).get('model_top_k')
    if isinstance(mtk, dict) and mtk:
        cnt += 1
        if first is None:
            first = k
        last = k
print('  含 model_top_k 的期数 = %d / %d' % (cnt, len(keys)))
print('  首期 = %s   末期 = %s' % (first, last))
print('  契约锁结构落地期号 ≈ 2026229（2026-08-31 commit 953bdd2）')


def fused_rate(lo=None, hi=None):
    h = n = 0
    for k in keys:
        if lo and k < lo:
            continue
        if hi and k > hi:
            continue
        r = d[k]
        a, p = r.get('actual'), r.get('predictions')
        if not isinstance(a, dict) or not isinstance(p, dict):
            continue
        for pk in PK:
            node = p.get(pk)
            if not isinstance(node, dict) or not node.get('top_k'):
                continue
            n += 1
            if int(a[pk]) in [int(x) for x in node['top_k'][:8]]:
                h += 1
    return h, n, (h / n if n else float('nan'))


print()
print('=' * 90)
print('【M-B】分段融合命中率（看 model_top_k 窗口是否对应下滑段）')
print('=' * 90)
print('  %-22s %6s %8s %8s' % ('区间', 'N', '命中率', 'z'))
segs = [('2026070', '2026186'), ('2026187', first or '2026223'), (first or '2026224', '2026264')]
seen = set()
for lo, hi in segs:
    if (lo, hi) in seen:
        continue
    seen.add((lo, hi))
    h, n, r = fused_rate(lo, hi)
    if not n:
        continue
    z = (r - P0) / math.sqrt(P0 * (1 - P0) / n)
    print('  %-22s %6d %8.4f %+8.2f' % ('%s~%s' % (lo, hi), n, r, z))

print()
print('=' * 90)
print('【M-C】0.80 恒等式前提复验：实际开奖数字是否均匀（χ² 拟合优度, df=9）')
print('=' * 90)
print('  位置   χ²      p值      判定（p<0.05 ⇒ 拒绝均匀 ⇒ 0.80 恒等式前提失效）')
for pk in PK:
    cnt = collections.Counter()
    n = 0
    for k in keys:
        a = d[k].get('actual')
        if isinstance(a, dict) and pk in a:
            cnt[int(a[pk])] += 1
            n += 1
    if not n:
        continue
    e = n / 10
    chi2 = sum((cnt.get(i, 0) - e) ** 2 / e for i in range(10))
    # df=9 的卡方生存函数（用 Wilson–Hilferty 近似）
    df = 9
    x = chi2 / df
    zz = (x ** (1 / 3) - (1 - 2 / (9 * df))) / math.sqrt(2 / (9 * df))
    p = 0.5 * math.erfc(zz / math.sqrt(2))
    print('  %s    %6.2f   %.4f   %s' % (PN[pk], chi2, p, '拒绝均匀 ⚠️' if p < 0.05 else '与均匀一致 ✅'))

print()
print('=' * 90)
print('【M-D】逐模型 vs 融合：同窗口（含 model_top_k 的 %d 期）对照' % cnt)
print('=' * 90)
h, n, fr = fused_rate(first, last)
print('  融合 Top-8（同窗口） = %.4f  (N=%d)  z=%+.2f'
      % (fr, n, (fr - P0) / math.sqrt(P0 * (1 - P0) / n)))
print()
print('  %-14s %8s %8s %10s' % ('模型', '命中率', 'z', '与融合差'))
models = sorted({m for k in keys if isinstance(d[k].get('predictions', {}).get('wan', {}).get('model_top_k'), dict)
                 for m in d[k]['predictions']['wan']['model_top_k']})
for m in models:
    mh = mn = 0
    for k in keys:
        r = d[k]
        a = r.get('actual')
        if not isinstance(a, dict):
            continue
        if k < (first or '') or k > (last or ''):
            continue
        for pk in PK:
            mtk = r.get('predictions', {}).get(pk, {}).get('model_top_k')
            if not isinstance(mtk, dict) or m not in mtk:
                continue
            mn += 1
            if int(a[pk]) in [int(x) for x in mtk[m][:8]]:
                mh += 1
    if not mn:
        continue
    r_ = mh / mn
    zz = (r_ - P0) / math.sqrt(P0 * (1 - P0) / mn)
    print('  %-14s %8.4f %+8.2f %+10.4f' % (m, r_, zz, r_ - fr))
