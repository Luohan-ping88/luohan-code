# -*- coding: utf-8 -*-
"""生成 A/B 测试分析报告 output.xlsx（openpyxl 直写，含 Excel 公式与条件格式）。

设计要点
--------
1. 全部统计量用 Excel 公式计算（比例 Z 检验、正态近似置信区间、功效与样本量），
   改“数据汇总”里的明细即自动联动；
2. 行号全部由常量锚点推导，跨表引用统一走锚点常量，避免坐标漂移；
3. 显著性 / 涨跌 / 状态用条件格式着色（绿=好，红=差，黄=待定）；
4. 交付前由 verify.py 逐条核对“公式引用的单元格标签”是否与预期一致。
"""

from __future__ import annotations

from datetime import date, timedelta

import openpyxl  # noqa: F401  （依赖检查）
from openpyxl import Workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

OUT = r"F:\PL5\deliverables\toolkit-2026-10-25\output.xlsx"


def xl_color(css_hex: str) -> str:
    """CSS #RRGGBB → openpyxl ARGB。"""
    value = css_hex.removeprefix("#").upper()
    if len(value) != 6:
        raise ValueError(f"Expected #RRGGBB, got: {css_hex}")
    return "FF" + value


XL_PRIMARY = xl_color("#2F5597")
XL_HEADER = xl_color("#4472C4")
XL_LIGHT = xl_color("#D9E2F3")
XL_CALC = xl_color("#F5F7FA")
XL_BORDER = xl_color("#BFBFBF")
XL_WHITE = xl_color("#FFFFFF")
XL_GOOD_BG = xl_color("#C6EFCE")
XL_GOOD_FG = xl_color("#006100")
XL_BAD_BG = xl_color("#FFC7CE")
XL_BAD_FG = xl_color("#9C0006")
XL_WARN_BG = xl_color("#FFEB9C")
XL_WARN_FG = xl_color("#9C6500")

THIN = Side(style="thin", color=XL_BORDER)
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

FONT_TITLE = Font(name="微软雅黑", size=15, bold=True, color=XL_WHITE)
FONT_SECTION = Font(name="微软雅黑", size=11, bold=True, color=XL_PRIMARY)
FONT_HEAD = Font(name="微软雅黑", size=10, bold=True, color=XL_WHITE)
FONT_BODY = Font(name="微软雅黑", size=10, color="FF1F2933")
FONT_BOLD = Font(name="微软雅黑", size=10, bold=True, color="FF1F2933")
FONT_NOTE = Font(name="微软雅黑", size=9, color="FF6B7785")

FILL_TITLE = PatternFill("solid", fgColor=XL_PRIMARY)
FILL_HEAD = PatternFill("solid", fgColor=XL_HEADER)
FILL_LIGHT = PatternFill("solid", fgColor=XL_LIGHT)
FILL_CALC = PatternFill("solid", fgColor=XL_CALC)
FILL_GOOD = PatternFill("solid", fgColor=XL_GOOD_BG)
FILL_BAD = PatternFill("solid", fgColor=XL_BAD_BG)
FILL_WARN = PatternFill("solid", fgColor=XL_WARN_BG)

FMT_INT = "#,##0"
FMT_RATE = "0.00%"
FMT_PP = "0.000"
FMT_P = "0.0000"
FMT_MONEY = '"¥"#,##0'
FMT_PLAIN = "0.00"

# ---------------------------------------------------------------- 实验数据
CONTROL_VISITORS = [1660, 1642, 1655, 1638, 1671, 1649, 1708, 1663, 1652, 1640, 1658, 1667, 1631, 1646]
CONTROL_CONV = [52, 49, 53, 48, 55, 50, 58, 52, 51, 47, 53, 54, 48, 58]
TREAT_VISITORS = [1642, 1628, 1639, 1625, 1655, 1631, 1692, 1648, 1638, 1626, 1644, 1652, 1618, 1622]
TREAT_CONV = [59, 57, 60, 56, 62, 58, 56, 59, 58, 56, 60, 61, 55, 55]
START_DATE = date(2026, 9, 20)
WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

assert (sum(CONTROL_VISITORS), sum(CONTROL_CONV)) == (23180, 728)
assert (sum(TREAT_VISITORS), sum(TREAT_CONV)) == (22960, 812)

DAYS = len(CONTROL_VISITORS)

# ---------------------------------------------------------------- 锚点常量
S2_HEAD = 4
S2_VISIT = 5
S2_CONV = 6
S2_RATE = 7
S2_RATE_PP = 8
S2_DETAIL_HEAD = 11
S2_DETAIL_START = 12
S2_DETAIL_END = S2_DETAIL_START + DAYS * 2 - 1
S2_TOTAL = S2_DETAIL_END + 1
S2_CHART_SEC = S2_TOTAL + 2
S2_CHART_HEAD = S2_CHART_SEC + 1
S2_CHART_START = S2_CHART_HEAD + 1

S3_HEAD = 4
S3_RATE_A = 5
S3_RATE_B = 6
S3_LIFT_PP = 7
S3_LIFT_REL = 8
S3_POOLED = 9
S3_SE = 10
S3_Z = 11
S3_P = 12
S3_SIG = 13
S3_CI_LO = 14
S3_CI_HI = 15
S3_CONCL = 16
S3_POWER_HEAD = 19
S3_MDE_IN = 20
S3_MDE80 = 21
S3_POWER = 22
S3_N_REQ = 23
S3_N_CUR = 24
S3_N_OK = 25
S3_SEC2_SEC = 28
S3_SEC2_HEAD = 29
S3_SEC2_A = 30
S3_SEC2_B = 31
S3_SEC2_DIFF = 32
S3_SEC2_SE = 33
S3_SEC2_Z = 34
S3_SEC2_P = 35
S3_SEC2_VERDICT = 36

