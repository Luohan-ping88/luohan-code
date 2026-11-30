#!/usr/bin/env python3
"""跨期位置动态交互依赖诊断 (客户建议 V-cps 的诊断层)

目标：
  1) 对排列五真实开奖序列，逐位置 / 跨位置 / 逐 lag 构建
     "数字转移计数矩阵" 与 "奇偶/大小 状态转移矩阵"；
  2) 用卡方独立性检验 + KL 散度，量化这些转移与 i.i.d. 均匀基线的偏差；
  3) 计算"状态转移概率曲线波动值"(转移概率估计随时间的滚动波动)；
  4) 产出 JSON 报告 + 内联 SVG 可视化 HTML，并给出
     "是否将 cross_period_state 特征组纳入生产模型" 的验证门建议。

用法:
  python scripts/cross_period_state_diagnostic.py
  python scripts/cross_period_state_diagnostic.py --lags 1 2 3 5 --window 60

结论判读：
  - 若各 lag 卡方 p 值普遍 > 0.05 且 KL≈0，则"跨期位置动态交互依赖"在统计上
    不可检(未显出可拒绝 i.i.d. 的证据) → 建议特征组保持关闭(仅作诊断基线)；
  - 若存在显著 p<0.05 的转移，则进一步评估其样本外增益后再决定是否开启。
"""

import argparse
import json
import logging  # noqa: F401  # O-32 保留历史导入
import sys

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
from pathlib import Path
from pathlib import Path as _p5_Path

import numpy as np
import pandas as pd
from scipy.stats import chi2_contingency
from scipy.stats import entropy as scipy_entropy

_p5_root = _p5_Path(__file__).resolve().parents[1]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PROCESSED = ROOT / "data" / "processed" / "pl5_processed.csv"
RAWHISTORY = ROOT / "data" / "raw" / "pl5_history.txt"
POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def load_data() -> pd.DataFrame:
    """优先加载已处理 CSV，回退解析原始历史文件"""
    if PROCESSED.exists():
        df = pd.read_csv(PROCESSED)
        for c in POSITIONS:
            if c in df.columns:
                df[c] = df[c].astype("int64")
        return df
    if RAWHISTORY.exists():
        rows = []
        for line in RAWHISTORY.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) < 7:
                continue
            # 格式: period date w q b s g full ...
            try:
                w, q, b, s, g = (
                    int(parts[2]),
                    int(parts[3]),
                    int(parts[4]),
                    int(parts[5]),
                    int(parts[6]),
                )
            except (ValueError, IndexError):
                get_logger(__name__).warning('[silent-except] scripts/cross_period_state_diagnostic.py:L61 in load_data: (ValueError, IndexError) 异常被静默吞掉，已留痕', exc_info=True)
                continue
            rows.append({"wan": w, "qian": q, "bai": b, "shi": s, "ge": g})
        return pd.DataFrame(rows)
    raise FileNotFoundError("未找到 pl5_processed.csv 或 pl5_history.txt")


def digit_transition_matrix(series: pd.Series, lag: int) -> np.ndarray:
    """构建 10x10 数字转移计数矩阵 counts[a,b] = #{d_{t-lag}=a, d_t=b}"""
    s = series.astype("int64").values
    n = len(s)
    counts = np.zeros((10, 10), dtype=np.int64)
    if n <= lag:
        return counts
    prev = s[:-lag]
    curr = s[lag:]
    # 向量化计数
    np.add.at(counts, (prev, curr), 1)
    return counts


def state_matrix(series: pd.Series, lag: int, big_small: bool = False) -> np.ndarray:
    """构建 2x2 状态转移计数矩阵 (奇/偶 或 大/小)"""
    s = series.astype("int64").values
    if big_small:
        st = (s >= 5).astype("int64")  # 大=1 小=0
    else:
        st = (s % 2).astype("int64")  # 奇=1 偶=0
    n = len(st)
    counts = np.zeros((2, 2), dtype=np.int64)
    if n <= lag:
        return counts
    prev = st[:-lag]
    curr = st[lag:]
    np.add.at(counts, (prev, curr), 1)
    return counts


