r"""计划任务口径一致性锁（2026-10-14 修复配套，防复发）。

两类事故均已在 2026-10-14 修复，本文件把它们的**判据**钉死，避免"改了时间忘改参数 /
只改一半时间表"再次静默复发：

(A) **参数口径**：`scripts/create_scheduled_tasks.ps1` 的每个 `Argument` 必须
    (a) 用 `--wake-only`（纯唤醒占位），或
    (b) 用 `--task <choices 内合法值>`（真实执行），或
    (c) 调 `scripts\ensure_cycle_launch.py`（周期启动幂等兜底，复用 guard 全部护栏）。
    ⛔ 2026-11-14 起**禁止**计划任务直连 `pl5_daily.py schedule --once`：该形态绕过
    22:45 审计门 / 重启配额 / 内存下限 / 双拉锁，正是 `PL5_DailyCycle` 长期只能
    `Disabled + 267011` 的根因；改为幂等兜底后任务才敢置 Ready。
    事故实证：9 个唤醒任务曾写成 `--task <config 任务名>`（incremental_train /
    deep_strategy_optimization / pre_sale_prediction …），而 `--task` 的 choices
    只有 fetch/evaluate/optimize/train/send_report ⇒ 每次触发 argparse SystemExit(2)，
    计划任务历史长期"失败"噪声，真故障被淹没。
    另：**禁止** `--manual-task`（会绕过"本周期已完成即跳过"的续跑语义 ⇒ 白天重复
    触发训练/优化，历史 OOM/假死诱因）。

(B) **时间表一致**：`create_scheduled_tasks.ps1`（任务表真源）的时刻集合必须与
    `setup_auto_wake.bat` / `setup_wake_timers.bat`（运维显示表）逐项一致。
    事故实证：时间表整体平移（22:xx → 23:xx）时只改了前两行，其余 12 行仍是旧时刻，
    运维据显示表排障会得到错误结论。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PS1 = REPO / "scripts" / "create_scheduled_tasks.ps1"
BAT_AUTO_WAKE = REPO / "scripts" / "setup_auto_wake.bat"
BAT_WAKE_TIMERS = REPO / "scripts" / "setup_wake_timers.bat"
SCHEDULER_SRC = REPO / "src" / "app" / "auto_scheduler_v8.py"


def _task_choices() -> list[str]:
    """从生产源码 AST 现取 `--task` 的 choices（不硬编码，实现一变锁自动跟随）。"""
    tree = ast.parse(SCHEDULER_SRC.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr == "add_argument"):
            continue
        if not node.args or not isinstance(node.args[0], ast.Constant):
            continue
        if node.args[0].value != "--task":
            continue
        for kw in node.keywords:
            if kw.arg == "choices" and isinstance(kw.value, ast.List):
                return [e.value for e in kw.value.elts if isinstance(e, ast.Constant)]
    raise AssertionError("未能在 auto_scheduler_v8 中定位 --task 的 choices（回归锁已腐烂）")


def _has_flag(flag: str) -> bool:
    """生产源码里是否存在该 CLI 开关。"""
    tree = ast.parse(SCHEDULER_SRC.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr == "add_argument"):
            continue
        if node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == flag:
            return True
    return False


def _ps1_arguments() -> list[str]:
    text = PS1.read_text(encoding="utf-8")
    return re.findall(r'Argument\s*=\s*"([^"]+)"', text)


def _ps1_times() -> list[str]:
    text = PS1.read_text(encoding="utf-8")
    # 【2026-10-25 触发架构迁移】Description 括号内不再恒为纯时刻：
    #   "(23:16, 唯一执行器)" / "(23:01; 实际执行由 PL5_DailyCycle 统一负责)"
    # ⇒ 正则放宽为「括号内以时刻开头」，时刻后允许补充说明（旧纯时刻格式仍匹配）。
    return re.findall(r'Description\s*=\s*"PL5[^"]*?\((\d{2}:\d{2})[^"]*\)"', text)


@pytest.mark.unit
def test_ps1_task_arguments_match_cli_choices():
    """(A) 每个计划任务的参数要么是 --wake-only，要么 --task 落在 choices 内，
    要么是幂等兜底入口 `scripts\\ensure_cycle_launch.py`。

    【2026-10-25 触发架构迁移（P0-2 收敛落地）】PL5_DailyCycle 成为唯一执行器
    （`pl5_daily.py schedule --once`，23:16），原 4 个 `--task <任务名>` 触发器
    降级为 `--wake-only` 纯唤醒占位。

    【2026-11-14 第三次收敛】上一条的"唯一执行器"形态本身有问题：计划任务直连
    `pl5_daily.py` 会绕过 22:45 审计门/配额/内存/双拉锁，所以那个任务只能挂
    Disabled。现改为 23:20 调 `scripts/ensure_cycle_launch.py`（幂等兜底，复用
    `guard._maybe_restart` 六道护栏）。本锁相应：白名单加入兜底入口，
    **直连 pl5_daily 改为显式失败**（比原来的"必须带 --once"更严，不再放行任何直连）。
    `--task <choices>` 校验与 `--manual-task` 禁令**原样保留**（原事故面不变）。
    """
    choices = _task_choices()
    assert _has_flag("--wake-only"), "--wake-only 开关缺失（PS1 的唤醒任务将无参数可用）"
    args = _ps1_arguments()
    assert args, "未提取到任何计划任务参数（回归锁已腐烂）"

    for arg in args:
        if "--wake-only" in arg:
            continue
        m = re.search(r"--task\s+(\S+)", arg)
        if m:
            assert m.group(1) in choices, (
                f"计划任务参数 `{arg}` 的 --task 值 `{m.group(1)}` 不在 CLI choices {choices} 内 "
                f"⇒ 每次触发都会 argparse SystemExit(2)（静默失败噪声）"
            )
            continue
        if "ensure_cycle_launch.py" in arg:
            # 2026-11-14 唯一合法兜底入口：内部只调 guard._maybe_restart，护栏一条不少。
            continue
        if re.search(r"pl5_daily\.py\s+schedule\b", arg):
            raise AssertionError(
                f"计划任务参数 `{arg}` 直连 pl5_daily.py：会绕过 22:45 审计门 / 重启配额 / "
                "内存下限 / 双拉锁（2026-11-14 起唯一合法入口是 `scripts\\ensure_cycle_launch.py`，"
                "由它复用 guard._maybe_restart 的全部护栏）"
            )
        assert "--manual-task" not in arg, (
            f"计划任务参数 `{arg}` 使用了 --manual-task：会绕过「本周期已完成即跳过」的续跑语义，"
            "白天重复触发训练/优化（历史 OOM/假死诱因）"
        )
        raise AssertionError(f"计划任务参数 `{arg}` 既非 --wake-only 也无合法 --task 值")


@pytest.mark.unit
def test_wake_tables_share_same_times():
    """(B) 三处时间表逐项一致：PS1（任务表真源）== 两个 .bat 显示表。"""
    ps1 = _ps1_times()
    assert len(ps1) >= 10, f"PS1 任务表解析异常，仅取到 {len(ps1)} 个时刻"

    auto_wake = re.findall(r"^\s*echo\s+(\d{2}:\d{2})", BAT_AUTO_WAKE.read_text(
        encoding="utf-8", errors="replace"), re.M)
    wake_timers = re.findall(r"^\s*echo\s+-\s*(\d{2}:\d{2})", BAT_WAKE_TIMERS.read_text(
        encoding="utf-8", errors="replace"), re.M)

    assert set(auto_wake) == set(ps1), (
        f"setup_auto_wake.bat 显示表与任务表不一致："
        f"仅 bat 有 {sorted(set(auto_wake) - set(ps1))}；仅 ps1 有 {sorted(set(ps1) - set(auto_wake))}"
    )
    assert set(wake_timers) == set(ps1), (
        f"setup_wake_timers.bat 显示表与任务表不一致："
        f"仅 bat 有 {sorted(set(wake_timers) - set(ps1))}；仅 ps1 有 {sorted(set(ps1) - set(wake_timers))}"
    )
