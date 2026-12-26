"""O-57 回归锁：日志文件 handler 必须「延迟打开」且「构造失败不致命」。

背景（实证，2026-11-08）：
  ``src/core/utils/logger.py`` 模块底部有 ``logger = get_logger("main")``，它在
  **import 期**执行 → ``_get_root_logger()`` → 两处 ``SafeRotatingFileHandler``
  构造 → **立刻打开** ``F:\\PL5\\logs\\system.log``。两条致命路径：

    ① 并行 worker 重新 import：joblib/loky 派生的 worker 进程重新 import 本模块，
       ``tests/conftest.py`` 的 O-8 隔离只作用于父进程（conftest 里的
       ``SYSTEM_LOG`` 常量重定向本来就只能影响**此后新建**的 handler，对 worker
       重新 import 后的路径无能为力；那是 2026-11-08 之前的死代码，已修正但仍是
       辅助手段），worker 侧拿到真实生产路径。实测异常链：
       ``_RemoteTraceback: logger.py:330 → _get_root_logger():164 →
       SafeRotatingFileHandler('F:\\PL5\\logs\\system.log') →
       PermissionError [Errno 13]`` ⇒ ``BrokenProcessPool``。
    ② 生产瞬时独占：轮转 rename 竞争 / 杀软扫描 / 第二个调度实例 ⇒
       **任何模块的 import 都会崩**（``get_logger(...)`` 在几乎每个模块的模块级被调用）。

修复：两处构造都加 ``delay=True``（构造零 IO，``FileHandler.emit`` 内部 try/except
包住 ``_open``，失败只走 ``handleError`` 不抛出，``self.stream`` 保持 None ⇒
下次 emit 自动重试），并各外包一层 ``except (OSError, PermissionError)`` 降级为
「仅控制台日志」。

本文件三重锁：
  * ``test_delay_true_...``      —— 行为锁：delay=True 不抛、emit 也不抛；
  * ``test_delay_false_...``     —— **对照组**：证明失败模式真实存在（delay=False 必抛）；
  * ``test_root_file_handlers_...`` —— 配置锁：真实 ``_get_root_logger()`` 产出的
    每个 ``RotatingFileHandler`` 的 ``delay`` 均为 True，防止有人改回 False。

隔离纪律：不写生产目录（路径一律 ``tmp_path``）、不依赖网络、不留下被修改的全局
``_ROOT_LOGGER`` / handler 列表（见配置锁的 save-restore）。
"""
from __future__ import annotations

import importlib
import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

#: 仓库根（``tests/unit/`` 上溯两级）：子进程的 cwd，保证相对路径 ``logs/`` 与生产一致。
REPO_ROOT = Path(__file__).resolve().parents[2]

#: ``src/core/utils/__init__.py`` 里有 ``from .logger import logger``，会把包属性
#: ``src.core.utils.logger`` 遮蔽成 **Logger 对象**。故必须走 importlib/sys.modules
#: 才是真模块（``import src.core.utils.logger as m`` 拿到的是 Logger，实测）。
_LOGGER_MODULE_NAME = "src.core.utils.logger"


def _logger_module() -> ModuleType:
    """返回真实的 ``src.core.utils.logger`` 模块对象（绕开包属性遮蔽）。"""
    return importlib.import_module(_LOGGER_MODULE_NAME)


def _make_record(msg: str = "probe") -> logging.LogRecord:
    """构造一条最小可用 ``LogRecord``（不经过任何 logger，零副作用）。"""
    return logging.LogRecord(
        name="PL5.tests.handler_resilience",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=msg,
        args=(),
        exc_info=None,
    )


