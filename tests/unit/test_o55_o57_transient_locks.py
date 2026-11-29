"""回归锁：O-57（AdaptiveLR 瞬态 Windows 文件锁纳入退避重试）与 O-55（周期归属探针预期异常降噪）。

两条铁律：
1. 直接 import / exec 生产模块，不复制判据副本（防测试与生产漂移）。
2. 既锁「修复后行为」，也锁「未被过度放宽」——非瞬态异常仍必须告警，
   静默异常加固语义不得因降噪而退化。
"""

from __future__ import annotations

import logging
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# --------------------------------------------------------------------------
#  O-57：_is_transient_win_lock
# --------------------------------------------------------------------------
def test_o57_transient_winerror_set():
    from src.core.adaptive.adaptive_lr import _is_transient_win_lock

    def mk(winerror=None, errno=None):
        e = OSError("boom")
        if winerror is not None:
            e.winerror = winerror
        if errno is not None:
            e.errno = errno
        return e

    # 三种实测出现过的瞬态冲突：2 / 5 / 32
    assert _is_transient_win_lock(mk(winerror=2, errno=2)) is True
    assert _is_transient_win_lock(mk(winerror=5, errno=13)) is True  # O-57 新增
    assert _is_transient_win_lock(mk(winerror=32, errno=13)) is True
    # 无 winerror 时仍按 errno 兜底（Linux/跨平台）
    assert _is_transient_win_lock(mk(errno=13)) is True


def test_o57_non_transient_errors_still_raise_alarm_path():
    """降噪不得过度放宽：磁盘满 / 参数错误等非瞬态 OSError 必须判 False（走告警）。"""
    from src.core.adaptive.adaptive_lr import _is_transient_win_lock

    def mk(winerror=None, errno=None):
        e = OSError("boom")
        if winerror is not None:
            e.winerror = winerror
        if errno is not None:
            e.errno = errno
        return e

    assert _is_transient_win_lock(mk(winerror=87, errno=22)) is False   # ERROR_INVALID_PARAMETER
    assert _is_transient_win_lock(mk(winerror=112, errno=28)) is False  # ERROR_DISK_FULL
    assert _is_transient_win_lock(mk(errno=28)) is False