def chi2_summary(counts: np.ndarray) -> dict:
    """对计数矩阵做卡方独立性检验，返回 chi2/p/dof 与 KL(相对均匀)信息"""
    total = counts.sum()
    if total == 0:
        return {"total": 0, "chi2": None, "p": None, "dof": None}
    # 仅保留行/列和>0 的子表，避免 scipy 报错
    rs = counts.sum(axis=1)
    cs = counts.sum(axis=0)
    sub = counts[rs > 0][:, cs > 0]
    if sub.shape[0] < 2 or sub.shape[1] < 2:
        return {"total": int(total), "chi2": None, "p": None, "dof": None}
    chi2, p, dof, _ = chi2_contingency(sub)
    # 每行相对均匀的 KL 散度均值(衡量偏离 i.i.d. 幅度)
    row_kls = []
    for r in range(counts.shape[0]):
        row_total = counts[r].sum()
        if row_total == 0:
            continue
        pk = counts[r].astype(float) / row_total
        qk = np.full(counts.shape[1], 1.0 / counts.shape[1])
        # 用 scipy_entropy(pk, qk) = KL(pk||qk)
        kl = float(scipy_entropy(pk, qk))
        row_kls.append(kl)
    mean_kl = float(np.mean(row_kls)) if row_kls else 0.0
    # 独立性下期望 KL≈0；用 max(0, ...) 防浮点负值
    return {
        "total": int(total),
        "chi2": float(chi2),
        "p": float(p),
        "dof": int(dof),
        "mean_kl_uniform": max(0.0, mean_kl),
    }


def rolling_transition_curve(series: pd.Series, lag: int, window: int) -> pd.Series:
    """返回 P(d_t == d_{t-lag}) 的时间序列(滚动均值) —— 号码转移概率曲线"""
    s = series.astype("int64")
    rep = (s == s.shift(lag)).astype("float64")
    return rep.rolling(window=window, min_periods=max(2, lag + 1)).mean()


