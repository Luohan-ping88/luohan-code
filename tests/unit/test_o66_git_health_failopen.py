# -*- coding: utf-8 -*-
"""O-66（2026-10-11）Git 健康检查静默 fail-open —— 修复 + 回归锁。

缺陷（Cody 独立复核发现，主理人实测确认）：
    scripts/daily_check.py 的 check_git_health() 里三条 git 命令都是
        `xxx = [...] if rc == 0 else []`
    命令失败时静默退化为空列表，报告照样打印
        「状态: pass | 摘要: 修改: 0, 暂存: 0, 未跟踪: 0」
    且与**真实工作区不一致**（当日工作区实际有未跟踪文件）也无法察觉。
    这是与 O-55 同族的「静默降级 => 不可观测」缺陷，发生在**审计链路**上，
    比降噪类更危险：审计项显示 pass 却什么都没检查。

修复：三条命令任一 rc != 0 时显式追加一条 P2 finding（含 rc 与排查建议）。
      判定逻辑本身未改 —— 命令成功时结果与旧版**逐字一致**。

A/B 说明：
    A = 真实仓库（git 可用）⇒ 不应出现 O-66 finding（等价旧版行为）。
    B = monkeypatch run_cmd 返回 (1, "", "") ⇒ 必须出现 3 条 O-66 finding。
    用 monkeypatch 而非「制造一个坏仓库」：后者需要切换 cwd 或污染工作区，
    违反「测试零生产写入」与「不改真实工作区」两条纪律。
"""

from __future__ import annotations

from pathlib import Path

import pytest

import scripts.daily_check as dc

ROOT = Path(__file__).resolve().parents[2]
O66_MARK = "执行失败"


def _git_failure_findings(findings) -> list:
    return [f for f in findings if O66_MARK in getattr(f, "description", "")]


def test_a_real_repo_no_git_failure_finding():
    """A：git 正常时不得出现 O-66 finding（与旧版行为等价，零回归）。"""
    res = dc.check_git_health()
    assert _git_failure_findings(res.findings) == [], (
        "真实仓库下 git 命令成功，却误报执行失败: %s"
        % [f.description for f in _git_failure_findings(res.findings)]
    )


def test_b_git_command_failure_is_surfaced(monkeypatch):
    """B：git 全部失败时必须留痕（修复的核心行为）。"""
    monkeypatch.setattr(dc, "run_cmd", lambda *a, **k: (1, "", ""))
    res = dc.check_git_health()
    hits = _git_failure_findings(res.findings)
    assert len(hits) == 3, "三条 git 命令各应留 1 条，实测 %d" % len(hits)
    assert all("rc=1" in f.description for f in hits), (
        "留痕须带 rc 供排查: %s" % [f.description for f in hits]
    )


def test_c_failure_does_not_mask_real_state(monkeypatch):
    """C（防腐烂）：失败留痕不得把 status 也降级成 pass 的伪装 —— 有 finding 即非 pass。

    若将来把 findings 换成一个吞掉内容的容器，或改回静默空列表，本断言即失败。
    """
    monkeypatch.setattr(dc, "run_cmd", lambda *a, **k: (1, "", ""))
    res = dc.check_git_health()
    assert _git_failure_findings(res.findings), "失败留痕被吞掉 —— fail-open 复发"
    assert len(res.findings) >= 3
