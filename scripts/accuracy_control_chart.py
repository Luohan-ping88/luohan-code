# -*- coding: utf-8 -*-
"""准确率控制图（只读诊断 + 状态落盘）

判据（客户 2026-10-05 拍板：健康值 z 须 ≥ -0.5）：
  - 预警线 WARN_Z  = -0.50   → 需连续 CONFIRM_N 次确认才升级（降误报）
  - 行动线 ACTION_Z = -2.00   → 单次即触发（严重偏离）
  - 健康            = z ≥ -0.50

零假设：i.i.d. + 开奖均匀 ⇒ P(hit) = |Top8|/10 = 0.80（恒等式，与选号无关）

只读输入：data/archive/prediction_archive.json
只写输出：logs/accuracy_control_state.json（本监控器自有状态，不碰任何生产台账）

退出码：0=HEALTHY  1=WARNING  2=ACTION  3=数据不足
"""
import json
import math
import os
import sys

ARCH = os.path.join('data', 'archive', 'prediction_archive.json')
STATE = os.path.join('logs', 'accuracy_control_state.json')
OUT_MD = os.path.join('logs', 'accuracy_control_latest.md')

P0 = 0.80
PK = ['wan', 'qian', 'bai', 'shi', 'ge']
PNAME = {'wan': '万', 'qian': '千', 'bai': '百', 'shi': '十', 'ge': '个'}
WARN_Z = -0.50
ACTION_Z = -2.00
CONFIRM_N = 2
LOCK_PERIOD = '2026229'  # 契约锁结构落地期号


def zscore(hits, n, p0=P0):
    if n <= 0:
        return float('nan')
    se = math.sqrt(p0 * (1 - p0) / n)
    return (hits / n - p0) / se


def load_rows(arch):
    d = json.load(open(arch, encoding='utf-8'))
    rows = []
    for k in sorted(d.keys()):
        r = d[k]
        p, a = r.get('predictions'), r.get('actual')
        if not isinstance(p, dict) or not isinstance(a, dict):
            continue
        hs = []
        ok = True
        for pk in PK:
            node = p.get(pk)
            if not isinstance(node, dict) or not node.get('top_k'):
                ok = False
                break
            tk = [int(x) for x in node['top_k'][:8]]
            hs.append(1 if int(a[pk]) in tk else 0)
        if ok:
            rows.append((k, hs))
    return rows


def margins(arch):
    """最新一期 rank8 - rank9 的边界 margin（薄边界 ⇒ 输出集易无谓跳动）"""
    d = json.load(open(arch, encoding='utf-8'))
    k = sorted(d.keys())[-1]
    r = d[k]
    p = r.get('predictions') or {}
    out = []
    for pk in PK:
        node = p.get(pk)
        if not isinstance(node, dict):
            continue
        fp = node.get('fused_probs') or node.get('probabilities')
        if not fp or len(fp) < 2:
            continue
        s = sorted((float(x) for x in fp), reverse=True)
        out.append((pk, s[7] - s[8] if len(s) >= 9 else float('nan')))
    return k, out