# ── 行为锁：delay=True ⇒ 构造不抛 + emit 不抛（且不自愈失败后炸出来）──────
def test_delay_true_defers_open_and_emit_never_raises(tmp_path: Path) -> None:
    """delay=True 时构造零 IO；目标目录不存在也**不得抛出**，emit 同样不得抛出。

    O-57 的核心契约：import 期要死也不能死在这里。目标路径取一个**不存在的父目录**
    （``tmp_path/no_such_dir/system.log``），使 ``_open()`` 必然失败，从而真实
    覆盖「瞬时锁 / 路径不可用」这条降级分支（而不是只测 happy path）。
    """
    handler_cls = _logger_module().SafeRotatingFileHandler
    target = tmp_path / "no_such_dir" / "system.log"
    assert not target.parent.exists(), "前提：父目录必须不存在，才能触发 _open 失败"

    # ① 构造不得抛：delay=True ⇒ 零 IO
    handler = handler_cls(target, maxBytes=1024, backupCount=1, encoding="utf-8", delay=True)
    try:
        assert handler.delay is True
        assert handler.stream is None, "delay=True 语义：构造期 stream 必须为 None"

        # ② emit 不得抛：FileHandler.emit 内部 try/except 包住 _open，失败走 handleError
        record = _make_record("delay-true-probe")
        handler.emit(record)
        assert handler.stream is None, "打开失败后 stream 必须保持 None（下次 emit 自动重试）"

        # ③ 再 emit 一次：不得抛（这是一行一次性延迟打开的「自愈重试」路径）
        handler.emit(record)
        assert handler.stream is None
    finally:
        handler.close()


# ── 对照组：证明失败模式真实存在（不是我在防一个不存在的问题）──────────────
def test_delay_false_opens_immediately_and_raises(tmp_path: Path) -> None:
    """对照组：``delay=False`` 构造同一路径必须抛出 ``(OSError, PermissionError)``。

    没有这条，"加 delay=True 就不抛" 的断言无法区分「修好了」与「本来就不抛」。
    """
    handler_cls = _logger_module().SafeRotatingFileHandler
    target = tmp_path / "no_such_dir" / "system.log"
    assert not target.parent.exists()

    with pytest.raises((OSError, PermissionError)):  # PermissionError ⊂ OSError，显式列出以表意图
        handler_cls(target, maxBytes=1024, backupCount=1, encoding="utf-8", delay=False)


# ── 配置锁：真实 _get_root_logger() 产出的每个 RotatingFileHandler 都必须 delay=True ──
#: 为什么在**子进程**里跑（而不是在本进程内再调一次 ``_get_root_logger()``）：
#:   ``_get_root_logger()`` 里有 ``console.setStream(io.TextIOWrapper(sys.stdout.buffer, ...))``。
#:   在 pytest 的全局捕获下，``sys.stdout.buffer`` 是捕获用的临时文件；那层
#:   ``TextIOWrapper`` 一旦被回收就**关闭底层捕获文件** ⇒ 会话收尾时
#:   ``ValueError: I/O operation on closed file``（实测：本进程内重建会直接炸掉
#:   pytest 的 capture，连会话都收不干净）。子进程既没有 capture 也没有 conftest，
#:   而且更能证明目标事实：**一个干净进程 import 本模块后**，挂在 ``PL5`` 上的
#:   文件 handler 必须全部 ``delay=True``。
_HANDLER_PROBE = """
import importlib
import json
import logging
from logging.handlers import RotatingFileHandler

mod = importlib.import_module("src.core.utils.logger")
mod._get_root_logger()  # import 期已调用过；此处显式再调一次（幂等，返回缓存）
handlers = [
    [h.baseFilename, h.delay]
    for h in logging.getLogger("PL5").handlers
    if isinstance(h, RotatingFileHandler)
]
print("_PL5_FILE_HANDLERS=" + json.dumps(handlers, ensure_ascii=False))
"""


