"""approve_correction CLI（方案A 人工批准入口）只读路径回归。

覆盖 --list / --show 两个只读子命令（不落盘、不批准）；
写路径（--id 批准 / --revoke 撤销）由 test_deviation_trajectory_c0plus.py 的
apply_suggestion / 预测器回拉单测覆盖，此处不重复触发真实写盘。

注（2026-10-17 修复）：原实现用 subprocess 拉起 CLI，满负荷全量 pytest 运行时
系统提交内存（commit）被模型加载类用例挤占，新解释器进程常因提交配额不足被
操作系统杀死（stdout/stderr 返回 None），导致本用例在巡检中误判失败。改为
进程内直接调用 CLI 的 main() 并重定向 stdout，消除子进程派生，既保留行为级
断言又规避内存压力下子进程不可达的伪失败。
"""
import contextlib
import importlib.util
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
CLI = ROOT / "scripts" / "approve_correction.py"


def _load_cli():
    """从文件加载 CLI 模块（不污染宿主 sys.modules 命名空间）。"""
    spec = importlib.util.spec_from_file_location("_approve_correction_cli_ut", str(CLI))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_cli(flag: str):
    """进程内执行 CLI 子命令，返回 (returncode, captured_stdout)。"""
    mod = _load_cli()
    saved_argv = sys.argv
    sys.argv = [str(CLI), flag]
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rc = mod.main()
        return rc, buf.getvalue()
    finally:
        sys.argv = saved_argv


def test_cli_list_and_show_readonly_rc0():
    for flag in ("--list", "--show"):
        rc, out = _run_cli(flag)
        assert rc == 0, f"{flag} rc={rc}\n{out}"
        assert out.strip(), f"{flag} 应有输出"


def test_cli_revoke_requires_full_args():
    rc, out = _run_cli("--revoke")
    assert rc == 1
    assert "--position" in out