S4_ADVICE = 4
S4_BASIS = 5
S4_MONEY_HEAD = 8
S4_M0 = 9
S4_M1 = 10
S4_M2 = 11
S4_M3 = 12
S4_M4 = 13
S4_M5 = 14
S4_M6 = 15
S4_M7 = 16
S4_M8 = 17
S4_PLAN_SEC = 19
S4_PLAN_HEAD = 20


def style_header(ws, row: int, first_col: int, last_col: int) -> None:
    """给表头行套用统一样式。"""
    for col in range(first_col, last_col + 1):
        cell = ws.cell(row=row, column=col)
        cell.font = FONT_HEAD
        cell.fill = FILL_HEAD
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = BOX


def add_title(ws, text: str, span: int, row: int = 1) -> None:
    """写标题行并合并居中。"""
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=span)
    cell = ws.cell(row=row, column=1, value=text)
    cell.font = FONT_TITLE
    cell.fill = FILL_TITLE
    cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[row].height = 30


def add_section(ws, text: str, row: int, span: int = 4) -> None:
    """写小节标题（浅色底）。"""
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=span)
    cell = ws.cell(row=row, column=1, value=text)
    cell.font = FONT_SECTION
    cell.fill = FILL_LIGHT
    cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[row].height = 22


wb = Workbook()

# ============================================================================
# Sheet 1：实验概览
# ============================================================================
ws1 = wb.active
ws1.title = "实验概览"
ws1.sheet_properties.tabColor = XL_PRIMARY
add_title(ws1, "A/B 实验分析报告 · 订阅页 CTA 文案改版", 6)
ws1.merge_cells("A2:F2")
ws1["A2"] = "口径：双样本比例 Z 检验（双尾），α=0.05；统计量全部由 Excel 公式计算，改数据即联动。"
ws1["A2"].font = FONT_NOTE

add_section(ws1, "一、实验基本信息", 4, 6)
info = [
    ("实验名称", "订阅页 CTA 文案改版（“立即开通” → “免费试用 7 天”）"),
    ("实验假设", "把“立即开通”改为“免费试用 7 天”，降低决策成本，提升试用转化率"),
    ("主指标", "试用转化率 = 试用开通数 / 访客数"),
    ("次要指标", "人均访问时长（秒）；7 日内留存率"),
    ("实验时长", "2026-09-20 ~ 2026-10-03（14 个自然日）"),
    ("流量分配", "50% / 50%（A 组旧文案，B 组新文案）"),
    ("最小可检测效应", "相对提升 10%（α=0.05、power=80% 下的设计值）"),
    ("检验方法", "双样本比例 Z 检验（双尾，正态近似）"),
    ("数据来源", "埋点明细（示例数据，用于口径演示；换真实数据只需替换“数据汇总”明细）"),
]
row = 5
for label, value in info:
    c1 = ws1.cell(row=row, column=1, value=label)
    c1.font = FONT_BOLD
    c1.fill = FILL_LIGHT
    c1.border = BOX
    c1.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws1.merge_cells(start_row=row, start_column=2, end_row=row, end_column=6)
    cell = ws1.cell(row=row, column=2, value=value)
    cell.font = FONT_BODY
    cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True, indent=1)
    for c in range(2, 7):
        ws1.cell(row=row, column=c).border = BOX
    ws1.row_dimensions[row].height = 30 if len(value) > 28 else 22
    row += 1

add_section(ws1, "二、核心指标看板（公式引用“数据汇总 / 统计分析”）", 15, 6)
kpis = [
    ("总访客数", f"='数据汇总'!B{S2_VISIT}+'数据汇总'!C{S2_VISIT}", FMT_INT),
    ("总转化数", f"='数据汇总'!B{S2_CONV}+'数据汇总'!C{S2_CONV}", FMT_INT),
    ("对照组转化率", f"='数据汇总'!B{S2_RATE}", FMT_RATE),
    ("实验组转化率", f"='数据汇总'!C{S2_RATE}", FMT_RATE),
    ("相对提升", f"=统计分析!B{S3_LIFT_REL}", FMT_RATE),
    ("p 值（双尾）", f"=统计分析!B{S3_P}", FMT_P),
]
for i, (label, formula, fmt) in enumerate(kpis, start=1):
    head = ws1.cell(row=16, column=i, value=label)
    head.font = FONT_HEAD
    head.fill = FILL_HEAD
    head.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    head.border = BOX
    val = ws1.cell(row=17, column=i, value=formula)
    val.font = Font(name="微软雅黑", size=14, bold=True, color=XL_PRIMARY)
    val.fill = FILL_CALC
    val.alignment = Alignment(horizontal="center", vertical="center")
    val.number_format = fmt
    val.border = BOX
ws1.row_dimensions[16].height = 24

