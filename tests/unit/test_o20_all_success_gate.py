"""O-20 回归测试：主链「本轮是否成功」判定（all_success）不再恒真。

背景（2026-09-26 recheck_2026258，代码审查师独立复核发现）：
`src/app/auto_scheduler_v8.py` 中 ``success_count`` 与 ``total_executed`` 曾共用
同一个谓词 ``_counted_as_done``，二者恒等 ⇒ ``all_success`` 退化为
``total_executed > 0`` 恒真 —— 任何 FAILED 任务都被排除在分母之外，
「N/N 成功」「单次流程执行成功」与 ``last_run_success`` 成为**恒真假阳性**。

本测试**直接 exec 生产源码片段**（非复刻实现），确保测的是真实逻辑：
- 等价性：对本轮真实构成（0 FAILED），新旧判定结果一致；
- 修复性：一旦出现 FAILED，新判定如实为 False（旧判定仍 True = 假阳性）。
"""

from __future__ import annotations

import os
import re
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_PATH = REPO_ROOT / "src" / "app" / "auto_scheduler_v8.py"

# 从生产源码中抓取判定片段：_counted_as_done 定义 → total_executed 赋值。
# 【2026-10-07 修复】起点由 `_counted_as_done` 上移到 `_SKIPPED_ABNORMAL_REASONS`：
# O-40 根治开关（commit 00b73ca）在二者之间插入了 `_timeout_blocks_success()` 与
# `_timeout_blocks = ...`，原正则从 `_counted_as_done` 起抓会把这两个定义排除在外，
# 导致 exec 时 NameError(_timeout_blocks) —— 本锁 3/3 用例失效、完全失明而无人察觉。
# 抓取范围必须与「判定所依赖的全部前置定义」对齐，否则锁会静默失效。
_SNIPPET_RE = re.compile(
    r"            _SKIPPED_ABNORMAL_REASONS = frozenset\(.*?total_executed = len\(results\)",
    re.DOTALL,
)


def _run_production_snippet(results: dict) -> tuple[int, int, bool]:
    """执行生产源码中的统计片段，返回 (success_count, total_executed, all_success)。"""
    source = SRC_PATH.read_text(encoding="utf-8")
    match = _SNIPPET_RE.search(source)
    assert match, "未能在 auto_scheduler_v8.py 中定位 O-20 判定片段（源码结构可能已变）"
    # os 为片段内 _timeout_blocks_success() 读取环境变量所必需
    namespace: dict = {"results": results, "os": os}
    snippet = textwrap.dedent(match.group(0))
    exec(snippet, namespace)  # 受控执行本仓库生产片段（勿加 noqa: S102，该规则未启用会报 RUF100）
    success_count = namespace["success_count"]
    total_executed = namespace["total_executed"]
    all_success = total_executed > 0 and success_count == total_executed
    return success_count, total_executed, all_success


def _legacy_all_success(results: dict) -> bool:
    """修复前的旧判定（保留用于对照，证明缺陷曾存在）。"""
    def _legacy_done(r):
        return r.get("status") in ("SUCCESS", "SUCCESS_WITH_WARNING") or (
            r.get("status") == "SKIPPED"
            and r.get("reason") == "completed_by_other_executor"
        )

    success = sum(1 for r in results.values() if _legacy_done(r))
    total = len([r for r in results.values() if _legacy_done(r)])
    return total > 0 and success == total


def _s(name: str, status: str, reason: str | None = None) -> dict:
    item = {"status": status}
    if reason is not None:
        item["reason"] = reason
    return {name: item}


def _real_cycle_results() -> dict:
    """2026-09-25 周期真实构成（日志 L225290-225309，摘要「18/18」）+ 2026-10-17 增补。

    22 个结果项 = 7 SUCCESS + 15 SKIPPED，其中 SUCCESS 增补
    process_monitor / lateral_supply（LBSC M0-A/M2 前置 config-gated 任务）；
    SKIPPED 含 13 条 TASK-MUTEX（reason=completed_by_other_executor）+ 2 条续跑
    （reason 不同，如 L225286「上一轮已完成（当前周期），跳过不重跑」）。
    旧判定只把 13 条 mutex SKIPPED 计入 ⇒ 打印「18/18」；
    新判定把全部 SKIPPED 计入 ⇒ 打印「22/22」，结论同为成功（等价）。
    """
    results: dict = {}
    for name in ("data_fetch", "continuous_review", "research_sweep",
                 "signal_gate_sweep", "horizon_drift_sweep",
                 "process_monitor", "lateral_supply"):
        results.update(_s(name, "SUCCESS"))

    mutex_skipped = [
        "reconcile_archive", "optimization", "training", "self_evolve",
        "incremental_training", "first_prediction_verification",
        "second_prediction_verification", "third_prediction_verification",
        "deep_strategy_optimization", "prediction_preview", "final_prediction",
        "final_prediction_verification", "pre_sale_prediction",
    ]
    for name in mutex_skipped:
        results.update(_s(name, "SKIPPED", "completed_by_other_executor"))

    # 2 条续跑型 SKIPPED（reason 非 completed_by_other_executor）
    for name in ("evaluation", "send_report"):
        results.update(_s(name, "SKIPPED", "already_completed_current_cycle"))
    return results


class TestO20AllSuccessGate:
    """O-20：主链成功判定的等价性与修复性。"""

    def test_production_snippet_locatable(self):
        """生产源码片段必须可定位（防止结构漂移导致测试静默失效）。"""
        assert _SNIPPET_RE.search(SRC_PATH.read_text(encoding="utf-8"))

    def test_equivalence_on_real_cycle(self):
        """等价性：本轮真实构成（0 FAILED）下，新旧判定结果完全一致。"""
        results = _real_cycle_results()
        assert len(results) == 22
        success, total, all_success = _run_production_snippet(results)
        # 新判定：7 SUCCESS + 15 SKIPPED 全部计入 ⇒ 22/22
        assert (success, total) == (22, 22)
        assert all_success is True
        assert _legacy_all_success(results) is all_success, "0 FAILED 时新旧结论必须一致"

    def test_failed_task_no_longer_masked(self):
        """修复性：出现 FAILED 时新判定如实为 False（旧判定 True = 假阳性）。"""
        results = _real_cycle_results()
        results.update(_s("training", "FAILED"))
        success, total, all_success = _run_production_snippet(results)
        assert (success, total) == (21, 22)
        assert all_success is False, "O-20 修复后 FAILED 必须使 all_success=False"
        # 旧逻辑会把 FAILED 排除在分母外 → 恒真（缺陷证据）
        assert _legacy_all_success(results) is True

    def test_non_mutex_skipped_not_treated_as_failure(self):
        """非 TASK-MUTEX 的 SKIPPED 仍视为良性跳过，不误报失败。"""
        results = {
            "data_fetch": {"status": "SUCCESS"},
            "evaluation": {"status": "SKIPPED", "reason": "already_done_today"},
        }
        _, _, all_success = _run_production_snippet(results)
        assert all_success is True

    def test_empty_results_is_not_success(self):
        """空结果集不能判定为成功（total_executed=0）。"""
        _, total, all_success = _run_production_snippet({})
        assert total == 0
        assert all_success is False

    @pytest.mark.parametrize("bad_status", ["FAILED", "ERROR", "TIMEOUT"])
    def test_any_abnormal_status_flips_to_false(self, bad_status):
        """任何异常状态都令本轮判定为失败。"""
        results = {"data_fetch": {"status": "SUCCESS"}, "training": {"status": bad_status}}
        _, _, all_success = _run_production_snippet(results)
        assert all_success is False