def test_root_file_handlers_have_delay_is_true() -> None:
    """配置锁：``_get_root_logger()`` 挂在 ``PL5`` 上的每个文件 handler 都必须 ``delay is True``。

    这条用例的存在意义只有一个：**防止有人把 ``delay=True`` 改回 ``False``**。
    一旦回退，import 期又会在 ``system.log`` 被瞬时独占时抛 ``PermissionError``
    （loky worker 重新 import 时表现为 ``BrokenProcessPool``）。

    隔离纪律：
      * 子进程 ``cwd`` = 仓库根（相对路径 ``logs/`` 才与生产一致），但 ``delay=True``
        ⇒ 构造期零 IO，**不会打开也不会写** ``logs/system.log``；
      * 不修改父进程任何全局状态（``_ROOT_LOGGER`` / handler 列表都不碰）；
      * 不依赖网络。
    """
    assert REPO_ROOT.is_dir(), f"仓库根不存在: {REPO_ROOT}"
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PL5_LOG_PROBE": "1"}
    proc = subprocess.run(
        [sys.executable, "-c", _HANDLER_PROBE],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=180,
        env=env,
    )
    assert proc.returncode == 0, f"子进程探测失败（returncode={proc.returncode}）:\n{proc.stderr}"
    marker = "_PL5_FILE_HANDLERS="
    lines = [ln for ln in proc.stdout.splitlines() if ln.startswith(marker)]
    assert lines, f"子进程未输出探测标记，实际 stdout={proc.stdout!r} / stderr={proc.stderr!r}"

    found: list[list[object]] = json.loads(lines[-1][len(marker):])
    assert found, (
        "PL5 上必须至少挂一个 RotatingFileHandler（否则日志不落盘）；"
        f"子进程实测 stdout={proc.stdout!r}"
    )
    offenders = [(name, delay) for name, delay in found if delay is not True]
    assert not offenders, (
        "⛔ 文件 handler 必须在构造期 delay=True（延迟打开）。"
        "改回 delay=False 会让 import 期在 system.log 被瞬时独占时直接抛 "
        "PermissionError（loky worker 重新 import 时表现为 BrokenProcessPool）。"
        f"违规 handler (baseFilename, delay)={offenders}"
    )
    # 旁证：探测到的确实是生产 sink（而非某个沙盒子路径），否则这条锁测错了对象
    assert any(str(name).replace("\\", "/").endswith("logs/system.log") for name, _ in found), (
        f"探测到的 handler 未落到 logs/system.log，疑似测错对象: {found}"
    )


# ── 可观测性锁：sink 不可写时，import 期必须留下一条**自家格式**的 WARNING ──
#: 为什么需要这条锁：
#:   ``delay=True`` 让构造期零 IO（父目录不存在都能构造成功）⇒ 构造处的
#:   ``except (OSError, PermissionError)`` **实际不可达**，真失败被推迟到首次
#:   ``emit``。而那时候异常被 ``RotatingFileHandler.emit`` 兜住转 ``handleError``，
#:   痕迹只有 ``sys.stderr`` 里的 ``--- Logging error ---`` + traceback：
#:   ``system.log`` 会**静默断流**，PL5 侧一条自家格式记录都没有。故在 import 期
#:   主动 open 一次，把「静默降级」变成一条真实可达的 WARNING（断言 ②）。
#: 探针**必须早于任何文件 handler 的 addHandler**，且失败时**一个文件 handler 都不挂**：
#:   ``delay=True`` 下每次 emit 都会 ``shouldRollover → _open()`` 重试，失败即
#:   ``handleError`` 往 stderr 打整段 traceback；挂上去等于锁持续期间**按记录数刷屏**，
#:   而主链 ``pl5_launcher.py`` 是 ``stderr=subprocess.STDOUT`` ⇒ traceback 会灌进
#:   ``daily_cycle_run_PROD_*.log``、污染行首解析器。故断言 ④（PL5 上零 FileHandler）
#:   与断言 ⑤（stderr 无 ``Logging error``）是**成对**的：只打警告不摘 handler 会挂。
#: 复现手法：把目标 sink 做成**目录** —— Windows 下 ``open(dir, "a")``
#:   必抛 ``PermissionError [Errno 13]``，比「锁文件」稳定（不依赖杀软/句柄竞争）。
#: 【2026-11-30 P0-2】``LOG_DIR`` 已改为仓库内绝对路径，cwd 不再影响 sink 位置，
#:   因此不能再靠「在 cwd 放一个 logs/system.log 目录」制造不可写；改用 ``PL5_LOG_DIR``
#:   在**首次 import 前**把日志目录改道到临时目录（本进程重建根日志器会 wrap 两次
#:   ``sys.stdout.buffer``，旧 wrapper 回收即关闭共享 buffer —— 实测必炸，故必须首导前注入）。
_UNWRITABLE_SINK_PROBE = """
import logging
import sys

sys.path.insert(0, {repo!r})
import src.core.utils.logger  # noqa: F401  # import 期即建 sink + 跑可写性探针
handlers = [h for h in logging.getLogger("PL5").handlers if isinstance(h, logging.FileHandler)]
print("_PROBE_PL5_FILE_HANDLERS=" + str(len(handlers)))
print("_PROBE_IMPORT_OK=1")
"""