ws1.merge_cells("A18:F18")
concl = ws1["A18"]
concl.value = (
    f'="结论："&统计分析!B{S3_SIG}&"｜实验组转化率 "&TEXT(\'数据汇总\'!C{S2_RATE},"0.00%")'
    f'&"（对照组 "&TEXT(\'数据汇总\'!B{S2_RATE},"0.00%")&"），相对提升 "&TEXT(统计分析!B{S3_LIFT_REL},"0.0%")'
    f'&"，95% CI ["&TEXT(统计分析!B{S3_CI_LO},"0.000")&", "&TEXT(统计分析!B{S3_CI_HI},"0.000")&"] pp'
    f'&"，p="&TEXT(统计分析!B{S3_P},"0.0000")'
)
concl.font = FONT_BOLD
concl.fill = FILL_LIGHT
concl.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True, indent=1)
concl.border = BOX
ws1.row_dimensions[18].height = 34

ws1.merge_cells("A20:F20")
ws1["A20"] = ("阅读路径：本页结论与看板 → “数据汇总”核对两组口径与每日波动 → "
              "“统计分析”看检验细节与功效 → “决策建议”落地动作。")
ws1["A20"].font = FONT_NOTE
ws1["A20"].alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

for c, w in zip("ABCDEF", [16, 22, 18, 18, 18, 18]):
    ws1.column_dimensions[c].width = w

# ============================================================================
# Sheet 2：数据汇总
# ============================================================================
ws2 = wb.create_sheet("数据汇总")
ws2.sheet_properties.tabColor = xl_color("#70AD47")
add_title(ws2, "数据汇总 · 两组核心指标与每日明细", 6)

add_section(ws2, "一、分组对比（公式从下方明细 SUMIFS 汇总）", 3, 4)
for c, name in zip(range(1, 5), ["指标", "对照组（A）", "实验组（B）", "差异（B−A）"]):
    ws2.cell(row=S2_HEAD, column=c, value=name)
style_header(ws2, S2_HEAD, 1, 4)

CRIT = f"$C${S2_DETAIL_START}:$C${S2_DETAIL_END}"
VIS = f"$D${S2_DETAIL_START}:$D${S2_DETAIL_END}"
CNV = f"$E${S2_DETAIL_START}:$E${S2_DETAIL_END}"

ws2.cell(row=S2_VISIT, column=1, value="访客数").font = FONT_BOLD
ws2.cell(row=S2_VISIT, column=2, value=f'=SUMIFS({VIS},{CRIT},"对照组")')
ws2.cell(row=S2_VISIT, column=3, value=f'=SUMIFS({VIS},{CRIT},"实验组")')
ws2.cell(row=S2_VISIT, column=4, value=f"=C{S2_VISIT}-B{S2_VISIT}")

ws2.cell(row=S2_CONV, column=1, value="转化数").font = FONT_BOLD
ws2.cell(row=S2_CONV, column=2, value=f'=SUMIFS({CNV},{CRIT},"对照组")')
ws2.cell(row=S2_CONV, column=3, value=f'=SUMIFS({CNV},{CRIT},"实验组")')
ws2.cell(row=S2_CONV, column=4, value=f"=C{S2_CONV}-B{S2_CONV}")

for r, fmt in ((S2_VISIT, FMT_INT), (S2_CONV, FMT_INT)):
    for c in range(1, 5):
        cell = ws2.cell(row=r, column=c)
        cell.border = BOX
        cell.font = FONT_BODY if c > 1 else FONT_BOLD
        cell.alignment = Alignment(horizontal="left" if c == 1 else "right", vertical="center")
        if c > 1:
            cell.number_format = fmt

ws2.cell(row=S2_RATE, column=1, value="转化率").font = FONT_BOLD
ws2.cell(row=S2_RATE, column=2, value=f'=IF(OR(B{S2_VISIT}="",B{S2_VISIT}=0),"",B{S2_CONV}/B{S2_VISIT})')
ws2.cell(row=S2_RATE, column=3, value=f'=IF(OR(C{S2_VISIT}="",C{S2_VISIT}=0),"",C{S2_CONV}/C{S2_VISIT})')
ws2.cell(row=S2_RATE, column=4, value=f'=IF(OR(B{S2_RATE}="",C{S2_RATE}=""),"",C{S2_RATE}-B{S2_RATE})')
for c in range(1, 5):
    cell = ws2.cell(row=S2_RATE, column=c)
    cell.border = BOX
    cell.font = FONT_BOLD
    cell.fill = FILL_LIGHT
    cell.alignment = Alignment(horizontal="left" if c == 1 else "right", vertical="center")
    if c > 1:
        cell.number_format = FMT_RATE

ws2.cell(row=S2_RATE_PP, column=1, value="转化率差异（百分点）").font = FONT_BOLD
ws2.cell(row=S2_RATE_PP, column=2, value="—")
ws2.cell(row=S2_RATE_PP, column=3, value="—")
ws2.cell(row=S2_RATE_PP, column=4, value=f'=IF(D{S2_RATE}="","",D{S2_RATE}*100)')
for c in range(1, 5):
    cell = ws2.cell(row=S2_RATE_PP, column=c)
    cell.border = BOX
    cell.font = FONT_BOLD
    cell.alignment = Alignment(horizontal="left" if c == 1 else "right", vertical="center")
ws2.cell(row=S2_RATE_PP, column=4).number_format = FMT_PP

add_section(ws2, "二、每日明细（原始输入区：改这里，上面与其它 sheet 全部联动）", 10, 6)
for c, name in zip(range(1, 7), ["日期", "星期", "组别", "访客数", "转化数", "转化率"]):
    ws2.cell(row=S2_DETAIL_HEAD, column=c, value=name)
