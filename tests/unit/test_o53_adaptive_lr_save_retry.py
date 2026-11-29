"""O-53 回归锁：AdaptiveLR 状态保存在 WinError 2 并发场景下必须重试而非放弃。

背景（首见 2026-10-09 复检）：
    src/core/adaptive/adaptive_lr.py::_save_state 的退避重试判据只认
    `winerror == 32`（文件被占用）。并发双保存时，先完成 os.replace 的一方让
    .tmp 消失，后到的一方 os.replace 抛 **WinError 2**（文件不存在），旧判据
    不重试 -> 该次保存被静默放弃（fail-open，丢一次状态增量）。

修复：判据扩为 `winerror in (2, 32)`。本文件锁定该行为。

安全：所有用例把 `_STATE_PATH` 重定向到 tmp，**绝不写生产状态文件**；
      会话级 fixture 校验生产文件 md5 前后一致。
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "F:/PL5")

from src.core.adaptive import adaptive_lr as al

PROD_STATE = Path("F:/PL5/models/adaptive_lr_state.json")
BACKUP = Path("F:/PL5/backups/20261009_0645_adaptive_lr.py")


@pytest.fixture(scope="module", autouse=True)
def _no_prod_write():
    """护栏：生产状态文件在本测试前后必须逐字节一致。"""
    before = hashlib.md5(PROD_STATE.read_bytes()).hexdigest() if PROD_STATE.exists() else None
    yield
    after = hashlib.md5(PROD_STATE.read_bytes()).hexdigest() if PROD_STATE.exists() else None
    assert before == after, "测试污染了生产 adaptive_lr_state.json"


def _make_obj(tmp_path: Path):
    """构造 AdaptiveLRController 并把保存目标重定向到 tmp。"""
    obj = al.AdaptiveLRController.__new__(al.AdaptiveLRController)
    obj.history = []
    obj._best = {"lr": 0.001}
    return obj, tmp_path / "adaptive_lr_state.json"


def test_normal_save_succeeds(tmp_path, monkeypatch):
    """正常路径：无异常时原子写成功且内容正确。"""
    obj, target = _make_obj(tmp_path)
    monkeypatch.setattr(al, "_STATE_PATH", target)
    obj._save_state()
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["best"] == {"lr": 0.001}


def test_winerror2_is_retried_then_succeeds(tmp_path, monkeypatch):
    """核心修复：首次 os.replace 抛 WinError 2 -> 必须重试并最终保存成功。"""
    obj, target = _make_obj(tmp_path)
    monkeypatch.setattr(al, "_STATE_PATH", target)

    calls = {"n": 0}
    real_replace = os.replace

    def flaky_replace(src, dst, *a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:  # 模拟并发方已 replace 掉 .tmp
            err = OSError(2, "系统找不到指定的文件。", src)
            err.winerror = 2  # Windows 下层抛出的异常才带此属性
            raise err
        return real_replace(src, dst, *a, **kw)

    monkeypatch.setattr(al.os, "replace", flaky_replace)
    obj._save_state()

    assert calls["n"] >= 2, "WinError 2 未触发重试（修复失效）"
    assert target.exists(), "WinError 2 场景下保存最终失败"


def test_winerror32_still_retried(tmp_path, monkeypatch):
    """不回归：WinError 32 仍走退避重试并最终成功。"""
    obj, target = _make_obj(tmp_path)
    monkeypatch.setattr(al, "_STATE_PATH", target)

    import time as _time

    calls = {"n": 0}
    real_replace = os.replace

    def busy_replace(src, dst, *a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            err = OSError(32, "另一程序正在使用此文件", src)
            err.winerror = 32
            raise err
        return real_replace(src, dst, *a, **kw)

    monkeypatch.setattr(al.os, "replace", busy_replace)
    # 退避 sleep 在函数内 `import time as _t`，拿到的是同一个 time 模块对象
    monkeypatch.setattr(_time, "sleep", lambda *_a: None)
    obj._save_state()

    assert calls["n"] >= 2
    assert target.exists()


def test_source_predicate_includes_winerror2():
    """防腐烂守卫：瞬态判据必须覆盖 WinError 2 / 32 / 5。

    [O-57 2026-10-10 口径升级] 判据实现已从内联元组 `winerror in (2, 32)` 下沉为
    模块级 helper `_is_transient_win_lock`（需同时覆盖新增的 WinError 5）。
    原「源码文本含 (2, 32)」的断言与实现形式耦合，helper 化即假失败 —— 守卫口径
    升级为**行为级**（对该三个 errno 必须判 True），既防腐烂也不锁死实现形式。
    """
    is_transient = getattr(al, "_is_transient_win_lock", None)
    assert is_transient is not None, "瞬态判据 helper 缺失（O-57 重构被回退）"

    def mk(winerror):
        err = OSError("boom")
        err.winerror = winerror
        return err

    assert is_transient(mk(2)) is True, "生产源码 WinError 2 判据被回退"
    assert is_transient(mk(32)) is True, "WinError 32 判据被回退"
    assert is_transient(mk(5)) is True, "WinError 5 判据被回退（O-57 回归）"
    if BACKUP.exists():  # A/B 对照：证明旧版确实只含 32
        old = BACKUP.read_text(encoding="utf-8")
        assert "winerror\", None) == 32" in old, "备份基线不符预期（A/B 失效）"