def test_root_logger_warns_when_log_file_unwritable(tmp_path: Path) -> None:
    """``system.log`` 不可写时：import 仍成功、留一条可 grep 的 WARNING、**不挂文件 handler**。

    这条用例防的是「看起来做了、其实没做」，两个方向都钉死：
      * 探针缺失 / 被 console 未就绪吞掉 ⇒ 断言 ② 红；
      * 只打警告却仍把坏 handler 挂上去 ⇒ 断言 ④/⑤ 红（stderr 会被
        ``--- Logging error ---`` + traceback 刷屏，污染主链行首解析）。
    """
    sink_dir = tmp_path / "sink"
    sink_dir.mkdir()
    sink = sink_dir / "system.log"
    sink.mkdir()  # 关键：日志路径是**目录**
    assert sink.is_dir()

    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PL5_LOG_DIR": str(sink_dir)}
    proc = subprocess.run(
        [sys.executable, "-c", _UNWRITABLE_SINK_PROBE.format(repo=str(REPO_ROOT))],
        cwd=str(tmp_path),  # cwd 已不影响 sink 位置（P0-2），此处仅隔离 cwd 副作用
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        env=env,
    )
    stdout = proc.stdout or ""
    stderr = proc.stderr or ""
    combined = stdout + stderr

    # ① 不崩：delay=True + 探针自身不抛 ⇒ import 必须正常结束
    assert proc.returncode == 0, (
        f"日志 sink 不可写不得让 import 崩（O-57 的核心契约）；returncode={proc.returncode}\n"
        f"stdout={stdout!r}\nstderr={stderr!r}"
    )
    assert "_PROBE_IMPORT_OK=1" in combined, f"子进程未跑到 import 结束: {combined!r}"

    # ② 可观测：必须留下 PL5 自家格式的 WARNING（不是静默断流）
    assert "system.log 当前不可写" in combined, (
        "sink 不可写时 import 期没有任何自家格式告警 ⇒ 降级是**静默**的，"
        "运维只会看到 system.log 断流而 PL5 侧零信号。"
        f"实测 rc={proc.returncode}\nstdout={stdout!r}\nstderr={stderr!r}"
    )
    # ③ 告警必须带原异常信息（含 Errno），否则无法判断是「目录占位」还是「句柄占用」
    # 【2026-12-26】Windows 上 open(目录,'a') 抛 PermissionError[Errno 13]；POSIX 上
    # 同一复现手法抛 IsADirectoryError[Errno 21]。两者都属「sink 不可写」，断言按
    # 平台把两种可观测文本都接受，避免 Linux/CI 恒红。
    assert (
        "Errno 13" in combined
        or "PermissionError" in combined
        or "Errno 21" in combined
        or "IsADirectoryError" in combined
    ), f"告警未带原始异常信息，排障不可用: {combined!r}"

    # ④ 不挂坏 handler：PL5 上必须**没有任何** FileHandler（sink_writable=False 生效）
    marker = "_PROBE_PL5_FILE_HANDLERS="
    found = [ln for ln in stdout.splitlines() if ln.startswith(marker)]
    assert found, f"子进程未报告 PL5 handler 数量: stdout={stdout!r}"
    count = int(found[-1][len(marker):])
    assert count == 0, (
        "sink 不可写时不得把文件 handler 挂到 PL5 上：delay=True 下每次 emit 都会重试 "
        r"_open()，失败即 handleError 把整段 traceback 打进 stderr；主链 stderr 与 stdout "
        "合流进 daily_cycle_run_PROD_*.log，会污染行首解析器。"
        f"实测 FileHandler 数={count}\nstdout={stdout!r}\nstderr={stderr!r}"
    )

    # ⑤ 不再有 traceback 刷屏：stderr 不得出现 logging 的 handleError 典型标记
    assert "Logging error" not in stderr, (
        "stderr 出现 `--- Logging error ---` ⇒ 仍有坏 handler 在 emit 时抛错并被 "
        f"handleError 打 traceback（会污染主链 PROD log）。stderr={stderr!r}"
    )
    assert "Traceback (most recent call last)" not in stderr, (
        f"stderr 出现 traceback：{stderr!r}"
    )


