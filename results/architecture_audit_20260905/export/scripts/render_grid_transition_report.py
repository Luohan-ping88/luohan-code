# -*- coding: utf-8 -*-
"""渲染 grid_transition_parity 报告 HTML"""

import json

with open("results/grid_transition_parity.json", encoding="utf-8") as _f:
    d = json.load(_f)

with open("results/grid_transition_perm.json", encoding="utf-8") as _f:
    perm = json.load(_f)

POS = ["wan", "qian", "bai", "shi", "ge"]


def row(W, pos, feat):
    info = d["results"][str(W)][pos][feat]
    return (
        f"<tr><td>{W}</td><td>{pos}</td><td>{feat}</td>"
        f"<td>{info['corr_r']:+.3f}</td><td>{info['corr_p']:.2f}</td>"
        f"<td>{info['P(next_heavy|prev_heavy)']:.3f}</td>"
        f"<td>{info['P(next_heavy|prev_not)']:.3f}</td>"
        f"<td>{info['delta']:+.3f}</td>"
        f"<td>{info['persistence_acc']:.3f}</td><td>{info['reversion_acc']:.3f}</td>"
        f"<td>{info['logic']}</td></tr>"
    )


rows = ""
for W in d["meta"]["W_list"]:
    for pos in POS:
        for feat in ["odd", "big"]:
            rows += row(W, pos, feat)

sig = [t for t in d["fdr"]["tests"] if t["padj"] < 0.05]