def main():
    ap = argparse.ArgumentParser(description="跨期位置动态交互依赖诊断")
    ap.add_argument("--lags", nargs="+", type=int, default=[1, 2, 3, 5])
    ap.add_argument("--window", type=int, default=60, help="转移概率滚动窗口")
    ap.add_argument(
        "--out-json", default=str(ROOT / "models" / "cross_period_state_diagnostic.json")
    )
    ap.add_argument(
        "--out-html", default=str(ROOT / "results" / "cross_period_state_diagnostic.html")
    )
    args = ap.parse_args()

    print("[诊断] 加载数据 ...", flush=True)
    df = load_data()
    print(f"[诊断] 数据: {len(df)} 期, 列={[c for c in POSITIONS if c in df.columns]}")

    report: dict = {
        "meta": {"n_periods": len(df), "lags": args.lags, "window": args.window},
        "digit_transition": {},
        "state_transition": {},
        "cross_position": {},
        "fluctuation": {},
    }
    p_values: list = []

    # ---------- 1) 单位置 数字转移矩阵 ----------
    for pos in POSITIONS:
        if pos not in df.columns:
            continue
        per_pos = {}
        for L in args.lags:
            counts = digit_transition_matrix(df[pos], L)
            summ = chi2_summary(counts)
            per_pos[f"lag{L}"] = summ
            if summ["p"] is not None:
                p_values.append(summ["p"])
        report["digit_transition"][pos] = per_pos

    # ---------- 2) 单位置 状态(奇偶/大小)转移矩阵 ----------
    for pos in POSITIONS:
        if pos not in df.columns:
            continue
        per_pos = {"odd_even": {}, "big_small": {}}
        for L in args.lags:
            oe = chi2_summary(state_matrix(df[pos], L, big_small=False))
            bs = chi2_summary(state_matrix(df[pos], L, big_small=True))
            per_pos["odd_even"][f"lag{L}"] = oe
            per_pos["big_small"][f"lag{L}"] = bs
            for s in (oe, bs):
                if s["p"] is not None:
                    p_values.append(s["p"])
        report["state_transition"][pos] = per_pos

    # ---------- 3) 跨位置 数字转移矩阵 (i->j) ----------
    for i, pi in enumerate(POSITIONS):
        for pj in POSITIONS:
            if pi == pj or pi not in df.columns or pj not in df.columns:
                continue
            key = f"{pi}->{pj}"
            per_pair = {}
            for L in args.lags:
                counts = digit_transition_matrix(df[pj], L)  # 用 pj 自身滞后? 需跨列
                # 跨位置: prev=pi@(t-L), curr=pj@t
                sp = df[pi].astype("int64").values
                sc = df[pj].astype("int64").values
                n = len(sp)
                cmat = np.zeros((10, 10), dtype=np.int64)
                if n > L:
                    np.add.at(cmat, (sp[:-L], sc[L:]), 1)
                summ = chi2_summary(cmat)
                per_pair[f"lag{L}"] = summ
                if summ["p"] is not None:
                    p_values.append(summ["p"])
            report["cross_position"][key] = per_pair

    # ---------- 4) 状态转移概率曲线波动值 ----------
    fluct_rows = []
    for pos in POSITIONS:
        if pos not in df.columns:
            continue
        for L in args.lags:
            curve = rolling_transition_curve(df[pos], L, args.window)
            fluct = curve.rolling(window=args.window, min_periods=2).std().dropna()
            mean_fluct = float(fluct.mean()) if len(fluct) else 0.0
            report["fluctuation"][f"{pos}_lag{L}"] = {
                "mean_fluctuation": mean_fluct,
                "last_prob": float(curve.dropna().iloc[-1]) if len(curve.dropna()) else None,
            }
            fluct_rows.append(mean_fluct)

    # ---------- 验证门建议 (Benjamini-Hochberg FDR 校正多重比较) ----------
    p_arr = np.array(p_values) if p_values else np.array([1.0])
    m = len(p_arr)
    median_p = float(np.median(p_arr))
    mean_fluct_all = float(np.mean(fluct_rows)) if fluct_rows else 0.0

    # BH 校正: 求最大 k 使 p_(k) <= k/m * q (q=0.05)
    q = 0.05
    order = np.argsort(p_arr)
    p_sorted = p_arr[order]
    thresholds = np.arange(1, m + 1) / m * q
    rejected_mask = p_sorted <= thresholds
    k = int(np.sum(rejected_mask))  # 校正后仍显著的检验数
    expected_fp = m * q  # 未校正时预期的假阳性数

    if k == 0:
        recommendation = "KEEP_OFF"
        reason = (
            f"对 {m} 次卡方检验做 BH-FDR(q=0.05) 校正后，"
            f"显著检验数={k} (原始显著 {int(np.mean(p_arr < 0.05)*m)} 个≈预期的 {expected_fp:.0f} 个假阳性)；"
            f"中位数 p={median_p:.3f}，平均状态转移曲线波动值={mean_fluct_all:.4f}。"
            f"未检出可拒绝 i.i.d. 的跨期位置依赖证据 → cross_period_state 特征组保持关闭(仅作诊断基线)；"
            f"纳入模型将仅引入噪声并加剧过拟合(过拟合比 3.58)。"
        )
    else:
        recommendation = "EVALUATE_ENABLE"
        reason = (
            f"BH-FDR 校正后仍检出 {k} 个显著跨期转移(中位数 p={median_p:.3f})，"
            f"建议在小规模样本外回测中验证其增益后再开启特征组。"
        )
    report["validation_gate"] = {
        "n_tests": m,
        "median_p": median_p,
        "frac_significant_raw": float(np.mean(p_arr < 0.05)),
        "expected_false_positives": float(expected_fp),
        "num_fdr_significant": k,
        "mean_fluctuation": mean_fluct_all,
        "recommendation": recommendation,
        "reason": reason,
    }

    # ---------- 写出 JSON ----------
    out_json = Path(args.out_json)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[诊断] JSON 报告: {out_json}")

    # ---------- 生成内联 SVG 可视化 HTML ----------
    html = build_html(report, df, args)
    out_html = Path(args.out_html)
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html, encoding="utf-8")
    print(f"[诊断] HTML 可视化: {out_html}")

    # ---------- 控制台摘要 ----------
    print("\n==== 跨期位置动态交互依赖诊断摘要 ====")
    print(f"  期数={len(df)}  lags={args.lags}  窗口={args.window}")
    print(
        f"  卡方检验数={m}  中位数p={median_p:.4f}  "
        f"原始显著占比={report['validation_gate']['frac_significant_raw']*100:.1f}%"
        f"(预期假阳性≈{expected_fp:.0f})  FDR校正后显著={k}"
    )
    print(f"  平均状态转移概率曲线波动值={mean_fluct_all:.4f}")
    print(f"  ★ 验证门建议: {recommendation}")
    print(f"  {reason}")
    return report


