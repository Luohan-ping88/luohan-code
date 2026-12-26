"""回归锁：O-84（静默 except 留痕）与 O-85（资源自适应阈值下界钳制）。

**O-84**（2026-10-16 复检）
    `src/app/analyze_and_send.py::_send_report_deadline_hm` 与
    `scripts/pre_deploy_smoke.py` 的编码降级分支原为 `except Exception: pass`。
    两者分别位于**邮件链路**（O-74 事故域）与**部署闸门**（改动后必跑），
    静默吞异常会掩盖配置错误/环境异常。本轮只补留痕，**控制流与回退值不变**。

**O-85**（2026-10-16 复检）
    `ResourceManager._auto_adjust_thresholds` 原实现只有上界 `min(cap, avg + 2σ)`，
    无下界 ⇒ 资源占用长期恒定时阈值被棘轮压到与占用相等。主链实证
    （daily_cycle_run_PROD_20261015.log:174498）`磁盘: 3.4% (阈值: 3.4%)`、
    CPU 由 80.0 压到 24.8 ⇒ `check_resources()` 恒 False、无谓降级限流。
    修复 = 下界钳制到**构造默认基线**（80/80/90），不是新拍的门限数值。

守卫性质：断言**行为**（回退值不变 / 阈值不低于基线 / 异常路径必留痕），
不依赖实现文本；另有一条 AST 接线断言防空转（常量加了却没接进计算式）。
"""
from __future__ import annotations

import ast
import logging
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.utils import resource_manager as rm  # noqa: E402

ANALYZE = ROOT / "src" / "app" / "analyze_and_send.py"
SMOKE = ROOT / "scripts" / "pre_deploy_smoke.py"


# ────────────────────────── 公共工具 ──────────────────────────


def _extract_fn_src(path: Path, name: str) -> str:
    """用 AST 抽出生产源码中的单个函数（含其 import 前置），避免 import 整模块副作用。"""
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            seg = ast.get_source_segment(src, node)
            assert seg, f"无法抽取源码片段: {name}"
            return seg
    raise AssertionError(f"未在 {path.name} 中找到函数 {name}")


def _new_mgr() -> rm.ResourceManager:
    """构造一个只带阈值/历史字段的实例（不触发 psutil 采样）。"""
    mgr = rm.ResourceManager.__new__(rm.ResourceManager)
    mgr.cpu_threshold = 80.0
    mgr.memory_threshold = 80.0
    mgr.disk_threshold = 90.0
    mgr.resource_history = []
    return mgr


def _feed(mgr, cpu: float, mem: float, disk: float, n: int = 20) -> None:
    mgr.resource_history = [
        {"cpu": {"percent": cpu}, "memory": {"percent": mem}, "disk": {"percent": disk}}
        for _ in range(n)
    ]


# ────────────────────────── O-85：下界钳制 ──────────────────────────


def test_o85_constant_disk_occupancy_cannot_ratchet_below_baseline():
    """磁盘恒定 3.4%（历史事故场景）⇒ 阈值不得被压到 3.4。"""
    mgr = _new_mgr()
    _feed(mgr, 25.0, 78.0, 3.4)
    mgr._auto_adjust_thresholds()
    assert mgr.disk_threshold >= rm.ADAPTIVE_MIN_DISK_THRESHOLD, (
        f"磁盘阈值被棘轮到 {mgr.disk_threshold:.2f}，"
        f"低于设计基线 {rm.ADAPTIVE_MIN_DISK_THRESHOLD}"
    )


def test_o85_low_cpu_occupancy_cannot_ratchet_below_baseline():
    """CPU 长期 25%（历史把阈值压到 24.8）⇒ 阈值不得低于基线 80。"""
    mgr = _new_mgr()
    _feed(mgr, 25.0, 78.0, 3.4)
    mgr._auto_adjust_thresholds()
    assert mgr.cpu_threshold >= rm.ADAPTIVE_MIN_CPU_THRESHOLD, (
        f"CPU 阈值被棘轮到 {mgr.cpu_threshold:.2f}"
    )


