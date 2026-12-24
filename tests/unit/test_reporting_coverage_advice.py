"""邮件「覆盖决策」摘要的回归测试（纯计算，O-8：不写生产目录）。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.app.tasks.reporting import build_coverage_advice  # noqa: E402


def test_coverage_advice_contains_budget_and_allocation():
    line = build_coverage_advice((32768, 50000))
    assert line.startswith("【覆盖决策】")
    assert "32768" in line and "50000" in line
    # 5 万注的最优解必须给出 5 位给号数（形如 5/10/10/10/10）
    assert "5/10/10/10/10" in line
    assert "全中" in line and "≥4 位" in line


def test_coverage_advice_empty_on_bad_budget():
    # 预算不可行 → 跳过该项；全不可行 → 空串（不抛异常）
    assert build_coverage_advice((1,)) == ""
