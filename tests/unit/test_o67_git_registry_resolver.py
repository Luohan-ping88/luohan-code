# -*- coding: utf-8 -*-
"""Git 注册表解析回归（bb6cb69，2026-12-26）。

bb6cb69 新增 `_resolve_git_from_registry()` 共 45 行解析逻辑（多 hive / 多候选
子路径 / 引号与空白剥离 / App Paths 默认值回退 / OSError 容错），但随提交新增的
测试只是把整个函数桩掉、验证调用点——解析逻辑本身零覆盖。

该函数是「计划任务宿主 PATH 不含 git.exe」时的唯一非硬编码兜底：解析错的表现是
Git 健康检查永久 rc=-2、日报恒报「修改 0 / 暂存 0 / 未跟踪 0」的假绿。
本文件用假 winreg 锁定真实解析分支（含非 C 盘带空格/引号的安装路径）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

import scripts.daily_check as dc

HKLM = "HKLM"
HKCU = "HKCU"
GIT_KEY = r"SOFTWARE\GitForWindows"
WOW_KEY = r"SOFTWARE\WOW6432Node\GitForWindows"
APP_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\git.exe"


class _KeyCtx:
    def __init__(self, values: dict):
        self.values = values

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeWinreg:
    """最小 winreg 替身：table = {(hive, subkey): {value_name: value}}。"""

    HKEY_LOCAL_MACHINE = HKLM
    HKEY_CURRENT_USER = HKCU

    def __init__(self, table: dict):
        self.table = table

    def OpenKey(self, hive, subkey):
        if (hive, subkey) not in self.table:
            raise OSError(2, "key not found")
        return _KeyCtx(self.table[(hive, subkey)])

    def QueryValueEx(self, key, name):
        if name not in key.values:
            raise OSError(2, f"value {name!r} not found")
        return key.values[name], 1


def _fake_windows(monkeypatch, table: dict) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winreg", _FakeWinreg(table))


def _touch_exe(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"MZ")
    return path


def _install_exe(install: Path, rel: str) -> Path:
    """与被测代码同样用字面 ``rel``（含反斜杠）拼路径：POSIX 上即带反斜杠的文件名。"""
    return _touch_exe(install / rel)


def test_non_windows_returns_none(monkeypatch):
    """非 Windows 平台必须直接返回 None，不得尝试 import winreg。"""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "modules", {k: v for k, v in sys.modules.items() if k != "winreg"})
    assert dc._resolve_git_from_registry() is None


def test_winreg_unavailable_returns_none(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winreg", None)  # import winreg -> ImportError
    assert dc._resolve_git_from_registry() is None


def test_hklm_install_path_prefers_cmd_over_bin(monkeypatch, tmp_path):
    install = tmp_path / "Program Files" / "Git"
    cmd_exe = _install_exe(install, r"cmd\git.exe")
    _install_exe(install, r"bin\git.exe")
    _fake_windows(monkeypatch, {(HKLM, GIT_KEY): {"InstallPath": str(install)}})

    assert dc._resolve_git_from_registry() == str(cmd_exe)


def test_quoted_path_with_spaces_falls_back_to_bin(monkeypatch, tmp_path):
    """注册表值常带引号/空白（非 C 盘带空格安装）：必须剥离后仍能解析到 bin。"""
    install = tmp_path / "D 盘" / "Git"
    bin_exe = _install_exe(install, r"bin\git.exe")
    _fake_windows(
        monkeypatch,
        {(HKLM, GIT_KEY): {"InstallPath": f'  "{install}"  '}},
    )

    assert dc._resolve_git_from_registry() == str(bin_exe)


@pytest.mark.parametrize("hive,key", [(HKLM, WOW_KEY), (HKCU, GIT_KEY)])
def test_falls_back_through_other_hives(monkeypatch, tmp_path, hive, key):
    """HKLM 缺失时依次尝试 WOW6432Node / HKCU，不得因首个键缺失就放弃。"""
    install = tmp_path / "Git"
    cmd_exe = _install_exe(install, r"cmd\git.exe")
    _fake_windows(monkeypatch, {(hive, key): {"InstallPath": str(install)}})

    assert dc._resolve_git_from_registry() == str(cmd_exe)


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_install_path_is_skipped(monkeypatch, tmp_path, blank):
    """空/纯空白 InstallPath 不得被当作当前目录去拼路径。"""
    install = tmp_path / "Git"
    cmd_exe = _install_exe(install, r"cmd\git.exe")
    _fake_windows(
        monkeypatch,
        {
            (HKLM, GIT_KEY): {"InstallPath": blank},
            (HKCU, GIT_KEY): {"InstallPath": str(install)},
        },
    )

    assert dc._resolve_git_from_registry() == str(cmd_exe)


def test_app_paths_default_value_is_last_resort(monkeypatch, tmp_path):
    """安装目录下找不到 exe 时，回退到 App Paths\\git.exe 的默认值（空值名）。"""
    install = tmp_path / "Git"  # 目录里没有 exe
    install.mkdir(parents=True)
    exe = _touch_exe(tmp_path / "PortableGit" / "git.exe")
    _fake_windows(
        monkeypatch,
        {
            (HKLM, GIT_KEY): {"InstallPath": str(install)},
            (HKCU, APP_KEY): {"": str(exe)},
        },
    )

    assert dc._resolve_git_from_registry() == str(exe)


def test_returns_none_when_no_candidate_exists(monkeypatch, tmp_path):
    install = tmp_path / "Git"
    install.mkdir(parents=True)
    _fake_windows(
        monkeypatch,
        {
            (HKLM, GIT_KEY): {"InstallPath": str(install)},
            (HKLM, APP_KEY): {"": str(tmp_path / "nope" / "git.exe")},
        },
    )

    assert dc._resolve_git_from_registry() is None


def test_which_result_short_circuits_registry(monkeypatch):
    """PATH 已能解析时必须直接返回，不得触碰注册表（避免无谓依赖与误覆盖）。"""
    monkeypatch.setattr("shutil.which", lambda *_a, **_k: "/usr/bin/git")

    def _must_not_call():
        raise AssertionError("registry resolver should not be consulted")

    monkeypatch.setattr(dc, "_resolve_git_from_registry", _must_not_call)

    assert dc._resolve_git() == "/usr/bin/git"