style_header(ws2, S2_DETAIL_HEAD, 1, 6)

row = S2_DETAIL_START
for i in range(DAYS):
    day = START_DATE + timedelta(days=i)
    for group, visitors, conv in (
        ("对照组", CONTROL_VISITORS[i], CONTROL_CONV[i]),
        ("实验组", TREAT_VISITORS[i], TREAT_CONV[i]),
    ):
        ws2.cell(row=row, column=1, value=day).number_format = "yyyy-mm-dd"
        ws2.cell(row=row, column=2, value=WEEKDAYS[day.weekday()])
        ws2.cell(row=row, column=3, value=group)
        ws2.cell(row=row, column=4, value=visitors).number_format = FMT_INT
        ws2.cell(row=row, column=5, value=conv).number_format = FMT_INT
        ws2.cell(row=row, column=6, value=f'=IF(OR(D{row}="",D{row}=0),"",E{row}/D{row})')
        ws2.cell(row=row, column=6).number_format = FMT_RATE
        for c in range(1, 7):
            cell = ws2.cell(row=row, column=c)
            cell.border = BOX
            cell.font = FONT_BODY
            cell.alignment = Alignment(
                horizontal="center" if c in (1, 2, 3) else "right", vertical="center")
        row += 1

ws2.cell(row=S2_TOTAL, column=1, value="合计")
ws2.merge_cells(start_row=S2_TOTAL, start_column=1, end_row=S2_TOTAL, end_column=3)
ws2.cell(row=S2_TOTAL, column=4, value=f"=SUM(D{S2_DETAIL_START}:D{S2_DETAIL_END})").number_format = FMT_INT
ws2.cell(row=S2_TOTAL, column=5, value=f"=SUM(E{S2_DETAIL_START}:E{S2_DETAIL_END})").number_format = FMT_INT
ws2.cell(row=S2_TOTAL, column=6,
         value=f'=IF(OR(D{S2_TOTAL}="",D{S2_TOTAL}=0),"",E{S2_TOTAL}/D{S2_TOTAL})').number_format = FMT_RATE
for c in range(1, 7):
    cell = ws2.cell(row=S2_TOTAL, column=c)
    cell.border = BOX
    cell.font = FONT_BOLD
    cell.fill = FILL_LIGHT
    cell.alignment = Alignment(horizontal="center" if c == 1 else "right", vertical="center")

add_section(ws2, "三、日转化率趋势（作图数据，按日期+组别聚合）", S2_CHART_SEC, 6)
for c, name in zip(range(1, 4), ["日期", "对照组转化率", "实验组转化率"]):
    ws2.cell(row=S2_CHART_HEAD, column=c, value=name)
style_header(ws2, S2_CHART_HEAD, 1, 3)

DAT = f"$A${S2_DETAIL_START}:$A${S2_DETAIL_END}"
for i in range(DAYS):
    r = S2_CHART_START + i
    ws2.cell(row=r, column=1, value=START_DATE + timedelta(days=i)).number_format = "mm-dd"
    for col, group in ((2, "对照组"), (3, "实验组")):
        ws2.cell(row=r, column=col, value=(
            f'=IFERROR(SUMIFS({CNV},{DAT},$A{r},{CRIT},"{group}")'
            f'/SUMIFS({VIS},{DAT},$A{r},{CRIT},"{group}"),"")'
        )).number_format = FMT_RATE
    for c in range(1, 4):
        cell = ws2.cell(row=r, column=c)
        cell.border = BOX
        cell.font = FONT_BODY
        cell.alignment = Alignment(horizontal="center" if c == 1 else "right", vertical="center")

chart = LineChart()
chart.title = "日转化率趋势（两组对比）"
chart.style = 2
chart.y_axis.title = "转化率"
chart.x_axis.title = "日期"
chart.height = 8.5
chart.width = 17
data = Reference(ws2, min_col=2, max_col=3, min_row=S2_CHART_HEAD, max_row=S2_CHART_HEAD + DAYS)
cats = Reference(ws2, min_col=1, min_row=S2_CHART_START, max_row=S2_CHART_HEAD + DAYS)
chart.add_data(data, titles_from_data=True)
chart.set_categories(cats)
ws2.add_chart(chart, f"E{S2_CHART_SEC + 1}")

ws2.freeze_panes = f"A{S2_DETAIL_START}"
ws2.auto_filter.ref = f"A{S2_DETAIL_HEAD}:F{S2_DETAIL_END}"
for c, w in zip("ABCDEF", [12, 8, 10, 12, 12, 12]):
    ws2.column_dimensions[c].width = w

# ============================================================================
# Sheet 3：统计分析
# ============================================================================
ws3 = wb.create_sheet("统计分析")
ws3.sheet_properties.tabColor = xl_color("#ED7D31")
add_title(ws3, "统计分析 · 提升幅度、置信区间与显著性", 4)

add_section(ws3, "一、主指标：试用转化率（双样本比例 Z 检验）", 3, 4)
for c, name in zip(range(1, 5), ["统计量", "取值", "计算口径", "说明"]):
    ws3.cell(row=S3_HEAD, column=c, value=name)
style_header(ws3, S3_HEAD, 1, 4)

