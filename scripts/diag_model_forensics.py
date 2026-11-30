# -*- coding: utf-8 -*-
"""只读：逐模型体检——找出拖累集成的退化/偏置模型。"""
import collections
import json
import math

d = json.load(open('data/archive/prediction_archive.json', encoding='utf-8'))
keys = sorted(d.keys())
PK = ['wan', 'qian', 'bai', 'shi', 'ge']
PN = {'wan': '万', 'qian': '千', 'bai': '百', 'shi': '十', 'ge': '个'}
P0 = 0.80

models = set()
for k in keys:
    for pk in PK:
        mtk = d[k].get('predictions', {}).get(pk, {}).get('model_top_k')
        if isinstance(mtk, dict):
            models.update(mtk.keys())
models = sorted(models)
print('检测到模型:', models)
print()

DEG = tuple(range(8))  # [0..7] 退化型

print('=' * 92)
print('【L1】逐模型退化率：top_k ∈ {[0..7] 恒定型, 去重后<8, 与上一期完全相同}')
print('=' * 92)
print('  %-14s %-8s %10s %10s %10s' % ('模型', '位置', '[0..7]占比', '去重<8占比', '与前期全同占比'))
degen_summary = {}
for m in models:
    for pk in PK:
        seq = []
        for k in keys:
            mtk = d[k].get('predictions', {}).get(pk, {}).get('model_top_k')
            if isinstance(mtk, dict) and m in mtk:
                seq.append((k, tuple(int(x) for x in mtk[m][:8])))
        if not seq:
            continue
        n = len(seq)
        c_deg = sum(1 for _, t in seq if t == DEG)
        c_dup = sum(1 for _, t in seq if len(set(t)) < 8)
        c_same = sum(1 for i in range(1, n) if seq[i][1] == seq[i - 1][1])
        degen_summary.setdefault(m, {})[pk] = (c_deg / n, c_dup / n, c_same / (n - 1))
        if c_deg / n > 0.05 or c_dup / n > 0.05 or c_same / (n - 1) > 0.20:
            print('  %-14s %-8s %9.1f%% %9.1f%% %12.1f%%  ⚠️'
                  % (m, PN[pk], 100 * c_deg / n, 100 * c_dup / n, 100 * c_same / (n - 1)))
print('  （仅列出异常行；未列出的组合退化率均低于阈值）')

print()
print('=' * 92)
print('【L2】逐模型 Top-8 命中率（H0: 0.80）——退化模型是否有系统性偏置')
print('=' * 92)
print('  %-14s %6s %8s %8s %8s %8s %8s %8s' % ('模型', '期数', '万', '千', '百', '十', '个', '全体'))
rows_out = []
for m in models:
    per = {}
    tot_h = tot_n = 0
    for pk in PK:
        h = n = 0
        for k in keys:
            r = d[k]
            a = r.get('actual')
            mtk = r.get('predictions', {}).get(pk, {}).get('model_top_k')
            if not isinstance(a, dict) or not isinstance(mtk, dict) or m not in mtk:
                continue
            try:
                av = int(a[pk])
            except Exception:
                continue
            n += 1
            if av in [int(x) for x in mtk[m][:8]]:
                h += 1
        per[pk] = (h / n if n else float('nan'), n)
        tot_h += h
        tot_n += n
    rows_out.append((m, per, tot_h / tot_n if tot_n else float('nan'), tot_n))
    print('  %-14s %6d %8.4f %8.4f %8.4f %8.4f %8.4f %8.4f'
          % (m, per['wan'][1], per['wan'][0], per['qian'][0], per['bai'][0],
             per['shi'][0], per['ge'][0], tot_h / tot_n))

print()
print('=' * 92)
print('【L3】融合 Top-8 命中率（对照基准）')
print('=' * 92)
for pk in PK:
    h = n = 0
    for k in keys:
        r = d[k]
        a, p = r.get('actual'), r.get('predictions')
        if not isinstance(a, dict) or not isinstance(p, dict):
            continue
        node = p.get(pk)
        if not isinstance(node, dict) or not node.get('top_k'):
            continue
        n += 1
        if int(a[pk]) in [int(x) for x in node['top_k'][:8]]:
            h += 1
    print('  %s  融合 Top-8 命中率 = %.4f (N=%d)  z=%+.2f'
          % (PN[pk], h / n, n, (h / n - P0) / math.sqrt(P0 * (1 - P0) / n)))

print()
print('=' * 92)
print('【L4】逐模型数字覆盖偏置：是否恒定排除某些数字')
print('=' * 92)
print('  %-14s %-6s  各数字进入 Top-8 的比例（0-9，均匀期望 0.80）' % ('模型', '位置'))
for m in models:
    for pk in ['wan']:
        cov = collections.Counter()
        n = 0
        for k in keys:
            mtk = d[k].get('predictions', {}).get(pk, {}).get('model_top_k')
            if isinstance(mtk, dict) and m in mtk:
                n += 1
                for dg in set(int(x) for x in mtk[m][:8]):
                    cov[dg] += 1
        if not n:
            continue
        s = ' '.join('%d:%.2f' % (dg, cov.get(dg, 0) / n) for dg in range(10))
        std = math.sqrt(sum((cov.get(dg, 0) / n - 0.8) ** 2 for dg in range(10)) / 10)
        print('  %-14s %-6s  %s   倾斜度σ=%.3f' % (m, PN[pk], s, std))
