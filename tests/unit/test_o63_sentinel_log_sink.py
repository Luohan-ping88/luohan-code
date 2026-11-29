# -*- coding: utf-8 -*-
"""O-63（2026-10-11）cycle_sentinel 日志 sink 缺失 —— 修复 + 结构性回归锁。

缺陷实证：
    logs/cycle_sentinel.log 末行停在 **2026-10-04 12:44:06**，而 sentinel 每 5 分钟
    跑一次且**正在正常打日志**（证据：system.log 中 sentinel 独有文案
    "pipeline not running, but today's cycle already succeeded" 今天 06:14/06:19/
    06:24/06:29/06:34/06:39 每 5min 一条，有 427+15 条）。
    ⇒ 不是「sentinel 没在跑」，而是**日志 sink 错置**：文件 sink 从未生效，
    所有输出都落进了 system.log 且 logger 名显示为 `__main__`，无法与 guard 区分。

根因（已定位到行）：
    monitor/cycle_sentinel.py:83 的 logging.basicConfig() 是 **no-op** —— 该文件
    L47 已 `from src.core.utils.logger import get_logger`，而 logger.py:151 会给
    python root 装上 root_fh；basicConfig 一旦发现 root 已有 handler 就整体跳过，
    它声明的 FileHandler 根本没被创建。PL5 命名空间又是 propagate=False
    (logger.py:114) + 自带 handler，也不走 root。
    ⇒ 断流起点 2026-10-04 正是 O-32 批次把 get_logger 引入该文件的当天（回归引入点）。

修复：显式把 FileHandler 挂到 PL5 根日志器（get_logger 子 logger 均 propagate=True
    到它，logger.py:168），格式为 `[SENTINEL] ...` 便于与 guard 区分；
    且挂载**幂等**（防模块被多次执行时重复落盘）。级别/判定逻辑一字未动。

⚠️ 导入方式必须**复刻生产**：guard/sentinel 以 `python F:\\PL5\\monitor\\cycle_sentinel.py`
启动（脚本模式）。两种等价复刻：① `sys.path.insert(0, monitor/)` 后 `import cycle_sentinel`；
② `spec_from_file_location` 直接按文件路径加载。
**不要**用 `import monitor.cycle_sentinel` —— monitor/__init__.py → perfect_monitor.py:22
的 `from core.config import ...`（应为 src.core.config）会让包导入直接 ModuleNotFoundError
（该漂移已单独登记，与本修复无关）。

⚠️ 不要依赖 `subprocess(... cwd=ROOT)` 的隐式 sys.path[0]：psutil 在 import 时会
**移除** sys.path[0]，导致 cwd 不再参与解析。本文件全部显式 insert。
"""

from __future__ import annotations

import importlib.util
import logging
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MON = ROOT / "monitor"
BASELINE = ROOT / "backups" / "20261011_0645_cycle_sentinel.py"
SINK_NAME = "cycle_sentinel.log"


def _pl5_root(mod) -> logging.Logger:
    """按生产语义取 PL5 根日志器（脚本模式下 __name__=='__main__'，前缀恒为 PL5）。"""
    return logging.getLogger(mod.log.name.split(".")[0])


def _sink_handlers(mod) -> list[logging.FileHandler]:
    return [
        h
        for h in _pl5_root(mod).handlers
        if isinstance(h, logging.FileHandler)
        and Path(str(getattr(h, "baseFilename", ""))).name == SINK_NAME
    ]


