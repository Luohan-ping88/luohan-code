# -*- coding: utf-8 -*-
"""src/core/utils/atomic_io.py 单元测试。

该模块是 Run-Lock、状态文件、pkl 落盘的公共底座。历史事故：
`enhanced_predictor_v10.pkl` 反馈写回曾因 winerror==5 硬失败，
后把瞬态错误码从 {32} 扩到 {5,32,33} 才自愈。本用例锁定该行为不再退化。
"""

import json
import os
import pickle

import pytest

from src.core.utils import atomic_io as aio


# ---------------------------------------------------------------------------
# 辅助：模拟 Windows 瞬态持锁错误
# ---------------------------------------------------------------------------
class _FakeWinErr(OSError):
    """带 winerror 的 OSError。

    OSError.winerror 在 CPython 中是只读的 C 层描述符，无法直接赋值，
    因此用子类 property 覆盖，使 getattr(e, "winerror", None) 返回指定码。
    """

    def __init__(self, winerror, msg="fake lock"):
        super().__init__(msg)
        self._winerror = winerror

    @property
    def winerror(self):
        return self._winerror


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    """退避重试中的 sleep 置空，保证用例秒级完成。"""
    monkeypatch.setattr(aio.time, "sleep", lambda *_a, **_k: None)


# ---------------------------------------------------------------------------
# _atomic_replace
# ---------------------------------------------------------------------------
class TestAtomicReplace:
    def test_success_replaces_file(self, tmp_path, monkeypatch):
        tmp = tmp_path / "x.tmp"
        dst = tmp_path / "x.json"
        tmp.write_text("new", encoding="utf-8")
        calls = []
        monkeypatch.setattr(aio.os, "replace", lambda a, b: calls.append((a, b)) or os.rename(a, b))
        aio._atomic_replace(str(tmp), str(dst))
        assert dst.read_text(encoding="utf-8") == "new"
        assert not tmp.exists()

    def test_transient_winerror_is_retried_then_succeeds(self, tmp_path, monkeypatch):
        """winerror ∈ {5,32,33} 属瞬态持锁，应退避重试直至成功。"""
        tmp = tmp_path / "x.tmp"
        dst = tmp_path / "x.json"
        tmp.write_text("payload", encoding="utf-8")

        state = {"n": 0}

        def flaky_replace(a, b):
            state["n"] += 1
            if state["n"] <= 2:
                raise _FakeWinErr(5)
            os.rename(a, b)

        monkeypatch.setattr(aio.os, "replace", flaky_replace)
        aio._atomic_replace(str(tmp), str(dst))
        assert state["n"] == 3  # 两次失败 + 第三次成功
        assert dst.read_text(encoding="utf-8") == "payload"

    @pytest.mark.parametrize("code", [5, 32, 33])
    def test_all_declared_transient_codes_retry(self, tmp_path, monkeypatch, code):
        tmp = tmp_path / "t.tmp"
        dst = tmp_path / "t.out"
        tmp.write_text("v", encoding="utf-8")
        state = {"n": 0}

        def once_then_ok(a, b):
            state["n"] += 1
            if state["n"] == 1:
                raise _FakeWinErr(code)
            os.rename(a, b)

        monkeypatch.setattr(aio.os, "replace", once_then_ok)
        aio._atomic_replace(str(tmp), str(dst))
        assert state["n"] == 2 and dst.exists()

    def test_non_transient_winerror_raises_immediately(self, tmp_path, monkeypatch):
        """真实权限不足（如 winerror=13）必须立刻上抛，不得浪费重试。"""
        tmp = tmp_path / "x.tmp"
        dst = tmp_path / "x.out"
        tmp.write_text("v", encoding="utf-8")
        state = {"n": 0}

        def always_denied(a, b):
            state["n"] += 1
            raise _FakeWinErr(13)

        monkeypatch.setattr(aio.os, "replace", always_denied)
        with pytest.raises(OSError):
            aio._atomic_replace(str(tmp), str(dst))
        assert state["n"] == 1  # 立即上抛，未重试

    def test_plain_oserror_raises_immediately(self, tmp_path, monkeypatch):
        tmp = tmp_path / "x.tmp"
        dst = tmp_path / "x.out"
        tmp.write_text("v", encoding="utf-8")
        state = {"n": 0}

        def always_fail(a, b):
            state["n"] += 1
            raise OSError("boom")

        monkeypatch.setattr(aio.os, "replace", always_fail)
        with pytest.raises(OSError):
            aio._atomic_replace(str(tmp), str(dst))
        assert state["n"] == 1

    def test_retries_exhausted_cleans_tmp(self, tmp_path, monkeypatch):
        """重试耗尽必须清理临时文件，杜绝半截/残留。"""
        tmp = tmp_path / "x.tmp"
        dst = tmp_path / "x.out"
        tmp.write_text("v", encoding="utf-8")
        monkeypatch.setattr(aio.os, "replace", lambda a, b: (_ for _ in ()).throw(_FakeWinErr(5)))
        with pytest.raises(OSError):
            aio._atomic_replace(str(tmp), str(dst), max_retries=3)
        assert not tmp.exists(), "重试耗尽后临时文件必须被清理"

    def test_public_alias_points_to_impl(self):
        assert aio.atomic_replace is aio._atomic_replace

    def test_cleanup_failure_is_swallowed_and_original_error_raised(self, tmp_path, monkeypatch):
        """重试耗尽后若临时文件也删不掉，必须吞掉清理异常、保留原始错误上抛。

        这是为避免「清理失败」掩盖真正的「替换失败」，否则上层会误判为成功。
        """
        tmp = tmp_path / "x.tmp"
        dst = tmp_path / "x.out"
        tmp.write_text("v", encoding="utf-8")

        def always_locked(a, b):
            raise _FakeWinErr(5)

        monkeypatch.setattr(aio.os, "replace", always_locked)
        monkeypatch.setattr(aio.os.path, "exists", lambda p: True)
        monkeypatch.setattr(
            aio.os, "unlink", lambda p: (_ for _ in ()).throw(OSError("cannot unlink"))
        )

        with pytest.raises(OSError) as exc:
            aio._atomic_replace(str(tmp), str(dst), max_retries=2)
        # 上抛的是持锁错误（原始错误），而非清理时的 unlink 错误
        assert getattr(exc.value, "winerror", None) == 5


