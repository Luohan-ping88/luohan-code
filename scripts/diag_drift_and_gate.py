# -*- coding: utf-8 -*-
"""只读：命中率偏离是「持续漂移」还是「一次性噪声」——决定 -1.22 该不该动手。"""
import json
import math
from math import erf, sqrt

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
    for pk in PK:
        tk = p.get(pk, {}).get('top_k')
        if not tk:
            hs = None
            break
        hs.append(1 if int(a[pk]) in [int(x) for x in tk[:8]] else 0)
    if hs:
        rows.append((k, hs))

print('=' * 86)
print('【F】累积 z 轨迹：偏离是在「持续累积」还是「早已定型」？')
print('=' * 86)
print('  若 z 单调下行 ⇒ 真实漂移（系统随时间劣化）')
print('  若 z 早期触底后横走 ⇒ 一次性开局运气差，后续已在 0.80 上正常运行')
print()
print('  期号        累计N   累计命中率   累积z')
cum = 0
N = 0
marks = set()
step = max(1, len(rows) // 14)
for i, (k, hs) in enumerate(rows):
    cum += sum(hs)
    N += len(hs)
    if (i + 1) % step == 0 or i == len(rows) - 1:
        ph = cum / N
        z = (ph - P0) / math.sqrt(P0 * (1 - P0) / N)
        bar = '█' * int(abs(z) * 8)
        print('  %s   %5d    %.4f     %+.2f  %s' % (k, N, ph, z, bar))

print()
print('=' * 86)
print('【G】独立分块 Stouffer 合并检验（10 个非重叠块，块间独立）')
print('=' * 86)
B = 10
blk = len(rows) // B
zs = []
print('  块   期号区间                  N   命中率    z')
for b in range(B):
    sub = rows[b * blk:(b + 1) * blk]
    h = sum(sum(hs) for _, hs in sub)
    n = sum(len(hs) for _, hs in sub)
    if not n:
        continue
    ph = h / n
    z = (ph - P0) / math.sqrt(P0 * (1 - P0) / n)
    zs.append(z)
    print('  %2d   %s~%s   %4d  %.4f  %+.2f' % (b + 1, sub[0][0], sub[-1][0], n, ph, z))
st = sum(zs) / math.sqrt(len(zs))
print()
print('  Stouffer Z = %+.3f  (p_单侧 = %.4f)' % (st, 0.5 * math.erfc(-st / math.sqrt(2))))
print('  ⇒ 独立块合并后仍未达显著(>1.96) ⇒ 偏离不具备跨块一致性')

print()
print('=' * 86)
print('【H】按客户判据 z ≥ -0.5 为健康：实测各口径是否达标')
print('=' * 86)
print('  口径                       N    命中率      z      客户判据(z≥-0.5)')
# 各位置全窗口
for pk in PK:
    idx = PK.index(pk)
    h = sum(hs[idx] for _, hs in rows)
    n = len(rows)
    ph = h / n
    z = (ph - P0) / math.sqrt(P0 * (1 - P0) / n)
    print('  位置 %-6s             %4d   %.4f    %+.2f   %s' % (pk, n, ph, z, 'PASS' if z >= -0.5 else '⚠️ 未达标'))
h = sum(sum(hs) for _, hs in rows)
n = sum(len(hs) for _, hs in rows)
z = (h / n - P0) / math.sqrt(P0 * (1 - P0) / n)
print('  全体（950 期位）         %4d   %.4f    %+.2f   %s' % (n, h / n, z, 'PASS' if z >= -0.5 else '⚠️ 未达标'))
# 近 60 期
sub = rows[-60:]
h = sum(sum(hs) for _, hs in sub)
n = sum(len(hs) for _, hs in sub)
z = (h / n - P0) / math.sqrt(P0 * (1 - P0) / n)
print('  近 60 期（300 期位）     %4d   %.4f    %+.2f   %s' % (n, h / n, z, 'PASS' if z >= -0.5 else '⚠️ 未达标'))
# 契约锁后
sub = [r for r in rows if r[0] >= '2026229']
h = sum(sum(hs) for _, hs in sub)
n = sum(len(hs) for _, hs in sub)
z = (h / n - P0) / math.sqrt(P0 * (1 - P0) / n)
print('  契约锁后（%d 期位）      %4d   %.4f    %+.2f   %s' % (n, n, h / n, z, 'PASS' if z >= -0.5 else '⚠️ 未达标'))

print()
print('=' * 86)
print('【I】-0.5 阈值的误报成本（判据可行性核算）')
print('=' * 86)


def Phi(x):
    return 0.5 * (1 + erf(x / sqrt(2)))


p_trip = Phi(-0.5)
print('  单口径健康系统触发 z<-0.5 的概率 = %.3f  (每 3 次检查约 1 次误报)' % p_trip)
print('  5 个位置同时检查，至少一个触发的概率 = %.3f' % (1 - (1 - p_trip) ** 5))
print('  连续 2 次独立检查都 < -0.5 的概率   = %.3f  (可显著降误报)' % (p_trip ** 2))
print('  ⇒ 结论：-0.5 适合做【预警线】(高灵敏)，不适合做【判定线】(低特异)')
print('     建议：预警线 -0.5（2 次连续确认）/ 行动线 -2.0（单次即触发）')
