# -*- coding: utf-8 -*-
"""只读：契约锁分界前后对照 + Top-8 churn 实测。"""
import json
import math

d = json.load(open('data/archive/prediction_archive.json', encoding='utf-8'))
keys = sorted(d.keys())
PK = ['wan', 'qian', 'bai', 'shi', 'ge']


def seg(lo, hi):
    hits = n = 0
    per = {}
    for k in keys:
        if not (lo <= k <= hi):
            continue
        r = d[k]
        p, a = r.get('predictions'), r.get('actual')
        if not isinstance(p, dict) or not isinstance(a, dict):
            continue
        for pk in PK:
            tk = p.get(pk, {}).get('top_k')
            if not tk:
                continue
            n += 1
            h = 1 if int(a[pk]) in [int(x) for x in tk[:8]] else 0
            hits += h
            per.setdefault(pk, [0, 0])
            per[pk][0] += h
            per[pk][1] += 1
    return hits, n, per


def z(p_hat, n, p0=0.80):
    if n == 0:
        return float('nan')
    se = math.sqrt(p0 * (1 - p0) / n)
    return (p_hat - p0) / se


print('=' * 84)
print('【D】契约锁分界前后对照（契约锁结构 2026-08-31 落地 ≈ 期号 2026229）')
print('=' * 84)
print('  区间                        N    命中率     z(H0=0.80)   判定')
for lo, hi, tag in [('2026070', '2026228', '锁前 (全段)'),
                    ('2026229', '2026264', '锁后 (全段)'),
                    ('2026191', '2026222', '锁前 近30期'),
                    ('2026223', '2026254', '锁后 近30期'),
                    ('2026255', '2026264', '最近10期')]:
    h, n, per = seg(lo, hi)
    if n == 0:
        continue
    r = h / n
    zz = z(r, n)
    v = '显著偏低' if zz < -1.96 else ('显著偏高' if zz > 1.96 else '未显著')
    print('  %-24s %4d   %.4f    %+.2f       %s' % (tag, n, r, zz, v))

# 锁前 vs 锁后 两比例 z 检验
h1, n1, _ = seg('2026070', '2026228')
h2, n2, _ = seg('2026229', '2026264')
if n1 and n2:
    p1, p2 = h1 / n1, h2 / n2
    pp = (h1 + h2) / (n1 + n2)
    se = math.sqrt(pp * (1 - pp) * (1 / n1 + 1 / n2))
    zz = (p2 - p1) / se if se else 0
    print()
    print('  锁后 − 锁前 = %+.4f  (%.4f → %.4f)  两比例 z = %+.2f  %s'
          % (p2 - p1, p1, p2, zz, '显著' if abs(zz) > 1.96 else '未显著'))

print()
print('=' * 84)
print('【E】Top-8 churn 实测（相邻期选号集合变动 = 用户观感"跳号"的直接来源）')
print('=' * 84)
prev = None
tot_chg = tot_dg = 0
per_pos = {}
for k in keys:
    r = d[k]
    p = r.get('predictions')
    if not isinstance(p, dict):
        continue
    cur = {pk: set(int(x) for x in p.get(pk, {}).get('top_k', [])[:8]) for pk in PK}
    if prev is not None:
        for pk in PK:
            chg = len(cur[pk] - prev[pk])
            tot_chg += chg
            tot_dg += 8
            a, b = per_pos.get(pk, (0, 0))
            per_pos[pk] = (a + chg, b + 8)
    prev = cur

print('  位置    平均换号数/期(0~8)    换号率')
for pk in PK:
    c, t = per_pos.get(pk, (0, 0))
    print('   %-6s      %.3f              %.1f%%' % (pk, c / (t / 8) if t else 0, 100 * c / t if t else 0))
print('  全体       %.3f              %.1f%%' % (tot_chg / (tot_dg / 8), 100 * tot_chg / tot_dg))
print()
print('  参考：若每期独立随机选 8/10 号，期望换号数 = 8×(2/10) = 1.60/期 (20.0%)')
print('  ⇒ churn 高于 1.60 说明输出集在"无谓跳动"（i.i.d. 下不带来收益，只增扰动）')