def main():
    if not os.path.exists(ARCH):
        print('ARCHIVE_NOT_FOUND: %s' % ARCH)
        return 3
    rows = load_rows(ARCH)
    if len(rows) < 30:
        print('INSUFFICIENT_DATA periods=%d' % len(rows))
        return 3

    scopes = []
    for pk in PK:
        idx = PK.index(pk)
        h = sum(r[1][idx] for r in rows)
        scopes.append(('位置 %s（全窗）' % PNAME[pk], h, len(rows)))
    h_all = sum(sum(r[1]) for r in rows)
    n_all = sum(len(r[1]) for r in rows)
    scopes.append(('全体（%d 期位）' % n_all, h_all, n_all))

    tail = rows[-60:]
    scopes.append(('近 60 期（%d 期位）' % sum(len(r[1]) for r in tail),
                   sum(sum(r[1]) for r in tail), sum(len(r[1]) for r in tail)))
    lock = [r for r in rows if r[0] >= LOCK_PERIOD]
    if lock:
        scopes.append(('契约锁后（%d 期位）' % sum(len(r[1]) for r in lock),
                       sum(sum(r[1]) for r in lock), sum(len(r[1]) for r in lock)))

    print('=' * 84)
    print('准确率控制图   零假设 P(hit)=|Top8|/10=0.80   预警线 %.2f   行动线 %.2f'
          % (WARN_Z, ACTION_Z))
    print('=' * 84)
    print('  %-22s %6s %8s %8s   %s' % ('口径', 'N', '命中率', 'z', '判定'))
    results = []
    worst = 0.0
    n_warn = 0
    n_action = 0
    for name, h, n in scopes:
        z = zscore(h, n)
        ph = h / n
        if z <= ACTION_Z:
            verdict = 'ACTION'
            n_action += 1
        elif z < WARN_Z:
            verdict = 'WARNING'
            n_warn += 1
        else:
            verdict = 'HEALTHY'
        worst = min(worst, z) if not math.isnan(z) else worst
        results.append({'scope': name, 'n': n, 'hits': h, 'rate': round(ph, 4),
                        'z': round(z, 3), 'verdict': verdict})
        print('  %-22s %6d %8.4f %+8.2f   %s' % (name, n, ph, z, verdict))

    # 连续确认：读历史状态
    st = {}
    if os.path.exists(STATE):
        try:
            st = json.load(open(STATE, encoding='utf-8'))
        except Exception:
            st = {}
    hist = st.get('worst_z_history', [])
    hist.append(round(worst, 3))
    hist = hist[-30:]
    recent_bad = 0
    for v in reversed(hist):
        if v < WARN_Z:
            recent_bad += 1
        else:
            break

    if n_action:
        overall = 'ACTION'
        code = 2
    elif recent_bad >= CONFIRM_N:
        overall = 'WARNING_CONFIRMED'
        code = 1
    elif n_warn:
        overall = 'WARNING_PENDING'
        code = 0
    else:
        overall = 'HEALTHY'
        code = 0

    print()
    print('  最差口径 z = %+.3f ；历史最近 %d 次连续低于预警线' % (worst, recent_bad))
    print('  总体判定 = %s' % overall)

    per, mg = margins(ARCH)
    print()
    print('  最新期 %s 的 rank8−rank9 边界 margin：' % per)
    for pk, m in mg:
        tag = ''
        if not math.isnan(m):
            tag = '   ← 薄边界（<1e-3），成员易被噪声翻转' if m < 1e-3 else ''
        print('    %s  %.3e%s' % (PNAME.get(pk, pk), m, tag))

    state = {
        'updated_at': __import__('time').strftime('%Y-%m-%d %H:%M:%S'),
        'periods': len(rows),
        'overall': overall,
        'worst_z': round(worst, 3),
        'consecutive_below_warn': recent_bad,
        'warn_z': WARN_Z,
        'action_z': ACTION_Z,
        'confirm_n': CONFIRM_N,
        'scopes': results,
        'worst_z_history': hist,
    }
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    with open(STATE, 'w', encoding='utf-8') as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

    lines = ['# 准确率控制图（最新）', '',
             '判据：健康 z ≥ %.2f ｜ 预警 %.2f（连续 %d 次确认）｜ 行动 %.2f（单次）'
             % (WARN_Z, WARN_Z, CONFIRM_N, ACTION_Z), '',
             '| 口径 | N | 命中率 | z | 判定 |', '|---|---:|---:|---:|---|']
    for r in results:
        lines.append('| %s | %d | %.4f | %+.2f | %s |' % (r['scope'], r['n'], r['rate'], r['z'], r['verdict']))
    lines += ['', '总体判定：**%s**（最差 z=%+.3f，连续 %d 次低于预警线）' % (overall, worst, recent_bad), '']
    with open(OUT_MD, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))

    print()
    print('状态已落盘 → %s' % STATE)
    print('报告已落盘 → %s' % OUT_MD)
    return code


if __name__ == '__main__':
    sys.exit(main())