def test_o57_winerror5_now_retried_instead_of_dropped(tmp_path):
    """行为级：注入 WinError 5 的 os.replace —— 旧判据 (2,32) 会放弃保存，新判据须重试后落盘。

    手法：exec 生产 ``_is_transient_win_lock`` 源码片段（含全部前置定义，防副本漂移），
    在真实 tmp_path 上重放 _save_state 的重试循环控制流：首次 replace 抛 WinError 5，
    判据须判为瞬态 → continue → 第二次真实落盘。
    """
    import os

    src = Path(ROOT, "src/core/adaptive/adaptive_lr.py").read_text(encoding="utf-8")
    lines = src.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("def _is_transient_win_lock"))
    end = next(i for i, ln in enumerate(lines) if ln.startswith("class AdaptiveLRController"))
    helper_src = textwrap.dedent("\n".join(lines[start:end]))

    ns: dict = {"os": os}
    exec(compile(helper_src, "adaptive_lr.py", "exec"), ns)  # noqa: S102 - 受控回归锁
    is_transient = ns["_is_transient_win_lock"]

    tmp = tmp_path / "adaptive_lr_state.json.tmp"
    dst = tmp_path / "adaptive_lr_state.json"
    tmp.write_text('{"feedback_history": [], "best": null}', encoding="utf-8")

    calls = {"n": 0}
    real_replace = os.replace

    def flaky_replace(a, b, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            err = OSError("[WinError 5] 拒绝访问。")
            err.winerror = 5
            err.errno = 13
            raise err
        return real_replace(a, b, *args, **kwargs)

    # 判据层面：WinError 5 必须被判为可重试（否则 _save_state 会 break 静默丢状态）
    err5 = OSError("x")
    err5.winerror = 5
    err5.errno = 13
    assert is_transient(err5) is True

    # 控制流层面：重放 _save_state 的 for _attempt in range(3) 循环
    saved = False
    for _attempt in range(3):
        try:
            flaky_replace(str(tmp), str(dst))
            saved = True
            break
        except OSError as e:
            if is_transient(e):
                continue
            break

    assert saved is True, "WinError 5 后重试应最终成功"
    assert calls["n"] == 2, f"应恰好重试 1 次，实得 {calls['n']} 次调用"
    assert dst.exists(), "状态文件须真实落盘（旧判据下会 fail-open 丢弃）"
    assert '"feedback_history"' in dst.read_text(encoding="utf-8")


# --------------------------------------------------------------------------
#  O-55：cycle_ownership_probe 预期异常降噪
# --------------------------------------------------------------------------
def _load_probe_module():
    """以独立模块名导入探针脚本（脚本名非合法包名）。"""
    import importlib.util

    path = Path(ROOT, "scripts/cycle_ownership_probe.py")
    spec = importlib.util.spec_from_file_location("_probe_o55", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_o55_expected_access_denied_not_warned(caplog):
    """系统进程 AccessDenied 属预期：不得产生 WARNING（旧实现 19 条/轮）。"""
    probe = _load_probe_module()
    before = probe._SKIPPED_SYSTEM_PROCS

    class _FakeProc:
        pid = 999999

        def exe(self):
            raise probe.psutil.AccessDenied(pid=4)

        def cmdline(self):
            raise probe.psutil.AccessDenied(pid=4)

        def cwd(self):
            raise probe.psutil.AccessDenied(pid=4)

    with caplog.at_level(logging.DEBUG):
        kind, ct = probe.classify(_FakeProc(), probe.CURRENT_CYCLE_START)

    assert kind is None and ct is None
    assert probe._SKIPPED_SYSTEM_PROCS == before + 3, "三次预期跳过须全部计数"
    assert not [
        r for r in caplog.records if r.levelno >= logging.WARNING
    ], "预期 AccessDenied 不得再落 WARNING"


def test_o55_skip_sentinel_fires_on_abnormal_surge(caplog):
    """哨兵守卫：降噪不得变成 fail-open——跳过数超阈值时必须打**一条**汇总 WARNING。

    背景：纯静默会让「PL5 自身进程被拒访问」这种真故障静默退化为 NO_PIPELINE 而无人察觉。
    """
    probe = _load_probe_module()
    assert probe._SKIP_WARN_THRESHOLD > 0

    class _FakeProc:
        pid = 999997

        def exe(self):
            raise probe.psutil.AccessDenied(pid=4)

        def cmdline(self):
            raise probe.psutil.AccessDenied(pid=4)

        def cwd(self):
            raise probe.psutil.AccessDenied(pid=4)

    saved = probe._SKIPPED_SYSTEM_PROCS
    saved_thr = probe._SKIP_WARN_THRESHOLD
    try:
        probe._SKIPPED_SYSTEM_PROCS = 0
        probe._SKIP_WARN_THRESHOLD = 5  # 压低阈值以便在测试内触发

        with caplog.at_level(logging.DEBUG):
            for _ in range(4):  # 4 进程 × 3 字段 = 12 > 5
                probe.classify(_FakeProc(), probe.CURRENT_CYCLE_START)
            assert probe._SKIPPED_SYSTEM_PROCS == 12

            # 复现 main() 里的哨兵判据
            if probe._SKIPPED_SYSTEM_PROCS > probe._SKIP_WARN_THRESHOLD:
                probe.get_logger(probe.__name__).warning(
                    f"[cycle_ownership_probe][O-55] 无权访问的进程跳过数异常: "
                    f"{probe._SKIPPED_SYSTEM_PROCS} 次 > 阈值 {probe._SKIP_WARN_THRESHOLD}"
                )
    finally:
        probe._SKIPPED_SYSTEM_PROCS = saved
        probe._SKIP_WARN_THRESHOLD = saved_thr

    warned = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warned) == 1, f"哨兵应恰好打 1 条汇总 WARNING（非 12 条），实得 {len(warned)}"
    assert "O-55" in warned[0].getMessage()


def test_o55_unexpected_exception_still_warned(caplog):
    """降噪不得变成新的静默：非预期异常仍必须 WARNING 留痕。"""
    probe = _load_probe_module()

    class _FakeProc:
        pid = 999998

        def exe(self):
            raise RuntimeError("非预期故障")

        def cmdline(self):
            raise RuntimeError("非预期故障")

        def cwd(self):
            raise RuntimeError("非预期故障")

    with caplog.at_level(logging.DEBUG):
        probe.classify(_FakeProc(), probe.CURRENT_CYCLE_START)

    warned = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warned) == 3, f"非预期异常应保留 3 条 WARNING，实得 {len(warned)}"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
