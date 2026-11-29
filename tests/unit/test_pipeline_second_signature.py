"""B2-1.3 回归锁：find_pipeline_pid 第二签名（`-m src.app.auto_scheduler_v8`）。

背景（2026-10-25）：watchdog.ps1:155（历史自愈路径）与运维手工/部署脚本以裸
`python -m src.app.auto_scheduler_v8` 直接拉起完整 pipeline；该形态 cmdline 没有
`pl5_daily.py`，旧单签名 find_pipeline_pid 看不见 ⇒ guard/sentinel 判
「pipeline 缺失」重复拉链（P0-2 双拉残余面）。

匹配纪律（B2 方案一 1.3 原文）：精确相邻 token 对（禁子串，防误杀
scripts/xxx_auto_scheduler_v8_probe.py 等同前缀诊断脚本）+ 任务/诊断模式 token
排除 + 工作区判定。--task 型进程若被误判为 pipeline，guard 会拒拉 ⇒ 周期丢失
（方向相反的误杀更危险），故排除表与命中表同等重要。

全部用假进程对象 + monkeypatch psutil.process_iter，零生产进程、零生产写入。
"""
import sys
from pathlib import Path

import pytest

MONITOR_DIR = Path(__file__).resolve().parents[2] / "monitor"
if str(MONITOR_DIR) not in sys.path:
    sys.path.insert(0, str(MONITOR_DIR))

import pl5_proc_utils as pu  # noqa: E402


class _FakeProc:
    """psutil.Process 的最小替身：只提供 _cl_tokens/_is_our_workspace 所需面。"""

    def __init__(self, pid, name, cmdline, cwd="f:/pl5"):
        self.pid = pid
        self.info = {"pid": pid, "name": name, "cmdline": cmdline}
        self._cwd = cwd

    def cwd(self):
        return self._cwd


def _patch_iter(monkeypatch, procs):
    monkeypatch.setattr(pu.psutil, "process_iter", lambda *_a, **_k: iter(procs))


PY = r"F:\PL5\venv\Scripts\python.exe"


# ── 命中表 ────────────────────────────────────────────────────────────
def test_module_form_hits_second_signature(monkeypatch):
    """验收原文：构造 `-m src.app.auto_scheduler_v8` 进程签名 → find_pipeline_pid() 命中。"""
    procs = [_FakeProc(4100, "python.exe", [PY, "-m", "src.app.auto_scheduler_v8"])]
    _patch_iter(monkeypatch, procs)
    assert pu.find_pipeline_pid() == 4100


def test_run_once_counts_as_pipeline(monkeypatch):
    """--run-once 走 run_full_pipeline，是完整 pipeline，必须命中（否则 guard 会重复拉链）。"""
    procs = [_FakeProc(4101, "python.exe", [PY, "-m", "src.app.auto_scheduler_v8", "--run-once"])]
    _patch_iter(monkeypatch, procs)
    assert pu.find_pipeline_pid() == 4101


def test_first_signature_still_works(monkeypatch):
    """第一签名（pl5_daily.py + schedule）回归：改造后不得失效。"""
    procs = [_FakeProc(4105, "python.exe", [PY, "pl5_daily.py", "schedule", "--once"])]
    _patch_iter(monkeypatch, procs)
    assert pu.find_pipeline_pid() == 4105


# ── 排除表（误杀方向：误判为 pipeline ⇒ guard 拒拉 ⇒ 周期丢失）────────
@pytest.mark.parametrize(
    "extra",
    [
        ["--task", "send_report"],
        ["--task", "fetch"],
        ["--manual-task", "incremental_train"],
        ["--wake-only"],
        ["--status"],
        ["--monitor"],
        ["--setup-task"],
    ],
)
def test_task_and_diagnostic_modes_excluded(monkeypatch, extra):
    procs = [_FakeProc(4102, "python.exe", [PY, "-m", "src.app.auto_scheduler_v8", *extra])]
    _patch_iter(monkeypatch, procs)
    assert pu.find_pipeline_pid() is None, (
        f"任务/诊断模式 {extra} 被误判为 pipeline（guard 将拒拉 ⇒ 周期丢失）"
    )


# ── 禁子串（验收原文：scripts/xxx_auto_scheduler_v8_probe.py 不命中）──
def test_probe_script_substring_not_matched(monkeypatch):
    procs = [_FakeProc(4103, "python.exe", [PY, "scripts/xxx_auto_scheduler_v8_probe.py"])]
    _patch_iter(monkeypatch, procs)
    assert pu.find_pipeline_pid() is None


def test_module_probe_form_not_matched(monkeypatch):
    """`-m scripts.xxx_auto_scheduler_v8_probe` 是诊断脚本形态，不得命中第二签名。"""
    procs = [_FakeProc(4104, "python.exe", [PY, "-m", "scripts.xxx_auto_scheduler_v8_probe"])]
    _patch_iter(monkeypatch, procs)
    assert pu.find_pipeline_pid() is None


# ── 第一签名旧纪律回归 ────────────────────────────────────────────────
def test_pl5_daily_without_schedule_still_rejected(monkeypatch):
    """pl5_daily.py 不带 schedule token 仍不得命中（require_schedule 语义不变）。"""
    procs = [_FakeProc(4106, "python.exe", [PY, "pl5_daily.py", "--once"])]
    _patch_iter(monkeypatch, procs)
    assert pu.find_pipeline_pid() is None


def test_foreign_workspace_module_form_rejected(monkeypatch):
    """异工作区（E:\\pailiewu-01）同签名进程不得命中（workspace 判定不变）。"""
    procs = [
        _FakeProc(
            4107,
            "python.exe",
            [r"E:\pailiewu-01\venv\Scripts\python.exe", "-m", "src.app.auto_scheduler_v8"],
            cwd="e:/pailiewu-01",
        )
    ]
    _patch_iter(monkeypatch, procs)
    assert pu.find_pipeline_pid() is None


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