W = "'数据汇总'!"
stat_rows = [
    (S3_RATE_A, "对照组转化率", f"={W}B{S2_RATE}", "转化数 / 访客数", FMT_RATE, "来自数据汇总"),
    (S3_RATE_B, "实验组转化率", f"={W}C{S2_RATE}", "转化数 / 访客数", FMT_RATE, "来自数据汇总"),
    (S3_LIFT_PP, "绝对提升（pp）", f"=(B{S3_RATE_B}-B{S3_RATE_A})*100", "(p_B − p_A) × 100", FMT_PP, "百分点差"),
    (S3_LIFT_REL, "相对提升",
     f'=IF(OR(B{S3_RATE_A}="",B{S3_RATE_A}=0),"",(B{S3_RATE_B}-B{S3_RATE_A})/B{S3_RATE_A})',
     "(p_B − p_A) / p_A", FMT_RATE, "业务口径的提升幅度"),
    (S3_POOLED, "合并转化率",
     f"=({W}B{S2_CONV}+{W}C{S2_CONV})/({W}B{S2_VISIT}+{W}C{S2_VISIT})",
     "(x_A+x_B)/(n_A+n_B)", FMT_RATE, "Z 检验的合并比例"),
    (S3_SE, "标准误",
     f"=SQRT(B{S3_POOLED}*(1-B{S3_POOLED})*(1/{W}B{S2_VISIT}+1/{W}C{S2_VISIT}))",
     "√[p̄(1−p̄)(1/n_A+1/n_B)]", "0.000000", "比例差的标准误"),
    (S3_Z, "Z 值",
     f'=IF(OR(B{S3_SE}="",B{S3_SE}=0),"",(B{S3_RATE_B}-B{S3_RATE_A})/B{S3_SE})',
     "(p_B − p_A) / SE", "0.000", "越大越显著"),
    (S3_P, "p 值（双尾）", f'=IF(B{S3_Z}="","",2*(1-NORMSDIST(ABS(B{S3_Z}))))',
     "2×(1−Φ(|Z|))", FMT_P, "<0.05 判显著"),
    (S3_SIG, "显著性判定", f'=IF(B{S3_P}="","",IF(B{S3_P}<0.05,"显著","不显著"))',
     "p < α (0.05)", None, "条件格式着色"),
    (S3_CI_LO, "95% CI 下限（pp）",
     f'=IF(B{S3_SE}="","",((B{S3_RATE_B}-B{S3_RATE_A})-NORMSINV(0.975)*B{S3_SE})*100)',
     "Δ − 1.96×SE", FMT_PP, "下限 >0 则方向为正"),
    (S3_CI_HI, "95% CI 上限（pp）",
     f'=IF(B{S3_SE}="","",((B{S3_RATE_B}-B{S3_RATE_A})+NORMSINV(0.975)*B{S3_SE})*100)',
     "Δ + 1.96×SE", FMT_PP, ""),
    (S3_CONCL, "结论",
     f'=IF(AND(B{S3_P}<0.05,B{S3_CI_LO}>0),"实验组显著优于对照组","未达显著或方向不一致")',
     "显著性 + CI 下限", None, "供决策页引用"),
]
for r, label, formula, how, fmt, note in stat_rows:
    ws3.cell(row=r, column=1, value=label).font = FONT_BOLD
    cell = ws3.cell(row=r, column=2, value=formula)
    cell.font = FONT_BOLD
    cell.fill = FILL_CALC
    if fmt:
        cell.number_format = fmt
    ws3.cell(row=r, column=3, value=how).font = FONT_NOTE
    ws3.cell(row=r, column=4, value=note).font = FONT_NOTE
    for c in range(1, 5):
        cc = ws3.cell(row=r, column=c)
        cc.border = BOX
        cc.alignment = Alignment(horizontal="center" if c == 2 else "left",
                                 vertical="center", wrap_text=True)

add_section(ws3, "二、效应量与检验功效（判断本次实验是否「测得准」）", 18, 4)
for c, name in zip(range(1, 5), ["指标", "取值", "计算口径", "说明"]):
    ws3.cell(row=S3_POWER_HEAD, column=c, value=name)
style_header(ws3, S3_POWER_HEAD, 1, 4)