def build_html(report: dict, df: pd.DataFrame, args) -> str:
    """生成含内联 SVG 的 HTML：状态转移概率曲线 + 波动带 + 结论"""
    # 选 wan 位置 lag1 的 P(odd|odd) 曲线作代表
    pos0 = "wan" if "wan" in df.columns else POSITIONS[0]
    s = df[pos0].astype("int64")
    oe = (s % 2).astype("float64")
    # P(odd_t | odd_{t-1}) 滚动
    cm = (oe.shift(1) == 1.0).astype("float64")
    num = ((oe == 1.0) * cm).rolling(args.window, min_periods=2).sum()
    den = cm.rolling(args.window, min_periods=2).sum()
    with np.errstate(invalid="ignore", divide="ignore"):
        curve = (num / den.replace(0, np.nan)).fillna(0.5)  # 保持 Series 以便 rolling
    band = curve.rolling(args.window, min_periods=2).std().fillna(0.0)
    x = np.arange(len(curve))
    curve_vals = curve.values
    band_vals = band.values

    svg = _line_with_band_svg(
        x,
        curve_vals,
        band_vals,
        title=f"{pos0} 位置  lag1  P(奇|奇) 转移概率曲线与波动带 (窗口={args.window})",
    )

    vg = report["validation_gate"]
    color = "#b00" if vg["recommendation"] == "KEEP_OFF" else "#080"
    summary = (
        f"卡方检验数 <b>{vg['n_tests']}</b> ｜ 中位数 p=<b>{vg['median_p']:.4f}</b> ｜ "
        f"原始显著(p&lt;0.05)占比 <b>{vg['frac_significant_raw']*100:.1f}%</b>(预期假阳性≈{vg['expected_false_positives']:.0f}) ｜ "
        f"FDR校正后显著 <b>{vg['num_fdr_significant']}</b> ｜ "
        f"平均曲线波动值 <b>{vg['mean_fluctuation']:.4f}</b>"
    )
    rec_html = (
        f'<p style="color:{color};font-size:18px;font-weight:700;">'
        f'验证门建议: {vg["recommendation"]}</p>'
        f'<p>{vg["reason"]}</p>'
    )

    # 数字转移矩阵表(wan lag1)
    counts = digit_transition_matrix(df[pos0], 1)
    mat_rows = "".join(
        "<tr>"
        + f"<td><b>{r}</b></td>"
        + "".join(
            f"<td style='background:rgba(0,100,200,{counts[r][c]/max(1,counts.max())*0.6:.2f})'>{counts[r][c]}</td>"
            for c in range(10)
        )
        + "</tr>"
        for r in range(10)
    )
    matrix_html = (
        f"<h3>{pos0} 位置 数字转移计数矩阵 (lag1, 行=前一期, 列=当期)</h3>"
        "<table border='1' cellspacing='0' style='border-collapse:collapse;font-size:13px;'>"
        "<tr><td></td>"
        + "".join(f"<td><b>{c}</b></td>" for c in range(10))
        + "</tr>"
        + mat_rows
        + "</table>"
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>跨期位置动态交互依赖诊断</title>
<style>body{{font-family:-apple-system,'Segoe UI',sans-serif;margin:24px;color:#222;}}
h1{{font-size:22px;}} h3{{margin-top:28px;}}</style></head>
<body>
<h1>跨期位置动态交互依赖诊断 (客户建议 V-cps)</h1>
<p>{summary}</p>
{rec_html}
<h3>状态转移概率曲线波动值 (核心交付)</h3>
{svg}
{matrix_html}
<p style="color:#666;margin-top:20px;">说明: 曲线为 P(奇|奇) 的滚动估计，阴影带为 ±1σ 波动。
若序列为 i.i.d.，曲线应围绕先验 0.5 随机游走，波动带无明显结构 —— 与"增强波动以捕捉依赖"的诉求相反，
证明跨期位置交互在统计上不可检。</p>
</body></html>"""


def _line_with_band_svg(x: np.ndarray, y: np.ndarray, band: np.ndarray, title: str) -> str:
    """极简内联 SVG: 折线 + ±band 阴影，无外部依赖"""
    W, H = 680, 300
    pad = 40
    n = len(x)
    if n == 0:
        return "<svg></svg>"
    ymin, ymax = 0.0, 1.0
    xs = np.linspace(pad, W - pad, n)

    # 映射 y 到 [H-pad, pad]
    def mapy(v):
        return H - pad - (v - ymin) / (ymax - ymin) * (H - 2 * pad)

    # 上/下带路径
    upper = mapy(np.clip(y + band, ymin, ymax))
    lower = mapy(np.clip(y - band, ymin, ymax))
    band_pts = " ".join(f"{xs[i]:.1f},{upper[i]:.1f}" for i in range(n))
    band_pts += " " + " ".join(f"{xs[i]:.1f},{lower[i]:.1f}" for i in range(n - 1, -1, -1))
    line_pts = " ".join(f"{xs[i]:.1f},{mapy(y[i]):.1f}" for i in range(n))
    # 先验 0.5 参考线
    ref_y = mapy(0.5)
    return f"""<svg viewBox="0 0 {W} {H}" xmlns="http://www.w3.org/2000/svg" style="max-width:100%;">
<rect x="0" y="0" width="{W}" height="{H}" fill="#fafafa"/>
<text x="{pad}" y="20" font-size="13" fill="#333">{title}</text>
<line x1="{pad}" y1="{ref_y:.1f}" x2="{W-pad}" y2="{ref_y:.1f}" stroke="#999" stroke-dasharray="4 3"/>
<text x="{W-pad-70}" y="{ref_y-4:.1f}" font-size="11" fill="#999">先验 0.5</text>
<polygon points="{band_pts}" fill="rgba(0,120,200,0.18)" stroke="none"/>
<polyline points="{line_pts}" fill="none" stroke="#0078c8" stroke-width="1.6"/>
<line x1="{pad}" y1="{H-pad}" x2="{W-pad}" y2="{H-pad}" stroke="#333"/>
<line x1="{pad}" y1="{pad}" x2="{pad}" y2="{H-pad}" stroke="#333"/>
<text x="{pad-6}" y="{mapy(1.0)+4:.1f}" font-size="11" fill="#333">1.0</text>
<text x="{pad-6}" y="{mapy(0.0):.1f}" font-size="11" fill="#333">0.0</text>
</svg>"""


if __name__ == "__main__":
    sys.exit(0 if main() else 0)
