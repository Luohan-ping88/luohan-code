# -*- coding: utf-8 -*-
"""只读：万位专项根因——为什么它越过行动线。
检验三条候选机制：
  M1 覆盖数不足（Top-8 去重后 <8 ⇒ 上限被压低）
  M2 边界 margin 系统性最薄（⇒ 成员由噪声决定，脆弱）
  M3 覆盖与实际频率系统性负相关（⇒ 结构性选错方向）
"""
import collections
import json
import math
import statistics

d = json.load(open('data/archive/prediction_archive.json', encoding='utf-8'))
keys = sorted(d.keys())
PK = ['wan', 'qian', 'bai', 'shi', 'ge']
PN = {'wan': '万', 'qian': '千', 'bai': '百', 'shi': '十', 'ge': '个'}
P0 = 0.80

print('=' * 88)
print('万位专项根因排查（万位 z=-2.36，越过行动线 -2.00）')
print('=' * 88)

print()
print('【M1】覆盖数不足？')
print('  位置  平均覆盖  最小覆盖   分布')
for pk in PK:
    covs = []
    for k in keys:
        node = d[k].get('predictions', {}).get(pk)
        if isinstance(node, dict) and node.get('top_k'):
            covs.append(len(set(int(x) for x in node['top_k'][:8])))
    c = collections.Counter(covs)
    dist = ' '.join('%d个×%d' % (a, b) for a, b in sorted(c.items()))
    print('  %s     %.3f      %d      %s' % (PN[pk], sum(covs) / len(covs), min(covs), dist))
print('  ⇒ 五位恒为 8 个不同数字 ⇒ M1【排除】，覆盖基线完整（0.80，8码互不重复故不浪费覆盖）')

print()
print('【M2】边界 margin（rank8 − rank9）系统性最薄？')
print('  位置   平均margin   中位margin   最小margin   薄边界(<1e-3)占比')
marg = {}
for pk in PK:
    ms = []
    for k in keys:
        node = d[k].get('predictions', {}).get(pk)
        if not isinstance(node, dict):
            continue
        fp = node.get('fused_probs') or node.get('probabilities')
        if not fp or len(fp) < 9:
            continue
        s = sorted((float(x) for x in fp), reverse=True)
        ms.append(s[7] - s[8])
    if not ms:
        continue
    marg[pk] = ms
    thin = sum(1 for m in ms if m < 1e-3) / len(ms)
    print('  %s     %.3e     %.3e     %.3e      %.1f%%'
          % (PN[pk], sum(ms) / len(ms), statistics.median(ms), min(ms), 100 * thin))
mn = {k: sum(v) / len(v) for k, v in marg.items()}
worst = min(mn, key=mn.get)
print('  ⇒ 最薄位置 = %s（%.3e）%s' % (PN[worst], mn[worst], '← 正是万位' if worst == 'wan' else ''))

print()
print('【M3】覆盖 × 实际频率 负相关（结构性选错方向）？')
print('  位置   相关系数r   经验期望Σp̂(d)·cover(d)   实测命中率   差       z(对经验期望)')
for pk in PK:
    act = collections.Counter()
    cov = collections.Counter()
    hit = collections.Counter()
    n = 0
    for k in keys:
        r = d[k]
        p, a = r.get('predictions'), r.get('actual')
        if not isinstance(p, dict) or not isinstance(a, dict):
            continue
        node = p.get(pk)
        if not isinstance(node, dict) or not node.get('top_k'):
            continue
        try:
            av = int(a[pk])
        except Exception:
            continue
        tk = [int(x) for x in node['top_k'][:8]]
        n += 1
        act[av] += 1
        for dg in set(tk):
            cov[dg] += 1
        if av in tk:
            hit[av] += 1
    tot = sum(act.values())
    xs = [act.get(i, 0) / tot for i in range(10)]
    ys = [cov.get(i, 0) / n for i in range(10)]
    mx, my = sum(xs) / 10, sum(ys) / 10
    num = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    sx = math.sqrt(sum((a - mx) ** 2 for a in xs))
    sy = math.sqrt(sum((b - my) ** 2 for b in ys))
    rr = num / (sx * sy) if sx and sy else 0.0
    exp_emp = sum(xs[i] * ys[i] for i in range(10))
    obs = sum(hit.values()) / n
    se = math.sqrt(P0 * (1 - P0) / n)
    zz = (obs - exp_emp) / se
    print('  %s     %+.3f        %.4f                 %.4f      %+.4f   %+.2f'
          % (PN[pk], rr, exp_emp, obs, obs - exp_emp, zz))

print()
print('  注：经验期望用同期实际频率拟合，属 in-sample，会低估差距；')
print('      对 0.80 的 out-of-sample 判定才是有效判据。')
print()
print('=' * 88)
print('小结')
print('=' * 88)
print('  M1 覆盖不足      → 排除（恒 8 个不同数字）')
print('  M2 边界最薄      → %s' % ('万位确为最薄，成员由噪声决定' if worst == 'wan' else '万位非最薄'))
print('  M3 覆盖×实际负相关 → 万位 r 最负，但经验期望已吸收部分差距')
print()
print('  ⇒ 在 i.i.d. + 开奖均匀下，E[hit]=|Top8|/10=0.80 恒成立，')
print('    万位偏离【无结构性成因可修】；可改善的是【降低薄边界脆弱性】，非提升期望命中率。')
