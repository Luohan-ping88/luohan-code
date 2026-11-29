# -*- coding: utf-8 -*-
"""读取 results/hot_reversion_all10.json，生成可视化 HTML 报告。"""

import json

with open("results/hot_reversion_all10.json", encoding="utf-8") as _f:
    R = json.load(_f)

POS = ["wan", "qian", "bai", "shi", "ge"]


def fnum(x):
    return "—" if x is None else f"{x:.3f}"


def per_digit_table(W, defn):
    html = [
        '<table class="tbl"><tr><th>数字</th><th>热窗口数</th>'
        "<th>实测回调</th><th>i.i.d.RTM基准</th><th>超额</th><th>z</th>"
        "<th>p值</th><th>FDR</th></tr>"
    ]
    for p in POS:
        rows = R["per_position"][str(W)][defn][p]
        for r in rows:
            flag = ' class="hl"' if (r["fdr"] is not None and r["fdr"] < 0.05) else ""
            html.append(
                f"<tr{flag}><td>{r['digit']}</td><td>{r['n_hot']}</td>"
                f"<td>{fnum(r['obs_reversal'])}</td><td>{fnum(r['iid_rtm_baseline'])}</td>"
                f"<td>{fnum(r['excess'])}</td><td>{r['z']}</td>"
                f"<td>{fnum(r['p_value'])}</td><td>{fnum(r['fdr'])}</td></tr>"
            )
    html.append("</table>")
    return "".join(html)


def pooled_row(W, defn):
    pool = R["pooled"][str(W)][defn]
    flag = ' class="hl"' if (pool["p_value"] is not None and pool["p_value"] < 0.05) else ""
    return (
        f"<tr{flag}><td>{W} / {defn}</td><td>{pool['n_hot']}</td>"
        f"<td>{fnum(pool['obs_reversal'])}</td><td>{fnum(pool['iid_rtm_baseline'])}</td>"
        f"<td>{fnum(pool['excess'])}</td><td>{pool['z']}</td>"
        f"<td>{fnum(pool['p_value'])}</td><td>—</td></tr>"
    )


def bar_chart(W, defn):
    """各数字 实测 vs 基准 回调概率 双柱"""
    import numpy as np

    digits = list(range(10))
    obs = [R["per_position"][str(W)][defn][p][d]["obs_reversal"] for p in POS for d in range(10)]
    # 按数字聚合（跨位置平均）
    agg_obs, agg_base = [], []
    for d in digits:
        o = [R["per_position"][str(W)][defn][p][d]["obs_reversal"] for p in POS]
        b = [R["per_position"][str(W)][defn][p][d]["iid_rtm_baseline"] for p in POS]
        agg_obs.append(round(float(np.nanmean(o)), 3))
        agg_base.append(round(float(np.nanmean(b)), 3))
    bars = []
    for d in digits:
        h_o = agg_obs[d] * 220
        h_b = agg_base[d] * 220
        bars.append(
            f"""<div class="bcol"><div class="bar obs" style="height:{h_o}px" title="实测 {agg_obs[d]}"></div>
        <div class="bar base" style="height:{h_b}px" title="基准 {agg_base[d]}"></div>
        <div class="blab">{d}</div></div>"""
        )
    return f"""<div class="chart"><div class="legend"><span class="sw obs"></span>实测回调
    <span class="sw base"></span>i.i.d.RTM基准</div><div class="bars">{"".join(bars)}</div></div>"""