power_rows = [
    (S3_MDE_IN, "预定 MDE（相对）", 0.10, FMT_RATE, "立项输入", "设计时的最小可检测效应", False),
    (S3_MDE80, "实测 MDE80（相对）",
     f'=IF(OR(B{S3_SE}="",B{S3_SE}=0,B{S3_RATE_A}="",B{S3_RATE_A}=0),"",'
     f'(NORMSINV(0.975)+NORMSINV(0.8))*B{S3_SE}/B{S3_RATE_A})', FMT_RATE,
     "(z_α/2+z_β)×SE/p_A", "当前样本量能稳定检出的最小效应", True),
    (S3_POWER, "事后检验功效（仅诊断）",
     f'=IF(OR(B{S3_SE}="",B{S3_SE}=0),"",'
     f'1-NORMSDIST(NORMSINV(0.975)-ABS(B{S3_RATE_B}-B{S3_RATE_A})/B{S3_SE}))', FMT_RATE,
     "1−Φ(z_α/2−|Δ|/SE)", "与 p 值强相关，不作决策闸门", True),
    (S3_N_REQ, "达到 80% 功效所需每组样本",
     f'=IF(OR(B{S3_POOLED}="",B{S3_MDE_IN}="",B{S3_MDE_IN}=0,'
     f'B{S3_RATE_A}="",B{S3_RATE_A}=0),"",'
     f'2*(NORMSINV(0.975)+NORMSINV(0.8))^2*B{S3_POOLED}*(1-B{S3_POOLED})'
     f'/((B{S3_MDE_IN}*B{S3_RATE_A})^2))',
     FMT_INT, "2(z_α/2+z_β)²p̄(1−p̄)/δ²", "δ = 预定 MDE × p_A", True),
    (S3_N_CUR, "当前每组样本", f"={W}B{S2_VISIT}", FMT_INT, "n_A", "对照组访客数", True),
    (S3_N_OK, "样本是否充足（按预定 MDE）", f'=IF(B{S3_N_CUR}>=B{S3_N_REQ},"充足","不足")', None,
     "n ≥ n_required", "条件格式着色", True),
]
for r, label, value, fmt, how, note, is_formula in power_rows:
    ws3.cell(row=r, column=1, value=label).font = FONT_BOLD
    cell = ws3.cell(row=r, column=2, value=value)
    cell.font = FONT_BOLD
    cell.fill = FILL_CALC if is_formula else FILL_LIGHT
    if fmt:
        cell.number_format = fmt
    ws3.cell(row=r, column=3, value=how).font = FONT_NOTE
    ws3.cell(row=r, column=4, value=note).font = FONT_NOTE
    for c in range(1, 5):
        cc = ws3.cell(row=r, column=c)
        cc.border = BOX
        cc.alignment = Alignment(horizontal="center" if c == 2 else "left",
                                 vertical="center", wrap_text=True)

add_section(ws3, "三、次要指标：人均访问时长（秒，连续变量 Z 近似）", S3_SEC2_SEC, 4)
for c, name in zip(range(1, 5), ["组别 / 统计量", "样本量", "均值", "标准差"]):
    ws3.cell(row=S3_SEC2_HEAD, column=c, value=name)
style_header(ws3, S3_SEC2_HEAD, 1, 4)

secondary = [("对照组", 23180, 129.1, 62.3), ("实验组", 22960, 130.6, 63.1)]
for i, (name, n, mean, sd) in enumerate(secondary):
    r = S3_SEC2_A + i
    ws3.cell(row=r, column=1, value=name).font = FONT_BOLD
    ws3.cell(row=r, column=2, value=n).number_format = FMT_INT
    ws3.cell(row=r, column=3, value=mean).number_format = FMT_PLAIN
    ws3.cell(row=r, column=4, value=sd).number_format = FMT_PLAIN
    for c in range(1, 5):
        cc = ws3.cell(row=r, column=c)
        cc.border = BOX
        cc.alignment = Alignment(horizontal="left" if c == 1 else "right", vertical="center")

sub_rows = [
    (S3_SEC2_DIFF, "差值（实验−对照）", f"=C{S3_SEC2_B}-C{S3_SEC2_A}", FMT_PLAIN),
    (S3_SEC2_SE, "标准误", f"=SQRT(D{S3_SEC2_B}^2/B{S3_SEC2_B}+D{S3_SEC2_A}^2/B{S3_SEC2_A})", "0.0000"),
    (S3_SEC2_Z, "Z 值", f'=IF(B{S3_SEC2_SE}=0,"",B{S3_SEC2_DIFF}/B{S3_SEC2_SE})', "0.000"),
    (S3_SEC2_P, "p 值（双尾）", f'=IF(B{S3_SEC2_Z}="","",2*(1-NORMSDIST(ABS(B{S3_SEC2_Z}))))', FMT_P),
    (S3_SEC2_VERDICT, "判定", f'=IF(B{S3_SEC2_P}<0.05,"显著","不显著")', None),
]
for r, label, formula, fmt in sub_rows:
    ws3.cell(row=r, column=1, value=label).font = FONT_BOLD
    cell = ws3.cell(row=r, column=2, value=formula)
    cell.font = FONT_BOLD
    cell.fill = FILL_CALC
    if fmt:
        cell.number_format = fmt
    for c in range(1, 5):
        cc = ws3.cell(row=r, column=c)
        cc.border = BOX
        cc.alignment = Alignment(horizontal="center" if c == 2 else "left", vertical="center")


def cf_equal(addr: str, text: str, good: bool) -> None:
    """给“等于某文本”的单元格着色。"""
    ws3.conditional_formatting.add(addr, CellIsRule(
        operator="equal", formula=[f'"{text}"'],
        fill=FILL_GOOD if good else FILL_BAD,
        font=Font(color=XL_GOOD_FG if good else XL_BAD_FG, bold=True)))


def cf_sign(addr: str) -> None:
    """涨跌着色：>0 绿，<0 红。"""
    ws3.conditional_formatting.add(addr, CellIsRule(
        operator="greaterThan", formula=["0"], fill=FILL_GOOD,
        font=Font(color=XL_GOOD_FG, bold=True)))
    ws3.conditional_formatting.add(addr, CellIsRule(
        operator="lessThan", formula=["0"], fill=FILL_BAD,
        font=Font(color=XL_BAD_FG, bold=True)))


ws3.conditional_formatting.add(f"B{S3_P}", CellIsRule(
    operator="lessThan", formula=["0.05"], fill=FILL_GOOD, font=Font(color=XL_GOOD_FG, bold=True)))
