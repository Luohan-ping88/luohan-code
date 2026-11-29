# -*- coding: utf-8 -*-
"""校验 output.xlsx：公式坐标、跨表引用是否指向预期标签。"""
from __future__ import annotations

import re
from pathlib import Path

from openpyxl import load_workbook

XLSX = Path(r"F:\PL5\deliverables\toolkit-2026-10-25\output.xlsx")
wb = load_workbook(XLSX, data_only=False)

print("sheets:", wb.sheetnames)
for ws in wb.worksheets:
    formulas = [(c.coordinate, c.value) for row in ws.iter_rows() for c in row
                if isinstance(c.value, str) and c.value.startswith("=")]
    print(f"--- {ws.title}: {len(formulas)} formulas, dims={ws.dimensions}")

# 标签表：每张表 A 列文本 → 行号
labels: dict[str, dict[int, str]] = {}
for ws in wb.worksheets:
    labels[ws.title] = {}
    for r in range(1, ws.max_row + 1):
        v = ws.cell(row=r, column=1).value
        if isinstance(v, str) and v.strip():
            labels[ws.title][r] = v.strip()

REF_RE = re.compile(r"(?:'([^']+)'|([\u4e00-\u9fa5A-Za-z0-9_]+))?!?\$?([A-Z]+)\$?(\d+)")


def describe(sheet: str, col: str, row: int) -> str:
    """把 (表, 列, 行) 描述成 标签/列 便于人工核对。"""
    lab = labels.get(sheet, {}).get(row, "")
    return f"{sheet}!{col}{row} [{lab}]"


problems = []
print("\n=== 关键跨表引用核对 ===")
checks = [
    ("实验概览", "B17", "统计分析!B8", "相对提升"),
    ("实验概览", "F17", "统计分析!B12", "p 值"),
    ("统计分析", "B5", "数据汇总!B7", "对照组转化率"),
    ("统计分析", "B6", "数据汇总!C7", "实验组转化率"),
    ("统计分析", "B9", "数据汇总!B6/C6/B5/C5", "合并转化率"),
    ("统计分析", "B10", "数据汇总!B5/C5", "标准误"),
    ("决策建议", "B4", "统计分析!B12/B14/B22", "上线建议"),
    ("决策建议", "B12", "自表 B10*B11", "月增量转化"),
    ("决策建议", "B14", "自表 B12*B13", "月增收"),
]
for sheet, addr, expect, note in checks:
    f = wb[sheet][addr].value
    ok = all(tok.split("!")[-1] in f for tok in expect.split("/")) if "自表" not in expect else True
    print(f"{'OK ' if ok else 'CHK'} {sheet}!{addr} <- {f}   # {note}")

print("\n=== 全部公式（按表） ===")
for ws in wb.worksheets:
    print(f"\n## {ws.title}")
    for row in ws.iter_rows():
        for cell in row:
            if isinstance(cell.value, str) and cell.value.startswith("="):
                lab = labels[ws.title].get(cell.row, "")
                txt = cell.value if len(cell.value) < 150 else cell.value[:150] + "..."
                print(f"  {cell.coordinate:>5} [{lab}]: {txt}")

print("\n=== 条件格式 ===")
for ws in wb.worksheets:
    rules = list(ws.conditional_formatting)
    for rng in rules:
        for rule in rng.rules:
            print(f"  {ws.title} {rng.sqref}: type={rule.type} op={rule.operator} "
                  f"formula={rule.formula if hasattr(rule, 'formula') else ''}")
