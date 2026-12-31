#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""预测台账期号连续性检查（只读，零副作用）—— O-25 / P0。

背景（2026-09-28 根因核查）：
    `data/archive/prediction_archive.json` 存在 5 个缺期（2026190、2026202、
    2026203、2026224、2026233），全部真实开奖过。根因是「周期中断 × 目标期号按
    最新已开奖期+1 推进」：一旦某周期在 final_prediction 之前中断，该期号就被
    下一周期**永久跳过**，而全库此前没有任何台账断号检测机制
    （`src/core/data/validator.py` 的缺号检查只作用于开奖数据，不校验 archive）。

本脚本只做只读检查，供日循环复检调用：
    exit 0 = 台账连续（无断号，且最新预测期号 = 开奖末行期号 + 1）
    exit 1 = 发现断号 / 最新预测期号落后
    exit 2 = 故障（文件缺失或不可解析）

用法：
    python scripts/check_prediction_archive_continuity.py
    python scripts/check_prediction_archive_continuity.py --archive <path> --history <path>
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 【O-25 P1 2026-09-28】核心逻辑平移至 src/core/data/archive_continuity.py（可导入核心），
# 本脚本保留 CLI 入口与展示/退出码语义，反向 import 复用，避免两份实现漂移。
from src.core.data.archive_continuity import (  # noqa: E402
    DEFAULT_ARCHIVE,
    DEFAULT_HISTORY,
    EXIT_BREAK,
    EXIT_FAULT,
    EXIT_OK,
    find_gaps,
    load_periods,
)

__all__ = [
    "DEFAULT_ARCHIVE",
    "DEFAULT_HISTORY",
    "EXIT_OK",
    "EXIT_BREAK",
    "EXIT_FAULT",
    "load_periods",
    "find_gaps",
    "main",
]


def expected_next_period(last_draw: int, history_path=None) -> int:
    """开奖末行期号对应的下一期号（跨年归零）。

    【跨年重置 2026-12-31】2026351 的下一期是 2027001，而不是 2026352；旧写法
    ``last_draw + 1`` 会在跨年首期把正常 rollover 误报为「超前」。
    有 7 位期号且 history 末行日期与本行一致时走开奖日历推算；否则保守 +1
    （兼容合成小期号的单测）。
    """
    if history_path is not None and int(last_draw) >= 1_000_000:
        try:
            last = ""
            text = Path(history_path).read_text(encoding="utf-8", errors="replace")
            for line in text.splitlines():
                if line.strip():
                    last = line.strip()
            parts = last.split()
            if (
                len(parts) >= 2
                and parts[0].isdigit()
                and int(parts[0]) == int(last_draw)
                and parts[1][:4] == str(last_draw)[:4]
            ):
                from src.core.adaptive.period_calendar import compute_next_period

                return int(compute_next_period(int(last_draw), parts[1]))
        except Exception:
            pass
    return int(last_draw) + 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="预测台账期号连续性检查（只读）")
    ap.add_argument("--archive", default=str(DEFAULT_ARCHIVE))
    ap.add_argument("--history", default=str(DEFAULT_HISTORY))
    args = ap.parse_args(argv)

    try:
        arch_periods, hist_periods = load_periods(Path(args.archive), Path(args.history))
    except Exception as exc:  # 故障：不可读/不可解析
        print(f"[FAULT] 读取失败: {exc}")
        return EXIT_FAULT

    gaps, lo, hi = find_gaps(arch_periods, hist_periods)
    last_draw = hist_periods[-1]
    latest_pred = arch_periods[-1] if arch_periods else None

    print(f"台账期号范围: {lo}–{hi}（{len(arch_periods)} 条）")
    print(f"开奖末行期号: {last_draw}｜台账最新预测期号: {latest_pred}")

    expected_next = expected_next_period(last_draw, args.history)
    missing_current = latest_pred is None or latest_pred != expected_next

    if gaps:
        print(f"\n[断号] 区间内缺失 {len(gaps)} 期: {gaps}")
    else:
        print("\n[断号] 无")

    if missing_current:
        # 【交叉审查 🟡 修正 2026-09-28】区分「落后」与「超前」：
        # latest_pred < expected_next = 本轮预测尚未入库/周期未完成（真落后）；
        # latest_pred > expected_next = 预测期超前于开奖数据（目标期推进快于开奖，
        # 属异常状态但不是「尚未入库」，旧文案会误导排障方向）。
        if latest_pred is not None and latest_pred > expected_next:
            print(
                f"[超前] 最新预测期号 {latest_pred} > 应开期号（{expected_next}）："
                "预测期推进快于开奖数据，请核查目标期号逻辑"
            )
        else:
            print(
                f"[落后] 最新预测期号应为 {expected_next}，实为 {latest_pred}"
                "（本轮预测尚未入库或周期未完成）"
            )
    else:
        print("[落后] 无（本轮预测已入库）")

    if gaps or missing_current:
        return EXIT_BREAK
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
