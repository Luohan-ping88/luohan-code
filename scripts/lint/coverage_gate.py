"""覆盖率棘轮门禁（只升不降）。

背景：CI 原先用 ``--cov-fail-under=80`` 绝对阈值。2026-12-01 全量实测（commit 022b743，
3570 passed）总覆盖率 45.15%，80% 是长期目标而非当前可达基线。直接保留 80 会让 CI 永久红；
直接删除门禁又会放任覆盖率继续退化。因此改为棘轮：

- 覆盖率 **低于基线** → FAIL（回退必须补测试，或显式 ``--snapshot`` 并说明原因）；
- 覆盖率 **高于基线** → PASS 并提示 ``--snapshot``，把基线棘轮到新值（只升不降）；
- 80% 目标保留在基线文件 ``target_percent`` 字段中，供后续迭代对照。

用法（CI）：
    python -m pytest tests -q --cov=src --cov-report=term-missing --cov-report=json
    python scripts/lint/coverage_gate.py --check
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = Path(__file__).with_name("coverage_baseline.json")
DEFAULT_REPORT = ROOT / "coverage.json"

# 浮点比较容差：覆盖率 JSON 为双精度，基线保留 2 位小数。
_EPSILON = 0.005


def load_baseline() -> dict:
    return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))


def read_total_percent(report_path: Path) -> float:
    """读取 pytest-cov JSON 报告的总覆盖率百分比。"""
    data = json.loads(report_path.read_text(encoding="utf-8"))
    return float(data["totals"]["percent_covered"])


def check(report_path: Path) -> int:
    baseline = load_baseline()
    floor = float(baseline["total_percent"])
    current = read_total_percent(report_path)
    target = baseline.get("target_percent", 80.0)
    print(
        f"[coverage_gate] current={current:.2f}% baseline={floor:.2f}% target={target:.2f}% "
        f"(report={report_path})"
    )
    if current < floor - _EPSILON:
        print(
            f"[coverage_gate] FAIL: 覆盖率回退 {floor:.2f}% -> {current:.2f}%。"
            "请为新代码补测试；若为删除冗余代码等正当下降，请 --snapshot 更新基线并在提交说明中给出理由。"
        )
        return 1
    if current > floor + _EPSILON:
        print(
            f"[coverage_gate] PASS（有提升）：请执行 --snapshot 将基线棘轮到 {current:.2f}%，防止回退。"
        )
    else:
        print("[coverage_gate] PASS（未回退）")
    return 0


def snapshot(report_path: Path) -> int:
    baseline = load_baseline()
    current = read_total_percent(report_path)
    baseline["total_percent"] = round(current, 2)
    BASELINE_PATH.write_text(
        json.dumps(baseline, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"[coverage_gate] snapshot written: total_percent={baseline['total_percent']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="覆盖率棘轮门禁")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="回退即失败")
    group.add_argument("--snapshot", action="store_true", help="把基线更新为当前值")
    parser.add_argument(
        "--report", type=Path, default=DEFAULT_REPORT, help="pytest-cov JSON 报告路径"
    )
    args = parser.parse_args(argv)
    if not args.report.exists():
        print(f"[coverage_gate] FAIL: 覆盖率报告不存在: {args.report}")
        return 2
    return check(args.report) if args.check else snapshot(args.report)


if __name__ == "__main__":
    sys.exit(main())