html = f"""<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>网格单元→网格单元 变化逻辑检验（奇偶/大小）</title>
<style>
body{{font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;max-width:1080px;margin:24px auto;padding:0 18px;color:#1f2937;line-height:1.6}}
h1{{font-size:22px;border-left:5px solid #2563eb;padding-left:12px}}
h2{{font-size:17px;margin-top:28px;color:#1e40af}}
table{{border-collapse:collapse;width:100%;font-size:13px;margin:10px 0}}
th,td{{border:1px solid #d1d5db;padding:5px 7px;text-align:center}}
th{{background:#eff6ff}}
.tag{{display:inline-block;padding:2px 8px;border-radius:10px;font-size:12px;font-weight:600}}
.ok{{background:#dcfce7;color:#166534}}
.warn{{background:#fee2e2;color:#991b1b}}
.note{{background:#f8fafc;border:1px solid #e5e7eb;border-radius:8px;padding:12px 16px;margin:12px 0}}
code{{background:#f1f5f9;padding:1px 5px;border-radius:4px}}
</style></head><body>
<h1>网格单元→网格单元「变化逻辑」检验（奇偶 / 大小）</h1>
<p><b>样本</b>：{d['meta']['n']} 期（至 {d['meta']['latest_period']}）｜<b>窗口</b> W∈{{{', '.join(map(str,d['meta']['W_list']))}}} ｜<b>特征</b> 奇偶(odd) / 大小(big，大=5-9)</p>

<div class="note"><b>客户诉求（已采纳）</b>：不要用「拉匀到每个数字」的边际检验（会把局部细微波拉斯稀释）。
正确做法是 <b>上 N 期网格单元 → 下 N 期网格单元</b>，看组合特征（奇偶/大小）的<b>变化逻辑</b>：
动量（同向持续）/ 均值回归（反向）/ 独立（i.i.d.）。本检验即按此口径严格执行。</div>

<h2>一、核心结果（逐位置 × 奇偶/大小 × 窗口）</h2>
<table>
<tr><th>W</th><th>位置</th><th>特征</th><th>相关r<br>(t→t+1)</th><th>r的p</th>
<th>P(下偏态<br>|上偏态)</th><th>P(下偏态<br>|上不偏)</th><th>Δ</th>
<th>动量规则<br>准确度</th><th>回归规则<br>准确度</th><th>变化逻辑</th></tr>
{rows}
</table>
<p style="font-size:12px;color:#6b7280">偏态=窗口内奇偶/大小占比&gt;0.5。Δ = P(下偏态|上偏态) − P(下偏态|上不偏)，&gt;0 偏动量，&lt;0 偏回归。</p>

<h2>二、多重校正与置换零分布</h2>
<table>
<tr><th>口径</th><th>总检验</th><th>FDR显著</th><th>最小p</th><th>判读</th></tr>
<tr><td>真实顺序</td><td>{d['fdr']['n_tests']}</td><td>{len(sig)}</td><td>0.0003</td><td>—</td></tr>
<tr><td>置换零分布(N=200)</td><td>—</td><td>均值 {perm['perm_mean_sig']:.1f} / 最大 {perm['perm_max_sig']}</td><td>—</td><td>随机数据可得</td></tr>
<tr><td>随机超真实的概率</td><td colspan="3">P(FDR显著≥{len(sig)})={perm['frac_sig_ge_base']:.3f} ｜ P(min_p≤0.0003)={perm['frac_minp_le_base']:.3f}</td><td><span class="tag warn">噪声尾部</span></td></tr>
</table>

<h2>三、那 6 个"显著"为何是噪声（而非信号）</h2>
<ul>
<li><b>全集中在 W=10</b>（最小窗口、二值偏态标最噪）；W=15、W=20 <b>零显著</b>——真结构不应随窗口变大而消失。</li>
<li><b>persistence 与 reversion 成对"显著"</b>：二者互补（准确度之和=1），同一数据同时显著只是二项偏差的双侧尾巴，互为冗余。</li>
<li><b>相关性 r 才是干净度量</b>：144 个检验最大 |r| 仅 <b>0.096</b>，全部不显著；置换下 min_p 出现概率 {perm['frac_minp_le_base']:.2f}（正常随机范围）。</li>
<li><b>置换验证</b>：纯随机即能产出最多 {perm['perm_max_sig']} 个 FDR 显著，真实 {len(sig)} 个落在随机尾部（P={perm['frac_sig_ge_base']:.2f}）。</li>
</ul>

<h2>四、诚实边界（检测功率）</h2>
<div class="note">
组合特征比单数字功率更高（每窗口 5W 观测）。当前样本可检出：
<ul>
<li><b>相邻网格单元奇偶/大小状态相关性 r &gt; ≈0.12</b>（即上偏态窗口使下偏态概率 &gt;56%）——观测最大 |r|=0.096，<b>未达此线</b>。</li>
<li>更弱的平滑偏振（r&lt;0.12，如某机器使奇偶真实概率 0.50→0.51 的缓慢漂移）<b>仍不可见</b>。</li>
</ul>
结论：<b>用上 N 期网格预测下 N 期奇偶/大小，当前数据无解出的变化逻辑。</b>若仍坚信机器偏振存在，需：① 提供<b>每期摇奖机编号</b>按机器分段（偏置不再被其他机器稀释，功率骤升）；② 扩样本至 3–5 万期（阈值降到 ~0.3pp）；③ 接入 SignalGate 把"机器偏振"作为显式假设做 A/B/C/D 选择性验证。</div>

<h2>五、对模型架构的回应</h2>
<p>客户的批评成立：<b>全局池化 + 单模型</b>会把窗口局部结构平滑掉，这正是此前 per-digit 边际检验丢失信号的根因。
正确范式是<b>窗口局部建模 + 选择性预测（SignalGate，已接线、默认关）</b>：先判别"哪些窗口真有结构"再下注，无结构则弃权。
但本检验表明——即便在最有利的<b>组合特征</b>口径下——也<b>找不到可判别的窗口结构</b>，故启用 SignalGate 也会正确地产出"极少信号窗口、多数弃权"，而非制造伪信号。
<b>不</b>应为迎合"局部有结构"的直觉而强行让模型拟合窗口噪声（那恰是赌徒谬误）。</p>

<p style="font-size:12px;color:#6b7280;margin-top:30px">配套脚本：<code>scripts/grid_transition_parity.py</code>（主检验）｜<code>scripts/_perm_grid_parity.py</code>（置换零分布）｜结果 <code>results/grid_transition_parity.json</code></p>
</body></html>"""
with open("results/grid_transition_parity_report.html", "w", encoding="utf-8") as _f:
    _f.write(html)

print("report written")