@pytest.fixture
def restore_pl5_handlers():
    """本测试会给 PL5 根日志器挂 handler，结束后还原，避免污染同批次其他用例。

    [O-68 2026-10-12] 增设**入场即剥离**：同批次若有其它用例在**模块导入期**
    就执行了修复后的 cycle_sentinel（``tests/unit/test_restart_cap.py:31``
    ``import cycle_sentinel as cs``），PL5 根此时**已经**挂着 cycle_sentinel.log
    handler。原实现只在 setup 时原样快照，于是基线用例 ``test_b`` 看到别人挂的
    sink，误判「基线(修复前)竟然已挂 sink」而假失败（整文件单跑 4 passed、
    与 test_restart_cap 同批跑则 1 failed —— 典型的**用例隔离脆弱**，非生产缺陷）。

    修：setup 时先把已存在的 sink handler 摘下并记住，teardown 时按原样还原，
    使每条用例都在「PL5 根无 sink」的干净基线上判定。判定逻辑本身一字未改。
    """
    root = logging.getLogger("PL5")
    before = list(root.handlers)

    # 入场剥离：把别人预挂的 sink 摘下来（保持原有相对顺序）
    def _is_sink(h) -> bool:
        return (
            isinstance(h, logging.FileHandler)
            and Path(str(getattr(h, "baseFilename", ""))).name == SINK_NAME
        )

    preexisting = [h for h in before if _is_sink(h)]
    if preexisting:
        root.handlers = [h for h in before if not _is_sink(h)]

    yield

    # 还原到入场前状态（含别人预挂的 sink，按原顺序放回）
    root.handlers = before


def _load_fixed():
    """按生产路径模式加载修复后的 cycle_sentinel。"""
    for m in ("cycle_sentinel",):
        sys.modules.pop(m, None)
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(MON))
    return importlib.import_module("cycle_sentinel")


def _load_baseline():
    """按文件路径加载**修复前**的基线副本（不写入仓库外的任何临时文件）。"""
    spec = importlib.util.spec_from_file_location("_cs_baseline_o63", BASELINE)
    assert spec and spec.loader, "基线副本不可用: %s" % BASELINE
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # 只读执行：只建 logger/handler，不写业务数据
    return mod


def test_a_fixed_source_attaches_cycle_sentinel_sink(restore_pl5_handlers):
    """A（修复后）：PL5 根必须挂着指向 cycle_sentinel.log 的 FileHandler。"""
    if not (MON / "cycle_sentinel.py").is_file():
        pytest.skip("生产文件缺失")
    mod = _load_fixed()
    assert mod.log.name.startswith("PL5."), (
        "sentinel logger 未走 PL5 命名空间: %s" % mod.log.name
    )
    assert _sink_handlers(mod), (
        "PL5 根日志器未挂 %s handler（O-63 回归）：%s"
        % (SINK_NAME, [str(getattr(h, "baseFilename", h)) for h in _pl5_root(mod).handlers])
    )


def test_b_baseline_source_has_no_sink(restore_pl5_handlers):
    """B（修复前基线）：必须**没有** sink —— 证明 A 不是环境噪声，锁有牙。"""
    if not BASELINE.is_file():
        pytest.skip("基线副本缺失: %s" % BASELINE)
    mod = _load_baseline()
    assert not _sink_handlers(mod), (
        "基线(修复前)竟然已挂 %s —— 测试无法区分修复效果，锁失去判别力" % SINK_NAME
    )


def test_c_attach_is_idempotent(restore_pl5_handlers):
    """C：模块被重复执行（reload）时不得重复挂 handler。"""
    if not (MON / "cycle_sentinel.py").is_file():
        pytest.skip("生产文件缺失")
    mod = _load_fixed()
    n1 = len(_sink_handlers(mod))
    importlib.reload(mod)
    n2 = len(_sink_handlers(mod))
    assert n1 == 1 and n2 == 1, "sink 挂载数应为 1/1，实测 %d/%d" % (n1, n2)


def test_d_logger_structure_still_supports_the_fix_point(restore_pl5_handlers):
    """D（防腐烂）：断言 logger.py 的**行为结构**，而非源码文本（O-53 教训）。

    若将来 logger.py 改掉 PL5 前缀或传播方向，本修复的挂载点就会失效。
    """
    sys.path.insert(0, str(ROOT))
    from src.core.utils.logger import get_logger  # noqa: PLC0415

    lg = get_logger("probe_o63")
    root = logging.getLogger(lg.name.split(".")[0])
    assert lg.name.startswith("PL5."), "get_logger 命名空间前缀已变: %s" % lg.name
    assert lg.propagate is True, "子 logger 不再传播到 PL5 根"
    assert root.propagate is False, "PL5 根改为向 python root 传播，O-63 挂载点须复核"
