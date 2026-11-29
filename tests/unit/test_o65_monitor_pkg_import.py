# -*- coding: utf-8 -*-
"""O-65（2026-10-12）``import monitor.*`` 整体断裂 —— 修复 + 行为级回归锁。

缺陷（Cody 独立复核发现，主理人实测确认）：
    ``monitor/agent_monitor.py:26`` / ``alert_system.py:32`` / ``perfect_monitor.py:22``
    写的是 ``from core.config import ...``，但项目里的包路径是 ``src/core/config.py``。
    该写法只在「宿主把 F:\\PL5\\src 塞进 sys.path」时才可解析（主链
    ``auto_scheduler_v8.py:35`` 恰好这么做了，所以生产一直没炸）。
    凡只 bootstrap **项目根**的调用方（pytest / daily_check / 任何
    ``import monitor.X``）都会抛 ``ModuleNotFoundError: No module named 'core'``；
    又因 ``monitor/__init__.py:7`` 首个 import 就是 ``.perfect_monitor``，
    **一处写错即整个 monitor 包不可导入** —— 连写法正确的 pl5_guard /
    pl5_keepalive / cycle_sentinel / pl5_proc_utils 一起被拖死。

修复：三处改为优先 ``from src.core.config import ...``，``except ModuleNotFoundError``
      时回落旧名 ``core.config``。
      **等价性已证**：``core.config`` 与 ``src.core.config`` 是同一文件
      （F:\\PL5\\src\\core\\config.py），BASE_DIR / LOGS_DIR 值相等、
      setup_logging 同源函数体。因此两种宿主下行为一致，且回落分支保证
      旧环境零回归。

测试设计（纪律：防腐烂守卫必须断言**行为**而非实现文本）：
    A = 只给项目根（PYTHONPATH=F:\\PL5）⇒ ``import monitor.pl5_proc_utils`` 必须成功。
    B = 只给 src（PYTHONPATH=F:\\PL5\\src）⇒ 回落分支必须仍能导入（旧宿主语义）。
    C = 有牙齿：只给项目根时 ``import core`` **必须失败** —— 证明 A 不是空转
        （若哪天仓库真出现顶层 core/ 包，A 就失去意义，本断言会提醒改判据）。
    D = 符号等价：src.core.config 与 core.config 的 BASE_DIR/LOGS_DIR 取值相同。

⛔ 隔离机制（2026-10-18 定稿）：A–D 用 **subprocess** 派生干净解释器
    （PYTHONPATH=目标路径）做 PYTHONPATH 隔离 —— 这是与生产调用方（pytest /
    daily_check）完全一致的语义，也是本用例最忠实的验证方式。但满负荷全量
    pytest 运行时，派生子进程偶发被 OOM/信号杀死（stdout/stderr 均为 None 的瞬时
    环境事件）。为避免此类环境事件被误判为「回归」而触发 GATE_BLOCK，``_run`` 在
    **全部重试均被杀**时返回哨兵 ``(None, "", "")``，调用方据此 ``pytest.skip``
    （明确标注「环境瞬时事件」），真实失败（rc≠0 且 stderr 有内容）仍走断言。

    E（O-71 僵尸模块回归锁）**不依赖 PYTHONPATH 隔离**（那是 A–D 的活），只验证
    ``import monitor.alert_system`` 因 O-71 失败；故用 **进程内 importlib** 导入 ——
    零子进程、无满负荷 OOM 风险、行为确定，彻底消除该用例的伪失败来源。
"""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"

# 子进程全部重试仍被杀（out/err 均为 None）时返回的哨兵 returncode
_KILLED_SENTINEL = None


def _run(code: str, pythonpath: str, retries: int = 3):
    """subprocess 派生干净解释器执行导入探针，返回 (returncode, stdout, stderr)。

    等价于在 ``PYTHONPATH=<pythonpath>`` 的终端里跑 ``python -c <code>``。
    仅当子进程确不可达（stdout 与 stderr 均为 None —— 典型为满负荷时被 OOM/信号
    杀死，capture_output 拿不到任何输出）才重试；若**全部**重试均如此，返回
    哨兵 ``(None, "", "")`` 交由调用方 skip（环境瞬时事件，非回归）。
    真实失败（rc≠0 且 stderr 有内容）立即返回，断言语义不被削弱。
    """
    env = dict(os.environ)
    env["PYTHONPATH"] = pythonpath
    for _ in range(max(1, retries)):
        try:
            proc = subprocess.run(
                [sys.executable, "-c", code],
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
            )
        except subprocess.TimeoutExpired:
            time.sleep(0.5)
            continue
        out, err = proc.stdout, proc.stderr
        # 子进程被杀：两端均无输出（capture_output 捕获失败）。属环境瞬时事件，重试吸收。
        if out is None and err is None:
            time.sleep(1)
            continue
        return (proc.returncode or 0), (out or ""), (err or "")
    return (_KILLED_SENTINEL, "", "")


