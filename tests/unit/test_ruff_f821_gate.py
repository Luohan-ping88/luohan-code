# -*- coding: utf-8 -*-
"""[O-131] ruff 门控回归锁：未定义名（F821）必须是阻塞级 P0。

事故（2026-11-04 02:03:27）：
    `send_report` 抛 `name 'datetime' is not defined` → 客户整轮收不到预测
    邮件 → DEP-GATE 连带阻断 6 个下游任务（signal_gate_sweep 等）。

根因链：
    commit 9c1ac7e 给报告拼接行补了 f 前缀 ⇒ f-string 内 `{datetime.now()}`
    首次真正求值 ⇒ 该文件从未 import datetime ⇒ NameError。

为什么 ruff 检出了却没拦住（本测试要钉死的点）：
    `scripts/daily_check.py::_severity_for_ruff_code` 把 F821 映射为 **P1**，
    而 `main()` 的返回码只由 P0 计数决定（`return 1 if p0 > 0 else 0`）。
    于是 ruff 每次全规则扫 `src/` 都能检出、却从不影响退出码 ⇒
    P3 阶段 rc=0 ⇒ 审计门 GATE_PASS ⇒ 带确定性崩溃的代码进生产。
    **「检出了但不阻塞」比「没检出」更危险**，因为它制造了"已受检"的假象。

本测试锁四件事：
  1. F821 必须是 P0；
  2. E9（语法错误）仍是 P0 —— 防提升时误伤原映射；
  3. 风格/机械类债（F401/F841/UP006/I001/SIM108）**不得**被升成 P0 ——
     它们有 100+ 存量，升上去会让 22:45 审计门每轮 GATE_BLOCK，等于焊死闸门；
  4. 真实扫描 `src/` 的 F821 存量为 0 —— 否则本次提升会立刻阻塞日循环。

只读：不写任何生产文件，不 import guard / keepalive。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

import scripts.daily_check as dc

ROOT = Path(__file__).resolve().parents[2]

# 这些是"风格/机械"类，必须保持不阻塞（存量上百，升 P0 会焊死闸门）
_NON_BLOCKING_LINT = ["F401", "F811", "F841", "UP006", "I001", "SIM108", "RUF012"]


def test_f821_is_blocking_p0():
    """F821（未定义名）必须映射为 P0 —— 它是确定性运行时 NameError。"""
    assert dc._severity_for_ruff_code("F821") == dc.SEVERITY_P0, (
        "F821 未映射为 P0：main() 的返回码只由 P0 计数决定，"
        "映射到其它级别会导致「检出了但不阻塞」，O-131 事故即由此漏网"
    )


def test_syntax_error_still_p0():
    """E9（语法错误，阻断编译）必须保持 P0。"""
    assert dc._severity_for_ruff_code("E901") == dc.SEVERITY_P0
    assert dc._severity_for_ruff_code("E999") == dc.SEVERITY_P0


@pytest.mark.parametrize("code", _NON_BLOCKING_LINT)
def test_style_debt_not_promoted_to_p0(code):
    """风格/机械类债不得被升成 P0（否则审计门每轮 GATE_BLOCK）。"""
    sev = dc._severity_for_ruff_code(code)
    assert sev != dc.SEVERITY_P0, (
        f"{code} 被映射为 P0（{sev}）：该类存量上百，会让 22:45 审计门每轮阻塞"
    )


def test_p0_is_the_only_blocking_severity():
    """钉死「只有 P0 阻塞」这一契约 —— 映射调整必须同步此处。"""
    src = (ROOT / "scripts" / "daily_check.py").read_text(encoding="utf-8")
    assert "return 1 if p0 > 0 else 0" in src, (
        "main() 的返回码判定已变更：若阻塞级别不再只由 P0 决定，"
        "本测试与 _severity_for_ruff_code 的口径必须同步复核"
    )


def test_src_tree_has_zero_f821():
    """src/ 下 F821 存量必须为 0 —— 否则本次提升会让审计门立刻阻塞。"""
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "ruff", "check", "src/",
             "--select", "F821", "--output-format=concise"],
            cwd=str(ROOT), capture_output=True, text=True, timeout=180,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:
        pytest.skip(f"ruff 不可用，跳过存量扫描: {e}")

    out = (proc.stdout or "") + (proc.stderr or "")
    if "All checks passed" in out:
        return
    hits = [ln for ln in out.splitlines() if "F821" in ln]
    assert not hits, (
        "src/ 存在未定义名（F821），这些是确定性 NameError，必须先修复：\n"
        + "\n".join(hits[:10])
    )
