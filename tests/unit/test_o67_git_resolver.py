# -*- coding: utf-8 -*-
"""O-67（2026-10-12）Git 健康检查在计划任务宿主环境恒失真 —— 路径解析兜底 + 回归锁。

缺陷（主理人实测定位）：
    `scripts/daily_check.py::check_git_health` 用 `["git", ...]` 调用子进程，
    但日循环主链由 **Windows 计划任务** 拉起，宿主进程 PATH **不含 git.exe**
    （本机 git 实为 WorkBuddy 内置 PortableGit，仅存在于交互式 shell 的 PATH）。
    于是三条命令恒返回 ``rc=-2``（run_cmd 的 ``FileNotFoundError`` 分支），
    modified/untracked/staged 恒为空列表，报告恒打印
        「状态: pass | 摘要: 修改: 0, 暂存: 0, 未跟踪: 0」
    而真实工作区当日有 45 个未入库条目 —— 即 O-66 留痕想暴露、但留痕本身
    也**每天都在发生**的失真（P2 留痕 3 条/天，根因从未被消除）。

修复：新增 `_resolve_git()`（which → 已知 PortableGit/标准安装位 → 回落 "git"），
      模块级 `GIT_EXE` 供三条命令复用。**判定逻辑一字未改**；解析失败时仍
      回落 "git" 并保留 O-66 的 P2 留痕，不弱化任何既有保护。

A/B 说明：
    A = 抹掉 PATH 后 `_resolve_git()` 仍返回**存在的文件**（有牙齿：若退回
        "git" 字面量则本断言失败）。
    B = 抹掉 PATH 后 `check_git_health()` **不再**产生 rc!=0 留痕，且能报出
        真实条目数（修复前必为 0/0/0）。
    C = 强制 `GIT_EXE="git"` + 抹掉 PATH ⇒ 必须**仍然**出现 3 条 rc=-2 留痕
        （防腐烂：兜底不得变成新的静默 fail-open）。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import scripts.daily_check as dc

ROOT = Path(__file__).resolve().parents[2]
O66_MARK = "执行失败"

# 一个不含 git 的最小 PATH，模拟计划任务宿主环境
_GITLESS_PATH = r"C:\Windows\System32;C:\Windows"


def _git_failure_findings(findings) -> list:
    return [f for f in findings if O66_MARK in getattr(f, "description", "")]


def test_a_resolver_survives_gitless_path(monkeypatch):
    """A：PATH 无 git 时解析器必须给出**可用的绝对路径**（不是 "git" 字面量）。"""
    monkeypatch.setenv("PATH", _GITLESS_PATH)
    resolved = dc._resolve_git()
    assert resolved != "git", "解析器退回字面量 'git'，O-67 未生效"
    assert Path(resolved).is_file(), f"解析出的路径不可执行: {resolved}"


_SUMMARY_RE = re.compile(r"修改:\s*(\d+),\s*暂存:\s*(\d+),\s*未跟踪:\s*(\d+)")


def _baseline_counts(git_exe: str) -> tuple:
    """正常 PATH 下用同一 git 直连取真值（modified, staged, untracked）。"""
    counts = []
    for args in (
        ["diff", "--name-only"],
        ["diff", "--cached", "--name-only"],
        ["ls-files", "--others", "--exclude-standard"],
    ):
        rc, stdout, _ = dc.run_cmd([git_exe] + args)
        assert rc == 0, f"基准 git 调用失败: {args} rc={rc}"
        counts.append(len([x for x in stdout.strip().split("\n") if x]))
    return tuple(counts)


def test_b_health_check_reports_real_state_under_gitless_path(monkeypatch):
    """B：抹掉 PATH 后健康检查必须与 git 直连真值**逐项一致**（不许恒 0/0/0 失真）。

    [O-131 2026-11-03] 原断言是「至少能读到 modified 或 untracked 之一」，隐含
    「工作树此刻非干净」这一外部假设。工作树干净时（实测本轮：`git diff` 空、
    `git ls-files --others` 0 条，`git status` 的 `` M`` 只是 stat 缓存）兜底正确
    返回 0/0/0 也被判红 ⇒ 过严假红，22:45 审计门 P3 因此 BLOCK。
    改为对照式断言：以「正常 PATH 下同一 git 的直连结果」为基准，兜底结果必须
    逐项相等。牙齿保留 —— 若兜底退回字面量 "git"（rc=-2）会先触发留痕断言，
    若兜底读到空而真值非空则本断言失败；且不再依赖仓库瞬时状态。
    """
    git_exe = dc._resolve_git()
    assert git_exe != "git" and Path(git_exe).is_file(), (
        "基准解析失败，无法建立对照真值: %s" % git_exe
    )
    baseline = _baseline_counts(git_exe)

    monkeypatch.setenv("PATH", _GITLESS_PATH)
    monkeypatch.setattr(dc, "GIT_EXE", dc._resolve_git())
    res = dc.check_git_health()

    assert not _git_failure_findings(res.findings), (
        "PATH 无 git 时应由 O-67 兜底成功，仍报执行失败: %s"
        % [f.description for f in _git_failure_findings(res.findings)]
    )
    m = _SUMMARY_RE.search(res.summary)
    assert m, f"摘要格式异常，无法解析计数: {res.summary}"
    got = tuple(int(x) for x in m.groups())
    assert got == baseline, (
        "O-67 兜底结果与 git 直连真值不一致（失真复发）: 兜底=%s 真值=%s summary=%s"
        % (got, baseline, res.summary)
    )


def test_resolver_uses_registry_install_path(monkeypatch, tmp_path):
    """注册表兜底：shutil.which 无结果时返回注册表解析出的 git.exe。"""
    fake_git = tmp_path / "git.exe"
    fake_git.write_bytes(b"")
    monkeypatch.setattr("shutil.which", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(dc, "_resolve_git_from_registry", lambda: str(fake_git))
    assert dc._resolve_git() == str(fake_git)


def test_c_fallback_still_surfaces_failure(monkeypatch):
    """C（防腐烂）：解析失败回落 "git" 时，O-66 的 P2 留痕必须仍然生效。"""
    monkeypatch.setenv("PATH", _GITLESS_PATH)
    monkeypatch.setattr(dc, "GIT_EXE", "git")
    res = dc.check_git_health()
    hits = _git_failure_findings(res.findings)
    assert len(hits) == 3, "回落路径下三条命令各应留 1 条，实测 %d" % len(hits)
    assert all("rc=-2" in f.description for f in hits), (
        "回落时应报 rc=-2（FileNotFoundError）: %s" % [f.description for f in hits]
    )


if __name__ == "__main__":
    pytest.main([__file__, "-q"])