# ── 为什么上面那条配置锁只能在**子进程**里验（历史与现状）──
# 历史（2026-11-08 之前）：``tests/conftest.py`` 写
# ``from src.core.utils import logger as pl5_logger`` 再
# ``pl5_logger.SYSTEM_LOG = target``；但 ``src/core/utils/__init__.py`` 有
# ``from .logger import logger`` ⇒ 包属性 ``logger`` 已被遮蔽成 **Logger 对象**，
# 故该赋值只是给 Logger 加了个无关属性，模块常量 ``SYSTEM_LOG`` 分毫未变
# （实测仍为 ``logs\\system.log``），是**死代码**且 ``applied`` 谎报了一次隔离动作。
# 现状：conftest 已改用 ``importlib.import_module("src.core.utils.logger")`` 并回读校验
# （见 tests/conftest.py::isolate_logging_sink），但 O-8 的**主力手段始终是 ``_rebind()``**
# —— 把已存在的生产 handler 换成沙盒版；``SYSTEM_LOG`` 只对此后新建的 handler 有效。
# 而 ``_rebind()`` 造的是**不带 delay** 的 ``RotatingFileHandler`` ⇒ 本进程内直接断言
# 现成 handler 的 ``delay`` 只会测到 conftest 的沙盒 handler（实测恒为 False），
# 测不到生产源码 ⇒ 上面那条配置锁必须在**子进程**（无 conftest、无 pytest capture）里验。


# ── P0-2 路径锁：日志目录必须锚定仓库根，与进程 cwd 无关 ──────────────────────
#: 为什么必须锁：``LOG_DIR = Path("logs")`` 时，「从计划任务 / 服务 / 任意目录启动」
#: 会在 cwd 旁生出一棵游离 logs 树；取证、轮转与测试隔离全部按仓库 logs/ 设计，
#: 一旦漂移就是「看起来有日志、实际写在别处」。
_LOG_PATH_PROBE = """
import importlib
import json
import sys

sys.path.insert(0, {repo!r})
mod = importlib.import_module("src.core.utils.logger")
print(
    "_PL5_LOG_PATHS="
    + json.dumps([str(mod.LOG_DIR), str(mod.SYSTEM_LOG), str(mod.STRUCTURED_LOG), str(mod.DATA_DIR)])
)
"""


def test_log_paths_are_absolute_and_repo_anchored(tmp_path: Path) -> None:
    """``LOG_DIR`` / ``SYSTEM_LOG`` / ``DATA_DIR`` 必须是仓库内绝对路径。

    子进程 ``cwd`` 取临时目录：若实现退回 ``Path("logs")``，这里会看到相对路径，
    且临时目录下会出现游离的 ``logs/``。
    """
    env = {k: v for k, v in os.environ.items() if k != "PL5_LOG_DIR"}
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, "-c", _LOG_PATH_PROBE.format(repo=str(REPO_ROOT))],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        env=env,
    )
    assert proc.returncode == 0, f"子进程探测失败:\n{proc.stderr}"
    marker = "_PL5_LOG_PATHS="
    lines = [ln for ln in (proc.stdout or "").splitlines() if ln.startswith(marker)]
    assert lines, f"子进程未输出路径探测标记: stdout={proc.stdout!r} stderr={proc.stderr!r}"

    log_dir, system_log, structured_log, data_dir = json.loads(lines[-1][len(marker):])
    expected_logs = REPO_ROOT / "logs"
    assert Path(log_dir) == expected_logs, f"LOG_DIR 未锚定仓库根: {log_dir}"
    assert Path(system_log) == expected_logs / "system.log", f"SYSTEM_LOG 异常: {system_log}"
    assert Path(structured_log) == expected_logs / "system.json.log", (
        f"STRUCTURED_LOG 异常: {structured_log}"
    )
    assert Path(data_dir) == expected_logs / "data", f"DATA_DIR 异常: {data_dir}"
    for path in (log_dir, system_log, structured_log, data_dir):
        assert Path(path).is_absolute(), f"日志路径必须为绝对路径: {path}"
    assert not (tmp_path / "logs").exists(), "cwd 下不得再生成游离 logs/ 目录"
