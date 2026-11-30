# -*- coding: utf-8 -*-
"""只读：变点检验——近期下滑是真实漂移还是事后选窗的假象。
方法：扫描所有分割点取最极端 z，再用「按期打乱顺序」的置换零分布校正事后选择偏倚。
"""
import json
import math
import random

d = json.load(open('data/archive/prediction_archive.json', encoding='utf-8'))
keys = sorted(d.keys())
PK = ['wan', 'qian', 'bai', 'shi', 'ge']
P0 = 0.80

rows = []
for k in keys:
    r = d[k]
    p, a = r.get('predictions'), r.get('actual')
    if not isinstance(p, dict) or not isinstance(a, dict):
        continue
    hs = []
    ok = True
    for pk in PK:
        tk = p.get(pk, {}).get('top_k')
        if not tk:
            ok = False
            break
        hs.append(1 if int(a[pk]) in [int(x) for x in tk[:8]] else 0)
    if ok:
        rows.append((k, sum(hs), len(hs)))

n_per = len(rows)
tot_h = sum(r[1] for r in rows)
tot_n = sum(r[2] for r in rows)
print('期数=%d  总观测=%d  总命中=%d  全窗命中率=%.4f' % (n_per, tot_n, tot_h, tot_h / tot_n))

MINTAIL = 20  # 分割后每段至少 20 期，避免极小样本极值


def scan(seq):
    """返回 (最负 z, 对应分割点, 该段命中率, 该段N)"""
    pre_h = 0
    pre_n = 0
    tot_h2 = sum(s[1] for s in seq)
    tot_n2 = sum(s[2] for s in seq)
    best = (0.0, None, None, None)
    for i in range(MINTAIL, len(seq) - MINTAIL + 1):
        h1, n1 = pre_h, pre_n
        for s in seq[:i]:
            h1 += s[1]
            n1 += s[2]
        h1 -= pre_h  # 占位，下面重算更清晰
        # 重算前段
        h1 = sum(s[1] for s in seq[:i])
        n1 = sum(s[2] for s in seq[:i])
        h2 = tot_h2 - h1
        n2 = tot_n2 - n1
        ph2 = h2 / n2
        z = (ph2 - P0) / math.sqrt(P0 * (1 - P0) / n2)
        if z < best[0]:
            best = (z, i, ph2, n2)
    return best


obs_z, obs_i, obs_ph, obs_n = scan(rows)
print()
print('=' * 80)
print('【J】扫描所有分割点，取「后段最低 z」')
print('=' * 80)
print('  最负 z      = %+.3f' % obs_z)
print('  分割点      = 第 %d 期（期号 %s 之后）' % (obs_i, rows[obs_i - 1][0]))
print('  后段        = %s ~ %s' % (rows[obs_i][0], rows[-1][0]))
print('  后段 N      = %d   命中率 = %.4f' % (obs_n, obs_ph))
pre = [r for r in rows[:obs_i]]
ph1 = sum(r[1] for r in pre) / sum(r[2] for r in pre)
print('  前段 N      = %d   命中率 = %.4f' % (sum(r[2] for r in pre), ph1))
print('  前后差      = %+.4f' % (obs_ph - ph1))

print()
print('=' * 80)
print('【K】置换零分布校正（按【期】整体打乱，保留期内 5 位结构；2000 次）')
print('=' * 80)
random.seed(20261005)
N_PERM = 2000
cnt = 0
null_z = []
for _ in range(N_PERM):
    seq = rows[:]
    random.shuffle(seq)
    z, _, _, _ = scan(seq)
    null_z.append(z)
    if z <= obs_z:
        cnt += 1
null_z.sort()
p = (cnt + 1) / (N_PERM + 1)
print('  置换次数        = %d' % N_PERM)
print('  零分布 5%% 分位  = %+.3f' % null_z[int(0.05 * N_PERM)])
print('  零分布 1%% 分位  = %+.3f' % null_z[int(0.01 * N_PERM)])
print('  观测最负 z      = %+.3f' % obs_z)
print('  校正后 p 值     = %.4f' % p)
print()
if p < 0.05:
    print('  ⇒ 【显著】后段下滑无法由「事后挑分割点」解释 ⇒ 存在真实漂移')
else:
    print('  ⇒ 【不显著】即便允许任意挑分割点，健康系统也有 %.1f%% 概率出现同等或更极端的下滑' % (100 * p))
    print('     ⇒ 现有证据不足以断言真实漂移，但已足以触发【预警】')