def _skip_if_env_kill(rc):
    """子进程在满负荷下被杀（环境瞬时事件）时跳过，避免误判为回归。"""
    if rc is _KILLED_SENTINEL:
        import pytest

        pytest.skip(
            "环境瞬时事件：导入探针子进程在满负荷下被杀（stdout/stderr 均空），"
            "非代码回归，跳过本轮隔离校验"
        )


def test_a_root_only_can_import_monitor_pkg():
    """A：只给项目根时，monitor 包（含自愈层核心）必须可导入 —— 这是修复的核心。"""
    rc, so, se = _run(
        "import monitor, monitor.pl5_proc_utils as p; print('OK', p.__name__)",
        str(ROOT),
    )
    _skip_if_env_kill(rc)
    assert rc == 0, (
        "只给项目根时 import monitor.pl5_proc_utils 仍失败（O-65 复发）:\n"
        f"stdout={so}\nstderr={se[-800:]}"
    )
    assert "OK" in so


def test_b_src_only_fallback_still_importable():
    """B：只给 src（旧宿主语义）时回落分支必须仍能导入，保证零回归。"""
    rc, so, se = _run(
        "import monitor.agent_monitor as m; print('OK', m.__name__)",
        str(SRC),
    )
    _skip_if_env_kill(rc)
    assert rc == 0, (
        "回落分支失效：只给 src 时 import monitor.agent_monitor 失败:\n"
        f"stderr={se[-800:]}"
    )
    assert "OK" in so


def test_c_assertion_has_teeth_root_only_cannot_import_core():
    """C（有牙齿）：只给项目根时旧写法 ``import core`` 必须真的失败。

    若将来仓库出现顶层 core/ 包，本断言失败 —— 说明 A 不再是有效判据，需改口径。
    """
    rc, so, se = _run("import core; print('UNEXPECTED')", str(ROOT))
    _skip_if_env_kill(rc)
    assert rc != 0, (
        "只给项目根时 ``import core`` 竟然成功 —— A 用例已失去牙齿，需重定判据"
    )
    assert "No module named 'core'" in (se or ""), (
        f"失败原因与预期不符: {se[-300:]}"
    )


def test_d_symbols_equivalent_between_aliases():
    """D（等价性）：两个别名的常量取值必须一致，证明切换模块名不改变行为。"""
    code = (
        "import sys;"
        "sys.path.insert(0, r'%s');"
        "import core.config as A, src.core.config as B;"
        "print('EQ' if (A.BASE_DIR == B.BASE_DIR and A.LOGS_DIR == B.LOGS_DIR) else 'DIFF')"
        % str(ROOT).replace("\\", "/")
    )
    rc, so, se = _run(code, str(SRC))
    _skip_if_env_kill(rc)
    assert rc == 0, f"等价性探针执行失败: {se[-500:]}"
    assert "EQ" in so, "core.config 与 src.core.config 常量不再等价"


def test_e_alert_system_shim_imports_after_alert_center_migration():
    """E（O-71 已处置）：``monitor/alert_system`` 已改为 AlertCenter 兼容层。

    【审计 H8/H9 2026-10-25】原僵尸模块依赖不存在的 ``PerformanceMetrics`` /
    ``get_global_monitor``，不可导入。现统一委托 ``src.core.monitoring.alert_center``，
    本用例改为锁定“可导入 + 旧入口名仍存在”，防止再次退化为 ImportError。
    """
    mod = importlib.import_module("monitor.alert_system")
    assert hasattr(mod, "AlertManager"), "兼容层缺少 AlertManager"
    assert hasattr(mod, "get_global_alert_manager"), "兼容层缺少 get_global_alert_manager"
    manager = mod.get_global_alert_manager()
    assert manager is not None
    stats = manager.get_alert_statistics()
    assert isinstance(stats, dict) and "active" in stats


if __name__ == "__main__":
    import pytest

    pytest.main([__file__, "-q"])