def test_o85_memory_threshold_never_below_baseline():
    """内存低占用场景同样不得把阈值压到基线以下。"""
    mgr = _new_mgr()
    _feed(mgr, 10.0, 20.0, 5.0)
    mgr._auto_adjust_thresholds()
    assert mgr.memory_threshold >= rm.ADAPTIVE_MIN_MEMORY_THRESHOLD


def test_o85_high_load_still_tightens_and_respects_cap():
    """高负载时自适应仍生效（不被下界锁死），且不超过上界 90。"""
    mgr = _new_mgr()
    _feed(mgr, 95.0, 95.0, 95.0)
    mgr._auto_adjust_thresholds()
    assert 80.0 <= mgr.cpu_threshold <= 90.0
    assert mgr.cpu_threshold >= rm.ADAPTIVE_MIN_CPU_THRESHOLD


def test_o85_floor_constants_are_wired_into_the_formula():
    """防空转守卫：常量必须真的出现在 `_auto_adjust_thresholds` 的计算式里。"""
    src = (ROOT / "src" / "core" / "utils" / "resource_manager.py").read_text(encoding="utf-8")
    fn = _extract_fn_src(Path(ROOT / "src/core/utils/resource_manager.py"), "_auto_adjust_thresholds")
    for const in (
        "ADAPTIVE_MIN_CPU_THRESHOLD",
        "ADAPTIVE_MIN_MEMORY_THRESHOLD",
        "ADAPTIVE_MIN_DISK_THRESHOLD",
    ):
        assert const in fn, f"{const} 已在模块定义但未接入计算式（修复空转）"
    assert "src" in src  # 占位：确保读取成功


# ────────────────────────── O-84：留痕 ──────────────────────────


def test_o84_deadline_fallback_keeps_default_value():
    """回退值必须保持 (21, 16)，修复不得改变控制流语义。"""
    ns: dict = {
        "__name__": "test_o84_probe",
        "__file__": str(ROOT / "__missing_root__" / "src" / "app" / "analyze_and_send.py"),
    }
    exec(compile(_extract_fn_src(ANALYZE, "_send_report_deadline_hm"), "<o84>", "exec"), ns)
    got = ns["_send_report_deadline_hm"]()
    assert got == (21, 16), f"回退值被改变: {got}"


def test_o84_deadline_failure_emits_warning(caplog: pytest.LogCaptureFixture):
    """异常路径（此处配置文件不存在 ⇒ FileNotFoundError）必须留下 [O-84] 告警。"""
    ns: dict = {
        "__name__": "test_o84_probe",
        # 指向不存在的仓库根 ⇒ 读取 scheduler_config_v8.json 抛 OSError（收窄后的类型）
        "__file__": str(ROOT / "__missing_root__" / "src" / "app" / "analyze_and_send.py"),
    }
    exec(compile(_extract_fn_src(ANALYZE, "_send_report_deadline_hm"), "<o84>", "exec"), ns)
    fn = ns["_send_report_deadline_hm"]
    with caplog.at_level(logging.WARNING):
        fn()
    msgs = [r.getMessage() for r in caplog.records]
    assert any("[O-84]" in m for m in msgs), f"异常路径未留痕，实际记录: {msgs}"


def test_o84_smoke_reconfigure_branch_is_not_silent_pass():
    """部署闸门脚本的编码降级分支不得是纯 `pass`（防腐烂 · 结构守卫）。"""
    src = SMOKE.read_text(encoding="utf-8")
    tree = ast.parse(src)
    checked = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try):
            continue
        seg = ast.get_source_segment(src, node) or ""
        # 精确定位到 _stream.reconfigure(...) 那一层 try；内层 fail-safe try 的
        # 告警文案里也含 "reconfigure" 字样，须排除（否则误判为纯 pass）
        if "_stream.reconfigure(" not in seg:
            continue
        checked += 1
        for h in node.handlers:
            assert not (len(h.body) == 1 and isinstance(h.body[0], ast.Pass)), (
                "reconfigure 的 except 分支退回了纯 pass（留痕被移除）"
            )
    assert checked >= 1, "未在 pre_deploy_smoke.py 中找到 reconfigure 的 try/except"
