"""计划任务兜底入口的决策顺序回归测试（tests/unit/test_ensure_cycle_launch.py）。

只测纯函数 ``_decide()``，不触发任何启动、不读写生产状态。
背景（2026-11-14）：``PL5_DailyCycle`` 从「Disabled + 267011」改为 23:20 调用
``scripts/ensure_cycle_launch.py``，其安全性完全依赖决策优先级：
**已在跑 > 本周期已完成 > 审计门持锁 > 才允许交 guard 护栏裁决**。
顺序一旦被改错（例如先判审计门再判「已在跑」），就会在审计门持锁期间主链已在跑时
误报 defer，或在周期已完成时反复尝试启动。本测试把顺序钉死。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import ensure_cycle_launch as ecl  # noqa: E402


def _snap(pid=None, done=False, lock=False):
    return {
        "now": "2026-11-14T23:20:00",
        "pipeline_pid": pid,
        "cycle_done": done,
        "audit_lock": lock,
        "restart_used": 0,
        "restart_cap": 6,
        "restart_key": "2026-11-14",
    }


class TestDecide:

    def test_running_pipeline_short_circuits(self):
        assert ecl._decide(_snap(pid=17272))[0] == "already_running"

    def test_running_beats_cycle_done_and_lock(self):
        """已在跑优先级最高：不得因其它信号改变结论（否则会重复启动）。"""
        action, _ = ecl._decide(_snap(pid=17272, done=True, lock=True))
        assert action == "already_running"

    def test_cycle_done_skips(self):
        assert ecl._decide(_snap(done=True))[0] == "cycle_done"

    def test_done_beats_audit_lock(self):
        """周期已完成时，审计门持锁也不应报 defer（done 是更强的事实）。"""
        assert ecl._decide(_snap(done=True, lock=True))[0] == "cycle_done"

    def test_audit_lock_defers(self):
        action, reason = ecl._decide(_snap(lock=True))
        assert action == "defer_audit"
        assert "审计门" in reason

    def test_missing_pipeline_and_undone_goes_to_guard(self):
        """只有「缺失 + 未完成 + 无锁」才交给 guard 的六道护栏，绝不自行拉起。"""
        action, _ = ecl._decide(_snap())
        assert action == "launch"

    def test_real_process_is_never_launched_directly(self):
        """静态锁：脚本自身不得直接 Popen pl5_daily.py（必须复用 guard 启动路径）。"""
        src = (ROOT / "scripts" / "ensure_cycle_launch.py").read_text(encoding="utf-8-sig")
        assert "Popen" not in src
        assert "pl5_daily.py" not in src.replace("``pl5_daily.py schedule --once``", "")
        assert "_maybe_restart" in src
