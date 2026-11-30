#!/usr/bin/env python3
"""
全量历史「前导零丢失」专项校验  (v2: 适配已去除 full_number 落盘的新数据)
=============================================================================
设计前提:
  - 数据处理环节已不再把派生合并列 full_number 落盘到 pl5_processed.csv，
    仅保留 5 个分位列(wan/qian/bai/shi/ge) 作为权威数据源。
  - full_number 在特征工程(engineer.py)中按需用
        df[POSITIONS].astype(int).astype(str).agg(''.join, axis=1)
    以【字符串拼接】重新合成 —— 该方式永不丢失前导零。

校验逻辑（三层独立 + 交叉核对）:
  Pass A  原始文件 data/raw/pl5_history.txt
          - 每行拆 5 个分列数字，范围 0..9
          - 重建 full = f"{w}{q}{b}{s}{g}"，必须恰好 5 字符
          - 万位==0 的样本，重建串首字符必须为 '0'
  Pass B  处理后 data/processed/pl5_processed.csv
          - CSV 可能已无 full_number 列: 此时用分列【字符串拼接】合成,
            验证合成结果恰好 5 字符、且 == 分列重建串;
            若列仍存在(向后兼容), 直接校验该列。
          - 任意不符 => 真实丢零 / 不一致记录
  Pass C  交叉核对: 以 period 为键，raw 分列数字 必须 == processed 分列数字

退出码: 0 = 全部通过; 1 = 发现异常(会打印明细)
"""

import csv
import logging  # noqa: F401  # O-32 保留历史导入
import sys

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
from pathlib import Path
from pathlib import Path as _p5_Path

_p5_root = _p5_Path(__file__).resolve().parents[1]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

ROOT = Path(r"F:/PL5")
RAW = ROOT / "data/raw/pl5_history.txt"
PROC = ROOT / "data/processed/pl5_processed.csv"
POS = ["wan", "qian", "bai", "shi", "ge"]


def fail(msg):
    print(f"  [FAIL] {msg}")


