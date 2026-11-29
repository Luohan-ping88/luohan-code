# -*- coding: utf-8 -*-
"""给 output.xlsx 的公式单元格回填缓存值（<v>），使不支持重算的预览器也能显示数字。

本机既无 LibreOffice 也无 formulas 引擎，Excel COM 在无桌面会话下不可用，
因此用 Python 复算全部公式并直接写入 OOXML 缓存值；公式本身完整保留，
Excel / WPS 打开后会照常重算。
"""
from __future__ import annotations

import math
import re
import shutil
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

XLSX = Path(r"F:\PL5\deliverables\toolkit-2026-10-25\output.xlsx")

# ------------------------------------------------------------------ 基础数据
NV = [1660, 1642, 1655, 1638, 1671, 1649, 1708, 1663, 1652, 1640, 1658, 1667, 1631, 1646]
NC = [52, 49, 53, 48, 55, 50, 58, 52, 51, 47, 53, 54, 48, 58]
TV = [1642, 1628, 1639, 1625, 1655, 1631, 1692, 1648, 1638, 1626, 1644, 1652, 1618, 1622]
TC = [59, 57, 60, 56, 62, 58, 56, 59, 58, 56, 60, 61, 55, 55]

S2_DETAIL_START, S2_DETAIL_END = 12, 39
S2_TOTAL = 40
S2_CHART_HEAD, S2_CHART_START = 43, 44

nA, xA = sum(NV), sum(NC)
nB, xB = sum(TV), sum(TC)
pA, pB = xA / nA, xB / nB
diff = pB - pA
pooled = (xA + xB) / (nA + nB)
se = math.sqrt(pooled * (1 - pooled) * (1 / nA + 1 / nB))
z = diff / se


def norm_sf(x: float) -> float:
    """标准正态上尾概率 1-Φ(x)。"""
    return 0.5 * math.erfc(x / math.sqrt(2))


def norm_ppf(p: float) -> float:
    """标准正态分位数（Acklam 近似，精度 ~1e-9）。"""
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00]
    plow, phigh = 0.02425, 1 - 0.02425
    if p < plow:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
               ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    if p > phigh:
        q = math.sqrt(-2 * math.log(1 - p))
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
               ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / \
           (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)


pval = 2 * (1 - (1 - norm_sf(abs(z))))
ci_lo = (diff - norm_ppf(0.975) * se) * 100
ci_hi = (diff + norm_ppf(0.975) * se) * 100
mde_in = 0.10
mde80 = (norm_ppf(0.975) + norm_ppf(0.8)) * se / pA
power = 1 - (1 - norm_sf(norm_ppf(0.975) - abs(diff) / se))
n_req = 2 * (norm_ppf(0.975) + norm_ppf(0.8)) ** 2 * pooled * (1 - pooled) / ((mde_in * pA) ** 2)

sd_a, mean_a, n2a = 62.3, 129.1, 23180
sd_b, mean_b, n2b = 63.1, 130.6, 22960
diff2 = mean_b - mean_a
se2 = math.sqrt(sd_b ** 2 / n2b + sd_a ** 2 / n2a)
z2 = diff2 / se2
p2 = 2 * (1 - (1 - norm_sf(abs(z2))))

sig = "显著" if pval < 0.05 else "不显著"
concl = "实验组显著优于对照组" if (pval < 0.05 and ci_lo > 0) else "未达显著或方向不一致"
n_ok = "充足" if nA >= n_req else "不足"
verdict2 = "显著" if p2 < 0.05 else "不显著"

# 决策建议
m0 = 100000
m1 = m0 / 2
m2 = diff
m3 = m1 * m2
m4 = 86
m5 = m3 * m4
m6 = m5 * 12
m7 = m1 * (ci_lo / 100) * m4
m8 = m1 * (ci_hi / 100) * m4
advice = ("建议上线：先灰度 20% 流量观察 7 天，无异常后全量"
          if (pval < 0.05 and ci_lo > 0) else
          ("方向显著但区间不稳：建议延长实验 7 天再定" if pval < 0.05 else
           "暂不上线：效应未达显著，先把样本量补足"))
basis = (f"p 值 {pval:.4f}（α=0.05）；95% CI 下限 {ci_lo:.3f} pp；相对提升 {diff / pA:.1%}；"
         f"当前样本量可稳定检出的最小效应 {mde80:.1%}")
