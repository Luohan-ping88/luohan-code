"""隔离回归测试：内存安全并行度 env 的「单一真源」改造。

背景（2026-09-01 事故）：pl5_launcher.py / pl5_guard.py / cycle_sentinel.py
各自内联一份 SAFE_ENV 硬编码。launcher 于 2026-08-20 从 1 线程升到 4 线程时，
另外两份未同步 -> 自愈路径（guard/sentinel 拉起）的周期仍是单线程，显著更慢，
有次日 22:00 前跑不完、按周期归属铁律被 kill 作废的风险。

修复：抽到 monitor/pl5_proc_utils.build_safe_env()，三处调用方统一取用，
并新增内存感知降级（已用内存 >= HIGH_MEM_USED_PCT 时降回保守线程数）。

本测试全部在隔离环境跑，不启动任何进程、不触碰生产文件。
"""

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MONITOR = ROOT / "monitor"
if str(MONITOR) not in sys.path:
    sys.path.insert(0, str(MONITOR))

import pl5_proc_utils as pu  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """确保测试不受宿主环境残留的开关影响。"""
    for key in pu.FAST_MODE_FLAGS + (pu.NUM_THREADS_ENV,) + pu.THREAD_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _low_mem(monkeypatch):
    monkeypatch.setattr(pu, "_mem_used_pct", lambda: 10.0)


def _high_mem(monkeypatch):
    monkeypatch.setattr(pu, "_mem_used_pct", lambda: 95.0)


# --- resolve_num_threads -------------------------------------------------


def test_default_threads_when_memory_plenty(monkeypatch):
    """内存充裕且无覆盖 -> 默认 4 线程（生产提速档）。"""
    _low_mem(monkeypatch)
    assert pu.resolve_num_threads() == "4"


def test_degrade_to_conservative_when_memory_high(monkeypatch):
    """内存吃紧 -> 自动降级为 1 线程，防 OOM 优于提速。"""
    _high_mem(monkeypatch)
    assert pu.resolve_num_threads() == str(pu.CONSERVATIVE_NUM_THREADS)


def test_override_wins_over_memory_degradation(monkeypatch):
    """运维显式覆盖优先于内存感知降级（显式意图永远最大）。"""
    _high_mem(monkeypatch)
    monkeypatch.setenv(pu.NUM_THREADS_ENV, "3")
    assert pu.resolve_num_threads() == "3"


@pytest.mark.parametrize("bad", ["0", "-1", "abc", "", "  ", "4.5"])
def test_invalid_override_ignored(monkeypatch, bad):
    """非法覆盖值不得污染 env：回退到自动判定。"""
    _low_mem(monkeypatch)
    monkeypatch.setenv(pu.NUM_THREADS_ENV, bad)
    assert pu.resolve_num_threads() == str(pu.DEFAULT_NUM_THREADS)


def test_mem_probe_failure_falls_back_to_default(monkeypatch):
    """psutil 取内存失败时不应崩，回退默认线程数。"""
    monkeypatch.setattr(pu, "_mem_used_pct", lambda: None)
    assert pu.resolve_num_threads() == str(pu.DEFAULT_NUM_THREADS)


# --- build_safe_env ------------------------------------------------------


def test_all_thread_keys_consistent(monkeypatch):
    """5 个线程环境变量必须取同一个值，避免 lib 之间自相矛盾。"""
    _low_mem(monkeypatch)
    env = pu.build_safe_env()
    vals = {env[k] for k in pu.THREAD_ENV_KEYS}
    assert vals == {str(pu.DEFAULT_NUM_THREADS)}


def test_fast_mode_flags_stripped(monkeypatch):
    """生产模式铁律：任何快速/跳过开关都不得传染给子进程。"""
    _low_mem(monkeypatch)
    for flag in pu.FAST_MODE_FLAGS:
        monkeypatch.setenv(flag, "1")
    env = pu.build_safe_env()
    for flag in pu.FAST_MODE_FLAGS:
        assert flag not in env


def test_base_env_not_mutated(monkeypatch):
    """build_safe_env 不得就地改 os.environ（否则污染调用进程自身）。"""
    _low_mem(monkeypatch)
    monkeypatch.setenv("PL5_FAST", "1")
    pu.build_safe_env()
    assert os.environ.get("PL5_FAST") == "1"
    assert "OMP_NUM_THREADS" not in os.environ


def test_custom_base_respected(monkeypatch):
    """传入 base 时以其为准，且同样应用线程/开关规则。

    [2026-10-29 放宽 PATH 断言，控制流零变更] ``build_safe_env`` 现在会在末尾
    调用 ``_prepend_base_python_to_path``：本仓库 ``venv\\Scripts\\python.exe``
    没有自带 ``python312.dll``，加载器阶段只能靠 PATH 解析到基座目录（缺失即
     0xC0000135）。因此 ``base`` 的 PATH **不再逐字返回**，而是被**前置**了基座
    目录；本用例的原意（「base 为准、不泄漏 os.environ」）改为「base 的 PATH 项
    一个不少、顺序不变、只在前面多了派生出来的基座目录」。
    详见 tests/unit/test_base_python_path_injection.py。
    """
    _high_mem(monkeypatch)
    env = pu.build_safe_env(base={"PATH": "x", "PL5_FAST": "1"})
    parts = [p for p in str(env["PATH"]).split(os.pathsep) if p.strip()]
    derived = pu.base_python_dirs()
    # base 的项保留且仍在原位（尾部），只前置了派生目录
    assert parts[-1] == "x"
    assert len(parts) == len(derived) + 1
    assert "PL5_FAST" not in env
    assert env["OMP_NUM_THREADS"] == str(pu.CONSERVATIVE_NUM_THREADS)


def test_threshold_boundary_is_inclusive(monkeypatch):
    """阈值语义：已用内存 >= 80% 才降级（与巡检内存门 85% 区分开）。"""
    monkeypatch.setattr(pu, "_mem_used_pct", lambda: pu.HIGH_MEM_USED_PCT)
    assert pu.resolve_num_threads() == str(pu.CONSERVATIVE_NUM_THREADS)
    monkeypatch.setattr(pu, "_mem_used_pct", lambda: pu.HIGH_MEM_USED_PCT - 0.1)
    assert pu.resolve_num_threads() == str(pu.DEFAULT_NUM_THREADS)


# --- 调用方接线：不允许再出现内联副本 ----------------------------------


@pytest.mark.parametrize(
    "rel",
    ["pl5_launcher.py", "monitor/pl5_guard.py", "monitor/cycle_sentinel.py"],
)
def test_entrypoints_use_single_source_of_truth(rel):
    """三个启动入口必须调用 build_safe_env()，且不得再有内联 SAFE_ENV。"""
    text = (ROOT / rel).read_text(encoding="utf-8")
    assert "build_safe_env" in text, f"{rel} 未接单一真源"
    assert "env=SAFE_ENV" not in text, f"{rel} 仍在使用内联 SAFE_ENV"
    assert "SAFE_ENV = dict(os.environ)" not in text, f"{rel} 仍内联构造 SAFE_ENV"