ws3.conditional_formatting.add(f"B{S3_P}", CellIsRule(
    operator="greaterThanOrEqual", formula=["0.05"], fill=FILL_BAD, font=Font(color=XL_BAD_FG, bold=True)))
cf_equal(f"B{S3_SIG}", "显著", True)
cf_equal(f"B{S3_SIG}", "不显著", False)
cf_equal(f"B{S3_CONCL}", "实验组显著优于对照组", True)
cf_equal(f"B{S3_CONCL}", "未达显著或方向不一致", False)
cf_sign(f"B{S3_LIFT_REL}")
cf_sign(f"B{S3_LIFT_PP}")
ws3.conditional_formatting.add(f"B{S3_POWER}", CellIsRule(
    operator="greaterThanOrEqual", formula=["0.8"], fill=FILL_GOOD, font=Font(color=XL_GOOD_FG, bold=True)))
ws3.conditional_formatting.add(f"B{S3_POWER}", CellIsRule(
    operator="lessThan", formula=["0.8"], fill=FILL_WARN, font=Font(color=XL_WARN_FG, bold=True)))
cf_equal(f"B{S3_N_OK}", "充足", True)
cf_equal(f"B{S3_N_OK}", "不足", False)
cf_equal(f"B{S3_SEC2_VERDICT}", "显著", True)
cf_equal(f"B{S3_SEC2_VERDICT}", "不显著", False)

for c, w in zip("ABCD", [28, 16, 34, 30]):
    ws3.column_dimensions[c].width = w

# ============================================================================
# Sheet 4：决策建议
# ============================================================================
ws4 = wb.create_sheet("决策建议")
ws4.sheet_properties.tabColor = xl_color("#A5A5A5")
add_title(ws4, "决策建议 · 上线判断、收入影响与后续实验", 6)

add_section(ws4, "一、上线建议（公式自动判定）", 3, 6)
ws4.cell(row=S4_ADVICE, column=1, value="建议").font = FONT_BOLD
ws4.cell(row=S4_ADVICE, column=1).fill = FILL_LIGHT
ws4.merge_cells(start_row=S4_ADVICE, start_column=2, end_row=S4_ADVICE, end_column=6)
ws4.cell(row=S4_ADVICE, column=2, value=(
    f'=IF(AND(统计分析!B{S3_P}<0.05,统计分析!B{S3_CI_LO}>0),'
    f'"建议上线：先灰度 20% 流量观察 7 天，无异常后全量",'
    f'IF(统计分析!B{S3_P}<0.05,'
    f'"方向显著但区间不稳：建议延长实验 7 天再定",'
    f'"暂不上线：效应未达显著，先把样本量补足"))'
))
ws4.cell(row=S4_ADVICE, column=2).font = Font(name="微软雅黑", size=11, bold=True, color=XL_PRIMARY)
ws4.cell(row=S4_ADVICE, column=2).alignment = Alignment(horizontal="left", vertical="center",
                                                        wrap_text=True, indent=1)
for c in range(2, 7):
    ws4.cell(row=S4_ADVICE, column=c).border = BOX
ws4.row_dimensions[S4_ADVICE].height = 36

ws4.cell(row=S4_BASIS, column=1, value="判断依据").font = FONT_BOLD
ws4.cell(row=S4_BASIS, column=1).fill = FILL_LIGHT
ws4.merge_cells(start_row=S4_BASIS, start_column=2, end_row=S4_BASIS, end_column=6)
ws4.cell(row=S4_BASIS, column=2, value=(
    f'="p 值 "&TEXT(统计分析!B{S3_P},"0.0000")&"（α=0.05）；95% CI 下限 "'
    f'&TEXT(统计分析!B{S3_CI_LO},"0.000")&" pp；相对提升 "&TEXT(统计分析!B{S3_LIFT_REL},"0.0%")'
    f'&"；当前样本量可稳定检出的最小效应 "&TEXT(统计分析!B{S3_MDE80},"0.0%")'
))
ws4.cell(row=S4_BASIS, column=2).font = FONT_BODY
ws4.cell(row=S4_BASIS, column=2).alignment = Alignment(horizontal="left", vertical="center",
                                                       wrap_text=True, indent=1)
for c in range(2, 7):
    ws4.cell(row=S4_BASIS, column=c).border = BOX

add_section(ws4, "二、收入影响测算（改参数即可重算）", 7, 6)
for c, name in zip(range(1, 4), ["参数 / 指标", "取值", "说明"]):
    ws4.cell(row=S4_MONEY_HEAD, column=c, value=name)
style_header(ws4, S4_MONEY_HEAD, 1, 3)