headline = (f"结论：{sig}｜实验组转化率 {pB:.2%}（对照组 {pA:.2%}），相对提升 {diff / pA:.1%}，"
            f"95% CI [{ci_lo:.3f}, {ci_hi:.3f}] pp，p={pval:.4f}")

# ------------------------------------------------------------------ 缓存值表
CACHE: dict[str, dict[str, object]] = {"数据汇总": {}, "统计分析": {}, "决策建议": {}, "实验概览": {}}

d2 = CACHE["数据汇总"]
d2.update({"B5": nA, "C5": nB, "D5": nB - nA, "B6": xA, "C6": xB, "D6": xB - xA,
           "B7": pA, "C7": pB, "D7": diff, "D8": diff * 100,
           "D40": nA + nB, "E40": xA + xB, "F40": (xA + xB) / (nA + nB)})
row = S2_DETAIL_START
for i in range(len(NV)):
    d2[f"F{row}"] = NC[i] / NV[i]
    d2[f"F{row + 1}"] = TC[i] / TV[i]
    d2[f"B{S2_CHART_START + i}"] = NC[i] / NV[i]
    d2[f"C{S2_CHART_START + i}"] = TC[i] / TV[i]
    row += 2

CACHE["统计分析"].update({
    "B5": pA, "B6": pB, "B7": diff * 100, "B8": diff / pA, "B9": pooled, "B10": se,
    "B11": z, "B12": pval, "B13": sig, "B14": ci_lo, "B15": ci_hi, "B16": concl,
    "B21": mde80, "B22": power, "B23": n_req, "B24": nA, "B25": n_ok,
    "B32": diff2, "B33": se2, "B34": z2, "B35": p2, "B36": verdict2,
})

CACHE["决策建议"].update({
    "B4": advice, "B5": basis, "B10": m1, "B11": m2, "B12": m3,
    "B14": m5, "B15": m6, "B16": m7, "B17": m8,
})

CACHE["实验概览"].update({
    "A17": nA + nB, "B17": xA + xB, "C17": pA, "D17": pB, "E17": diff / pA, "F17": pval,
    "A18": headline,
})

# ------------------------------------------------------------------ 写入 <v>
SHEET_ORDER = ["实验概览", "数据汇总", "统计分析", "决策建议"]
CELL_RE = re.compile(
    r'<c r="(?P<ref>[A-Z]+\d+)"(?P<attrs>[^>]*)>(?P<inner><f[^>]*>.*?</f>)(?:<v>.*?</v>)?</c>', re.S)


def patch_sheet(xml: str, values: dict[str, object], sheet: str) -> tuple[str, int]:
    """把缓存值写进公式单元格，返回 (新 XML, 打点数量)。"""
    count = 0

    def repl(m: re.Match) -> str:
        nonlocal count
        ref, attrs, inner = m.group("ref"), m.group("attrs"), m.group("inner")
        if ref not in values:
            return m.group(0)
        value = values[ref]
        attrs = re.sub(r'\st="[^"]*"', "", attrs)
        if isinstance(value, str):
            count += 1
            return f'<c r="{ref}"{attrs} t="str">{inner}<v>{escape(value)}</v></c>'
        count += 1
        return f'<c r="{ref}"{attrs}>{inner}<v>{value!r}</v></c>'

    return CELL_RE.sub(repl, xml), count


def main() -> None:
    tmp = XLSX.with_suffix(".tmp.xlsx")
    total = 0
    with zipfile.ZipFile(XLSX) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            m = re.match(r"xl/worksheets/sheet(\d+)\.xml$", item.filename)
            if m:
                idx = int(m.group(1)) - 1
                sheet = SHEET_ORDER[idx]
                xml, n = patch_sheet(data.decode("utf-8"), CACHE[sheet], sheet)
                total += n
                data = xml.encode("utf-8")
            zout.writestr(item, data)
    shutil.move(str(tmp), str(XLSX))
    print(f"patched cells: {total}")
    print(f"p={pval:.4f} z={z:.3f} lift={diff / pA:.2%} CI=[{ci_lo:.3f},{ci_hi:.3f}]pp "
          f"power={power:.1%} mde80={mde80:.1%} n_req={n_req:,.0f}")


if __name__ == "__main__":
    main()
