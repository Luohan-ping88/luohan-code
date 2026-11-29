#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PL5 哨兵服务兼容入口。

【审计 H9 2026-10-25】原实现导入不存在的 ``monitor.sentinel_service``，
入口必然 ImportError。现统一委托给实际存在的单次哨兵 ``monitor.cycle_sentinel``
（Windows 计划任务 WB_DataCycleSentinel 每 5 分钟调用同一入口）。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from monitor.cycle_sentinel import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