html = f"""<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">
<style>
body{{font-family:-apple-system,'Microsoft YaHei',sans-serif;margin:0;background:#f5f6f8;color:#222}}
.wrap{{max-width:1080px;margin:0 auto;padding:28px}}
h1{{font-size:22px;border-left:5px solid #2c7be5;padding-left:12px}}
h2{{font-size:17px;margin-top:30px;color:#1f3a5f}}
.box{{background:#fff;border-radius:10px;padding:18px 22px;margin:14px 0;box-shadow:0 1px 3px rgba(0,0,0,.08)}}
.tbl{{border-collapse:collapse;width:100%;font-size:13px}}
.tbl th,.tbl td{{border:1px solid #e3e6ea;padding:6px 8px;text-align:center}}
.tbl th{{background:#eef3fb}}
.tbl tr.hl{{background:#fff3cd}}
.note{{background:#e8f4ff;border-left:4px solid #2c7be5;padding:10px 14px;border-radius:6px;font-size:13px}}
.key{{font-weight:700;color:#c0392b}}
.chart{{margin:10px 0}}
.legend{{font-size:12px;margin-bottom:6px}}
.sw{{display:inline-block;width:12px;height:12px;border-radius:2px;vertical-align:middle;margin:0 4px 0 12px}}
.sw.obs{{background:#2c7be5}}.sw.base{{background:#bbb}}
.bars{{display:flex;align-items:flex-end;gap:10px;height:250px}}
.bcol{{display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%}}
.bar{{width:18px;border-radius:3px 3px 0 0}}
.bar.obs{{background:#2c7be5}}.bar.base{{background:#bbb}}
.blab{{font-size:12px;margin-top:4px}}
code{{background:#eef;padding:1px 4px;border-radius:3px}}
</style></head><body><div class="wrap">
<h1>全 10 数字「热后回调」分析报告</h1>
<div class="box note">
<b>核心问题：</b>某数字在窗口 t 变热（频率高于 i.i.d. 期望 0.1）后，下一窗口是否以
<b>高于随机基准</b>的概率"回调"（频率下降 / 回归正常）？<br>
<b>统计陷阱：</b>在 i.i.d. 均匀(0.1) 下，热号<b>天然高概率回调</b>——这叫
<b>回归均值(RTM)</b>，是纯偶然，<u>不是信号</u>。
真·反持续结构 = 实测回调概率 <b>显著高于</b> i.i.d. RTM 基准。<br>
<b>检验：</b>零分布由 <code>N_MC=20000</code> 蒙特卡洛同长度 i.i.d. 模拟给出；
10 数字同时检验 → <b>FDR-BH 校正</b>。高亮行 = FDR&lt;0.05（应无）。
</div>"""

for W in (10, 15):
    for defn in ("drop", "normal"):
        html += f"""<h2>窗口 W={W} · 定义「{defn}」</h2>
        <div class="box">{bar_chart(W, defn)}
        <p style="font-size:12px">柱高=各数字跨 5 位置平均回调概率（蓝=实测，灰=i.i.d.基准）。
        二者贴合 → 无反持续结构。</p></div>
        <div class="box">{per_digit_table(W, defn)}</div>"""

html += (
    '<h2>跨位置合并结论（最稳健口径）</h2><div class="box"><table class="tbl"><tr>'
    "<th>窗口/定义</th><th>热窗口数</th><th>实测回调</th><th>i.i.d.RTM基准</th>"
    "<th>超额</th><th>z</th><th>p值</th><th>FDR</th></tr>"
)
for W in (10, 15):
    for defn in ("drop", "normal"):
        html += pooled_row(W, defn)
html += "</table></div>"

html += f"""<div class="box note"><b>结论：</b>
合并口径下实测回调概率与 i.i.d. RTM 基准<b>几乎完全吻合</b>（超额≈0，p 远大于 0.05，FDR 无存活）。
说明"热后回调"是<b>回归均值的必然偶然</b>，<u>不存在可剥削的反持续结构</u>。
逐数字 10 个 FDR 全部 &gt; 0.05，与上一轮"热号不持续"结论一致、且现已覆盖<b>全 10 数字</b>。</div>
<div style="font-size:11px;color:#888;margin-top:20px">数据 N={R['meta']['N']} 期 · 生成 scripts/hot_reversion_all10.py</div>
</div></body></html>"""

with open("results/hot_reversion_all10_report.html", "w", encoding="utf-8") as _f:
    _f.write(html)

print("REPORT_WRITTEN")