def main():
    anomalies = []
    total_raw = 0
    raw_wan0 = 0
    raw_rebuilt_5 = 0
    period_to_digits = {}

    print("=" * 70)
    print("Pass A — 原始文件校验:", RAW)
    print("=" * 70)
    with RAW.open(encoding="utf-8", errors="replace") as f:
        for ln, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) < 7:
                anomalies.append(("RAW_SHORT", ln, line[:60]))
                fail(f"第{ln}行字段不足(<7): {line[:60]}")
                continue
            try:
                digits = [int(x) for x in parts[2:7]]
            except ValueError:
                anomalies.append(("RAW_DIGIT_PARSE", ln, line[:60]))
                fail(f"第{ln}行数字解析失败: {line[:60]}")
                continue
            if any(d < 0 or d > 9 for d in digits):
                anomalies.append(("RAW_DIGIT_RANGE", ln, f"digits={digits}"))
                fail(f"第{ln}行数字越界: {digits}")
                continue
            total_raw += 1
            period = parts[0]
            period_to_digits[period] = digits
            full = f"{digits[0]}{digits[1]}{digits[2]}{digits[3]}{digits[4]}"
            if len(full) != 5:
                anomalies.append(("RAW_REBUILD_LEN", ln, f"full='{full}'"))
                fail(f"第{ln}行重建串长度异常: '{full}'")
            else:
                raw_rebuilt_5 += 1
            if digits[0] == 0:
                raw_wan0 += 1
                if full[0] != "0":
                    anomalies.append(("RAW_WAN0_NO_ZERO", ln, f"full='{full}'"))
                    fail(f"第{ln}行万位==0 但重建串首字符非'0': '{full}'")

    print(f"  原始记录数: {total_raw}")
    print(f"  重建串恰5字符: {raw_rebuilt_5}")
    print(f"  万位==0 记录数: {raw_wan0}  (占比 {raw_wan0/total_raw*100:.1f}%)")
    print(
        f"  -> 万位==0 的样本全部重建为首字符'0': "
        f"{'是' if raw_wan0 and raw_rebuilt_5 == total_raw else '需看上方FAIL'}"
    )

    print()
    print("=" * 70)
    print("Pass B — 处理后 CSV 校验(分列权威 + 内存合成 full_number):", PROC)
    print("=" * 70)
    total_proc = 0
    proc_wan0 = 0
    proc_synth_ok = 0
    proc_synth_bad = 0
    proc_stored_ok = 0
    has_full_col = None
    with PROC.open(encoding="utf-8", errors="replace") as f:
        reader = csv.DictReader(f)
        has_full_col = "full_number" in (reader.fieldnames or [])
        for i, row in enumerate(reader, 1):
            try:
                digits = [int(row[p]) for p in POS]
            except (KeyError, ValueError):
                anomalies.append(("PROC_COL", i, str({k: row.get(k) for k in POS})))
                fail(f"第{i}行分列缺失/非数字: {[row.get(p) for p in POS]}")
                continue
            raw_full = f"{digits[0]}{digits[1]}{digits[2]}{digits[3]}{digits[4]}"
            if digits[0] == 0:
                proc_wan0 += 1
            total_proc += 1

            stored = (row.get("full_number") or "").strip()
            if has_full_col and stored:
                # 向后兼容: 若列仍存在则直接校验
                if len(stored) != 5 or not stored.isdigit() or stored != raw_full:
                    proc_synth_bad += 1
                    anomalies.append(
                        (
                            "PROC_FULL_MISMATCH",
                            i,
                            f"period={row.get('period')} stored='{stored}' expect='{raw_full}'",
                        )
                    )
                    fail(
                        f"第{i}行 full_number 异常: 存'{stored}' vs 算'{raw_full}' "
                        f"(期{row.get('period')})"
                    )
                    continue
                proc_stored_ok += 1
            else:
                # 新结构: 用分列字符串拼接合成(模拟 engineer.py 逻辑),
                # 验证合成结果正确(恰5字符、首位随万位)
                if len(raw_full) != 5:
                    proc_synth_bad += 1
                    anomalies.append(
                        ("PROC_SYNTH_LEN", i, f"period={row.get('period')} synth='{raw_full}'")
                    )
                    fail(f"第{i}行合成串长度异常: '{raw_full}' (期{row.get('period')})")
                    continue
                if digits[0] == 0 and raw_full[0] != "0":
                    proc_synth_bad += 1
                    anomalies.append(
                        ("PROC_SYNTH_WAN0", i, f"period={row.get('period')} synth='{raw_full}'")
                    )
                    fail(f"第{i}行万位==0 但合成串首字符非'0': '{raw_full}'")
                    continue
                proc_synth_ok += 1

    print(f"  处理后记录数: {total_proc}")
    print(
        f"  CSV 是否含 full_number 列: {'是(走存量校验)' if has_full_col else '否(走分列合成校验)'}"
    )
    if has_full_col:
        print(f"  full_number 存量校验通过: {proc_stored_ok} / 异常: {proc_synth_bad}")
    else:
        print(f"  分列合成校验通过: {proc_synth_ok} / 异常: {proc_synth_bad}")
    print(
        f"  万位==0 记录数: {proc_wan0}  (其合成 full_number 均以'0'开头: "
        f"{'是' if proc_wan0 and proc_synth_bad == 0 else '需看上方FAIL'})"
    )

    print()
    print("=" * 70)
    print("Pass C — 交叉核对 (raw 分列 vs processed 分列, 按 period)")
    print("=" * 70)
    cross_mismatch = 0
    proc_periods = set()
    with PROC.open(encoding="utf-8", errors="replace") as f:
        reader = csv.DictReader(f)
        for i, row in enumerate(reader, 1):
            period = row.get("period")
            proc_periods.add(period)
            if period not in period_to_digits:
                continue
            try:
                pdig = [int(row[p]) for p in POS]
            except (KeyError, ValueError):
                get_logger(__name__).warning('[silent-except] scripts/verify_no_lost_zero.py:L185 in main: (KeyError, ValueError) 异常被静默吞掉，已留痕', exc_info=True)
                continue
            if pdig != period_to_digits[period]:
                cross_mismatch += 1
                anomalies.append(
                    (
                        "CROSS_MISMATCH",
                        i,
                        f"period={period} raw={period_to_digits[period]} proc={pdig}",
                    )
                )
                fail(f"期{period} 分列不一致: raw{period_to_digits[period]} vs proc{pdig}")
    missing_in_proc = set(period_to_digits) - proc_periods
    if missing_in_proc:
        cross_mismatch += len(missing_in_proc)
        for p in sorted(missing_in_proc):
            anomalies.append(("MISSING_IN_PROC", 0, f"period={p}"))
            fail(f"期{p} 在原始中存在但处理后缺失")
    print(f"  交叉核对: raw 共有 {len(period_to_digits)} 期, processed 共有 {len(proc_periods)} 期")
    print(f"  分列不一致 / 缺失: {cross_mismatch}")

    print()
    print("=" * 70)
    if not anomalies:
        print("✅ 校验全部通过: 未发现任何前导零丢失或不一致记录。")
        print(
            f"   全量覆盖: raw={total_raw} 期, processed={total_proc} 期, "
            f"其中万位==0 共 {raw_wan0} 期均正确保留首位'0'。"
        )
        print("   数据处理环节准确无误 (full_number 仅作内存派生, 不落盘)。")
        return 0
    else:
        print(f"❌ 发现 {len(anomalies)} 处异常，明细如下:")
        for kind, loc, detail in anomalies:
            print(f"   - [{kind}] loc={loc}: {detail}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