# ---------------------------------------------------------------------------
# atomic_write_text / json / pickle
# ---------------------------------------------------------------------------
class TestAtomicWrites:
    def test_write_text_content(self, tmp_path):
        p = tmp_path / "a.txt"
        aio.atomic_write_text(p, "hello 排列五")
        assert p.read_text(encoding="utf-8") == "hello 排列五"

    def test_write_text_creates_parent_dirs(self, tmp_path):
        p = tmp_path / "deep" / "nested" / "a.txt"
        aio.atomic_write_text(p, "v")
        assert p.exists() and p.read_text(encoding="utf-8") == "v"

    def test_no_tmp_file_left_behind(self, tmp_path):
        p = tmp_path / "a.txt"
        aio.atomic_write_text(p, "v")
        leftovers = [
            x.name for x in tmp_path.iterdir() if x.suffix == ".tmp" or x.name.endswith(".txt.tmp")
        ]
        assert leftovers == []

    def test_write_json_roundtrip(self, tmp_path):
        p = tmp_path / "s.json"
        payload = {"verdict": "NO_EDGE", "fdr": False, "zh": "通过"}
        aio.atomic_write_json(p, payload)
        assert json.loads(p.read_text(encoding="utf-8")) == payload

    def test_write_json_ensure_ascii_false(self, tmp_path):
        p = tmp_path / "s.json"
        aio.atomic_write_json(p, {"k": "中文"})
        assert "中文" in p.read_text(encoding="utf-8")

    def test_write_pickle_roundtrip(self, tmp_path):
        p = tmp_path / "m.pkl"
        obj = {"a": [1, 2, 3], "b": {"c": 1.5}}
        aio.atomic_write_pickle(p, obj)
        with open(p, "rb") as f:
            assert pickle.load(f) == obj

    def test_overwrite_existing_atomically(self, tmp_path):
        p = tmp_path / "a.txt"
        aio.atomic_write_text(p, "old")
        aio.atomic_write_text(p, "new")
        assert p.read_text(encoding="utf-8") == "new"

    def test_fsync_false_still_writes(self, tmp_path):
        p = tmp_path / "a.txt"
        aio.atomic_write_text(p, "v", fsync=False)
        assert p.read_text(encoding="utf-8") == "v"

    def test_write_failure_does_not_leave_target(self, tmp_path, monkeypatch):
        """写出阶段失败时不得留下半截终态文件。"""
        p = tmp_path / "a.txt"
        monkeypatch.setattr(
            aio.os, "fsync", lambda *_a, **_k: (_ for _ in ()).throw(OSError("disk"))
        )
        with pytest.raises(OSError):
            aio.atomic_write_text(p, "v")
        assert not p.exists()
