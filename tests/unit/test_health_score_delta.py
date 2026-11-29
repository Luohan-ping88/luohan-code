"""健康评分回归锁（2026-10-25 审计 A7）。

两个缺陷被这组用例钉住：
1. **存量分恒 0**：P1=6/P2=62/P3=155 时原公式 = -57.5 → 0，连续 16 轮无分辨力；
   修复为「非 P0 项封顶扣 60 分」，P0 仍可一票打到 0。
2. **看不出"今天变差了没有"**：新增或退步必须能被读出来 ⇒ 增「增量评分」行，
   基线取上一期 daily_check 报告（报告即状态，不新增状态文件）。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DAILY_CHECK = ROOT / "scripts" / "daily_check.py"
sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="module")
def dc():
    spec = importlib.util.spec_from_file_location("_dc_health", DAILY_CHECK)
    module = importlib.util.module_from_spec(spec)
    sys.modules["_dc_health"] = module
    spec.loader.exec_module(module)
    return module


SAMPLE_REPORT = """# 体检报告

### 问题统计

| 严重级别 | 数量 | 说明 |
|----------|------|------|
| P0 阻断性 | 0 | 必须立即修复 |
| P1 高优先 | 6 | 应尽快修复 |
| P2 中优先 | 62 | 计划修复 |
| P3 低/建议 | 155 | 可选优化 |
| **合计** | **223** | |

**项目健康评分**: 🔴 0/100
"""


# --------------------------------------------------------------- 存量分
def test_stock_debt_is_capped(dc):
    """现行存量下不得恒 0：封顶后应为 40 分。"""
    assert dc.compute_health_score(0, 6, 62, 155) == 40


def test_p0_still_sinks_to_zero(dc):
    """封顶不得削弱 P0 敏感度：1 个 P0 ⇒ 30，4 个 P0 ⇒ 0。"""
    assert dc.compute_health_score(1, 6, 62, 155) == 30
    assert dc.compute_health_score(4, 6, 62, 155) == 0


def test_clean_project_is_100(dc):
    assert dc.compute_health_score(0, 0, 0, 0) == 100


def test_legacy_case_unchanged(dc):
    """未触顶时行为与旧公式一致（防止"修一个坏两个"）。"""
    assert dc.compute_health_score(1, 2, 3, 4) == 79


def test_pytest_caps_still_apply(dc):
    assert dc.compute_health_score(0, 0, 0, 0, pytest_ok=False) == 50
    assert dc.compute_health_score(0, 0, 0, 0, pytest_ok=True, pytest_degraded=True) == 60


# --------------------------------------------------------------- 增量分
def test_prev_counts_parsed(dc, tmp_path):
    (tmp_path / "daily_check_2026-10-24.md").write_text(SAMPLE_REPORT, encoding="utf-8")
    dc.REPORTS_DIR = tmp_path
    counts, day = dc._prev_score_counts("2026-10-25")
    assert counts == (0, 6, 62, 155)
    assert day == "2026-10-24"


def test_prev_counts_ignores_same_day(dc, tmp_path):
    """当天的报告不能当基线（否则永远 0 差异）。"""
    (tmp_path / "daily_check_2026-10-25.md").write_text(SAMPLE_REPORT, encoding="utf-8")
    dc.REPORTS_DIR = tmp_path
    counts, _ = dc._prev_score_counts("2026-10-25")
    assert counts is None


def test_prev_counts_missing_is_none(dc, tmp_path):
    dc.REPORTS_DIR = tmp_path
    assert dc._prev_score_counts("2026-10-25") == (None, None)


def test_prev_counts_malformed_is_none(dc, tmp_path):
    (tmp_path / "daily_check_2026-10-24.md").write_text("# 无统计表", encoding="utf-8")
    dc.REPORTS_DIR = tmp_path
    assert dc._prev_score_counts("2026-10-25") == (None, None)