money_rows = [
    (S4_M0, "月度总访客数", 100000, FMT_INT, "输入：近 30 天全站访客", False),
    (S4_M1, "实验组月访客数", f"=B{S4_M0}/2", FMT_INT, "按 50/50 分流折算", True),
    (S4_M2, "转化率绝对提升", f"={W}D{S2_RATE}", FMT_RATE, "来自数据汇总", True),
    (S4_M3, "月增量转化数", f'=IF(OR(B{S4_M1}="",B{S4_M2}=""),"",B{S4_M1}*B{S4_M2})',
     FMT_INT, "访客 × 绝对提升", True),
    (S4_M4, "客单价（元）", 86, FMT_MONEY, "输入：试用转付费的当期客单价", False),
    (S4_M5, "月增收（元）", f'=IF(B{S4_M3}="","",B{S4_M3}*B{S4_M4})', FMT_MONEY, "增量转化 × 客单价", True),
    (S4_M6, "年增收（元）", f'=IF(B{S4_M5}="","",B{S4_M5}*12)', FMT_MONEY, "月增收 × 12", True),
    (S4_M7, "增收区间下限（元/月）",
     f'=IF(统计分析!B{S3_CI_LO}="","",B{S4_M1}*(统计分析!B{S3_CI_LO}/100)*B{S4_M4})',
     FMT_MONEY, "按 95% CI 下限（保守）", True),
    (S4_M8, "增收区间上限（元/月）",
     f'=IF(统计分析!B{S3_CI_HI}="","",B{S4_M1}*(统计分析!B{S3_CI_HI}/100)*B{S4_M4})',
     FMT_MONEY, "按 95% CI 上限（乐观）", True),
]
for r, label, value, fmt, note, is_formula in money_rows:
    ws4.cell(row=r, column=1, value=label).font = FONT_BOLD
    cell = ws4.cell(row=r, column=2, value=value)
    cell.font = FONT_BOLD
    cell.fill = FILL_CALC if is_formula else FILL_LIGHT
    if fmt:
        cell.number_format = fmt
    ws4.cell(row=r, column=3, value=note).font = FONT_NOTE
    for c in range(1, 4):
        cc = ws4.cell(row=r, column=c)
        cc.border = BOX
        cc.alignment = Alignment(horizontal="right" if c == 2 else "left", vertical="center")

add_section(ws4, "三、风险与后续实验计划", S4_PLAN_SEC, 7)
headers = ["序号", "实验项", "验证目标", "所需样本（每组）", "负责人", "计划周期", "状态"]
for i, name in enumerate(headers, start=1):
    ws4.cell(row=S4_PLAN_HEAD, column=i, value=name)
style_header(ws4, S4_PLAN_HEAD, 1, len(headers))

plan_rows = [
    (1, "新文案灰度 20% 全链路验证", "确认支付 / 开通环节无额外流失", 12000, "增长组", "2 周", "待启动"),
    (2, "免费试用 7 天 vs 14 天", "找出试用时长的最优解", 26000, "增长组", "3 周", "待排期"),
    (3, "新文案 + 价格锚点组合", "验证价格呈现方式的叠加效应", 30000, "增长组", "3 周", "待排期"),
    (4, "7 日留存作为主指标复测", "确认增量不是「薅羊毛」用户", 26000, "数据组", "4 周", "待排期"),
]
r = S4_PLAN_HEAD + 1
for item in plan_rows:
    for i, value in enumerate(item, start=1):
        cell = ws4.cell(row=r, column=i, value=value)
        cell.border = BOX
        cell.font = FONT_BODY
        cell.alignment = Alignment(horizontal="center" if i in (1, 4, 6, 7) else "left",
                                   vertical="center", wrap_text=True)
        if i == 4:
            cell.number_format = FMT_INT
    r += 1
PLAN_LAST = r - 1

ws4.merge_cells(f"A{r + 1}:G{r + 1}")
ws4[f"A{r + 1}"] = ("提示：收入测算为线性外推，未计入季节性、渠道结构与用户质量差异；"
                    "上线前须用小流量灰度验证真实增量，再放大预算。")
ws4[f"A{r + 1}"].font = FONT_NOTE
ws4[f"A{r + 1}"].alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

for phrase, kind in (("建议上线", "good"), ("暂不上线", "bad"), ("区间不稳", "warn")):
    fill = {"good": FILL_GOOD, "bad": FILL_BAD, "warn": FILL_WARN}[kind]
    fg = {"good": XL_GOOD_FG, "bad": XL_BAD_FG, "warn": XL_WARN_FG}[kind]
    ws4.conditional_formatting.add(f"B{S4_ADVICE}", FormulaRule(
        formula=[f'ISNUMBER(SEARCH("{phrase}",$B${S4_ADVICE}))'],
        fill=fill, font=Font(color=fg, bold=True)))
cf_plan = f"G{S4_PLAN_HEAD + 1}:G{PLAN_LAST}"
ws4.conditional_formatting.add(cf_plan, CellIsRule(
    operator="equal", formula=['"已完成"'], fill=FILL_GOOD, font=Font(color=XL_GOOD_FG)))
ws4.conditional_formatting.add(cf_plan, CellIsRule(
    operator="equal", formula=['"待启动"'], fill=FILL_WARN, font=Font(color=XL_WARN_FG)))

for c, w in zip("ABCDEFG", [24, 20, 34, 18, 12, 12, 10]):
    ws4.column_dimensions[c].width = w

ws1.conditional_formatting.add("A18", FormulaRule(
    formula=['ISNUMBER(SEARCH("显著优于",$A$18))'], fill=FILL_GOOD, font=Font(color=XL_GOOD_FG, bold=True)))
ws1.conditional_formatting.add("A18", FormulaRule(
    formula=['ISNUMBER(SEARCH("未达显著",$A$18))'], fill=FILL_BAD, font=Font(color=XL_BAD_FG, bold=True)))

for ws in (ws1, ws2, ws3, ws4):
    ws.sheet_view.showGridLines = False
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.sheet_properties.pageSetUpPr.fitToPage = True

wb.properties.title = "A/B 实验分析报告"
wb.calculation.fullCalcOnLoad = True
wb.save(OUT)
print("saved:", OUT)
