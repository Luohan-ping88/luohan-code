"""O-81 回归锁：自愈层新鲜度检测器的「假阳性 / 假阴性 / 误导提示」三处缺陷。

背景（`scripts/_recheck_selfheal_freshness.py`，2026-10-15 修复）：

* **假阳性**：原依赖集把 `monitor/pl5_proc_utils.py` **无条件**并给全部三个常驻
  进程。但 keepalive 的真实依赖是 `pl5_keepalive.py` / `prevent_sleep.py` /
  `src/core/utils/logger.py`，对 `pl5_proc_utils` 引用数实测 **0/0** ⇒ 只要有人
  回写 proc_utils（如 md5 nudge），keepalive 就被天天误判「陈旧」。
* **假阴性（更危险）**：原 `_monitor_mtimes()` 只 `glob("monitor/*.py")`，`src/`
  下的 `src/core/utils/logger.py` 永远进不了采集范围 ⇒ 改了它会被误判「新鲜」。
* **误导提示**：原处置提示无条件打印「唯一破局=外部重启 guard」，即使陈旧方是
  keepalive ⇒ 会诱导运维对一个**健康且新鲜**的 guard 执行红线动作。

纪律（对齐既有教训）：
* 断言**行为**（返回码 + 输出文本），不断言实现文本 —— 避免 helper 化后假失败。
* C4 是最高优先验收项：新版输出中**不得**出现「外部重启 guard」字样（断言式，
  而非人眼核对）。
* C5 是防腐烂守卫：显式依赖表 PROC_DEPS 若漏登记会静默漏报，故用 AST 自检。
"""
import io
import sys
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def _load():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "freshness_mod", _ROOT / "scripts" / "_recheck_selfheal_freshness.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MOD = _load()

KEEPALIVE_BORN = datetime(2026, 10, 8, 14, 18, 7)
GUARD_BORN = datetime(2026, 10, 14, 12, 34, 5)

# 与生产实测一致的基准 mtime（除 proc_utils 外均早于两个进程的 born）
BASE_MTIMES = {
    "monitor/pl5_keepalive.py": datetime(2026, 8, 23, 17, 8, 25),
    "monitor/prevent_sleep.py": datetime(2026, 10, 4, 18, 33, 8),
    "src/core/utils/logger.py": datetime(2026, 9, 23, 10, 6, 35),
    "monitor/pl5_guard.py": datetime(2026, 10, 11, 6, 44, 31),
    "monitor/pl5_proc_utils.py": datetime(2026, 10, 14, 12, 31, 48),
    "monitor/cycle_sentinel.py": datetime(2026, 10, 11, 6, 44, 31),
    "monitor/__init__.py": datetime(2026, 9, 22, 10, 18, 53),
}


def _run(monkeypatch, procs, mtimes):
    """以受控输入调用 main()，返回 (退出码, 输出文本)。"""
    monkeypatch.setattr(MOD, "_selfheal_procs", lambda: procs)
    monkeypatch.setattr(MOD, "_source_mtimes", lambda: dict(mtimes))
    monkeypatch.setattr(MOD, "_latest_cycle_log", lambda: None)  # 跳过 defer 段
    buf = io.StringIO()
    old = sys.stdout
    sys.stdout = buf
    try:
        rc = MOD.main([])
    finally:
        sys.stdout = old
    return rc, buf.getvalue()


def test_c1_keepalive_not_stale_when_only_proc_utils_newer(monkeypatch):
    """C1【消除假阳性】proc_utils 晚于 keepalive 启动，但它并不依赖 proc_utils ⇒ 判新鲜。

    修复前：旧依赖集无条件并 proc_utils ⇒ 误判「陈旧」（本轮实况，exit=2）。
    """
    rc, out = _run(
        monkeypatch,
        [("pl5_keepalive.py", 4848, KEEPALIVE_BORN)],
        BASE_MTIMES,
    )
    assert rc == 0, out
    assert "新鲜" in out
    assert "陈旧" not in out


def test_c2_prevent_sleep_newer_must_be_detected(monkeypatch):
    """C2【消除假阴性】改了 prevent_sleep.py（keepalive 真实依赖）⇒ 必须判陈旧。

    修复前：旧依赖集不含 prevent_sleep.py ⇒ 静默漏报（把真陈旧当新鲜）。
    """
    mt = dict(BASE_MTIMES)
    mt["monitor/prevent_sleep.py"] = datetime(2026, 10, 15, 7, 0, 0)  # 晚于 born
    rc, out = _run(
        monkeypatch,
        [("pl5_keepalive.py", 4848, KEEPALIVE_BORN)],
        mt,
    )
    assert rc == 2, out
    assert "陈旧" in out


def test_c2b_logger_newer_must_be_detected(monkeypatch):
    """C2b【消除跨目录假阴性】src/core/utils/logger.py 晚于 born ⇒ 必须判陈旧。

    修复前：`_monitor_mtimes()` 只 glob monitor/*.py，src/ 是盲区 ⇒ 必然漏报。
    """
    mt = dict(BASE_MTIMES)
    mt["src/core/utils/logger.py"] = datetime(2026, 10, 15, 7, 0, 0)
    rc, out = _run(
        monkeypatch,
        [("pl5_keepalive.py", 4848, KEEPALIVE_BORN)],
        mt,
    )
    assert rc == 2, out
    assert "陈旧" in out


def test_c3_guard_still_detected(monkeypatch):
    """C3【不退化】guard 自身源码变更仍须检出陈旧（原能力保留）。"""
    mt = dict(BASE_MTIMES)
    mt["monitor/pl5_guard.py"] = datetime(2026, 10, 15, 7, 0, 0)  # 晚于 guard born
    rc, out = _run(
        monkeypatch,
        [("pl5_guard.py", 9988, GUARD_BORN)],
        mt,
    )
    assert rc == 2, out
    assert "陈旧" in out
    # guard 真的陈旧时，红线提示**应该**出现
    assert "外部重启 guard" in out


def test_c4_keepalive_stale_must_not_suggest_restarting_guard(monkeypatch):
    """C4【最高优先】陈旧方是 keepalive、guard 新鲜 ⇒ 输出不得诱导重启 guard。

    修复前：无条件打印「唯一破局=外部重启 guard」，而 guard 实测新鲜 ⇒ 会诱导
    运维对一个健康进程执行红线动作。
    """
    mt = dict(BASE_MTIMES)
    mt["monitor/prevent_sleep.py"] = datetime(2026, 10, 15, 7, 0, 0)
    rc, out = _run(
        monkeypatch,
        [
            ("pl5_guard.py", 9988, GUARD_BORN),
            ("pl5_keepalive.py", 4848, KEEPALIVE_BORN),
        ],
        mt,
    )
    assert rc == 2, out
    assert "外部重启 guard" not in out, "不得诱导对健康的 guard 执行红线动作"
    assert "不是 guard" in out


def test_c5_deps_coverage_selfcheck_clean():
    """C5【防腐烂】PROC_DEPS 覆盖自检：当前源码不得存在未登记的本地依赖缺口。

    显式白名单若漏登记会**静默漏报**（降噪不得以漏报为代价），故用 AST 自检守住。
    """
    gaps = MOD._check_deps_coverage()
    assert gaps == [], "PROC_DEPS 存在覆盖缺口（会静默漏报）: %s" % gaps
