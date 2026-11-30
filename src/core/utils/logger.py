#!/usr/bin/env python3
"""
统一日志管理模块 V7.0
核心设计：
  - 所有运行日志 -> logs/system.log (RotatingFileHandler, 10MB×5)
  - 控制台独立格式 (CleanFormatter)
  - 业务数据JSON -> logs/data/ 子目录
  - 结构化JSON日志 -> logs/system.json.log (追加)
  - get_logger() 返回统一日志器，但不同源的模块名仍可识别
"""
import json
import logging
import os
import sys
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from zoneinfo import ZoneInfo

# ── 目录定义 ──────────────────────────────────────────────
# 【2026-11-30 P0-2】绝对路径：不再依赖进程 cwd。日志必须落在仓库 logs/ 下，
# 否则从任意目录启动（计划任务 / 服务 / 测试）都会在 cwd 旁生出游离 logs 树，
# 既分散取证面，也让「日志隔离」看起来生效而实际写到别处。
# src/core/utils/logger.py -> parents[3] == 仓库根。
# PL5_LOG_DIR 仅供测试/运维显式改道（默认绝不生效）。
PROJECT_ROOT = Path(__file__).resolve().parents[3]
LOG_DIR = Path(os.environ.get("PL5_LOG_DIR") or (PROJECT_ROOT / "logs"))
LOG_DIR.mkdir(parents=True, exist_ok=True)
DATA_DIR = LOG_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

# ── 日志文件路径 ──────────────────────────────────────────
SYSTEM_LOG = LOG_DIR / "system.log"  # 主运行日志（轮转）
STRUCTURED_LOG = LOG_DIR / "system.json.log"  # 结构化日志（追加）

# ── Formatter ─────────────────────────────────────────────


class CleanFormatter(logging.Formatter):
    """简化格式 - 用于控制台（纯 ASCII，兼容 GBK 编码）"""

    def format(self, record: logging.LogRecord) -> str:
        time_str = datetime.now(tz=ZoneInfo("Asia/Shanghai")).strftime("%H:%M:%S")
        return f"[{time_str}] [{record.levelname}] {record.getMessage()}"


class DatedCleanFormatter(CleanFormatter):
    """控制台格式 · **带日期** —— 仅供「日志被 stdout 重定向成累积单文件」的守护进程 opt-in。

    【2026-10-27 O-54 根因修复】
    根因链（实证，2026-10-27 复核）：
      1. guard / keepalive / sentinel 的 stdout 被 `_launch()` 追加重定向进
         `logs/pl5_guard.log`（`pl5_launcher.py:110-120`、`cycle_sentinel.py:227`）。
      2. `PL5` logger `propagate = False`（见 `_get_root_logger()` 内的 `pl5.propagate`；不写死行号）⇒ `pl5_guard.py` 里
         `logging.basicConfig(FileHandler(pl5_guard.log))` **对本模块日志从未生效**
         （那段只是 root 兜底，不是 guard 日志的真实来源）。
      3. 于是该文件**全部内容**由 `CleanFormatter` 产出，而它无日期 ⇒ 27 万行 /
         3.5 个月的单文件里同一 `22:45:xx` 每天重复，任何「全文件 first-match」
         取证必然串日。实测两次：`_recheck_selfheal_freshness.py` 曾把 10-10 的
         `[23:13:57]` 误判成 10-04；2026-10-27 复核又把 **2026-10-04** 的
         audit-defer 行当成当日建锁来源。

    ⛔ **为什么不是直接改 `CleanFormatter`**：主链日志 `daily_cycle_run_PROD_*.log`
    同样是 stdout 重定向，格式一变会打坏 6 处行首解析器 + 1 个回归测试：
    `_recheck_selfheal_freshness.py:100 TS_HEAD / :103 CYCLE_BANNER`、
    `_recheck_audit_gate_order.py:36 TS_HEAD / :40 CYCLE_BANNER`、
    `cycle_cost_audit.py:43 TS_RE`、`feature_input_fingerprint.py:45 TS_RE`、
    `tests/unit/test_o96_cycle_log_anchor.py`。
    主链日志**按天命名**（无串日问题），无需改；只需让累积型守护日志带日期。
    故此处独立成类，由 `pl5_guard._bind_dated_console_formatter()` 显式 opt-in。

    时间基用 `record.created` 而非 `datetime.now()`：与 `DetailFormatter` 对齐，
    避免「记录时刻」与「格式化时刻」跨零点错配导致日期写晚一天。
    """

    def format(self, record: logging.LogRecord) -> str:
        time_str = datetime.fromtimestamp(
            record.created, tz=ZoneInfo("Asia/Shanghai")
        ).strftime("%Y-%m-%d %H:%M:%S")
        return f"[{time_str}] [{record.levelname}] {record.getMessage()}"


class DetailFormatter(logging.Formatter):
    """详细格式 - 用于文件"""

    def format(self, record: logging.LogRecord) -> str:
        time_str = datetime.fromtimestamp(record.created, tz=ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S")
        # 使用模块名作为来源标识，若为 PL5.xxx 则截取 xxx 部分
        source = (
            record.name.replace("PL5.", "", 1) if record.name.startswith("PL5.") else record.name
        )
        return f"{time_str} | {record.levelname:8} | {source:20} | {record.getMessage()}"


class SafeRotatingFileHandler(RotatingFileHandler):
    """【修复】安全的轮转文件处理器，处理Windows下文件被占用导致的PermissionError

    【2026-09-23 M1 修复】原实现 rename 失败即 pass → 多进程并发持有句柄时轮转
    永久失效，system.log 实测膨胀至 115MB（上限 10MB）。现改为 rename 失败后
    降级 copy+truncate：先复制到轮转目标名，再把原文件截断为 0。
    logging 以 append 模式打开，并发句柄在 truncate 后自动写回文件尾，无空洞。
    轮转处理器内部仍禁止调用 logger（emit→rollover→rotate 递归风险）。"""

    _COPY_TRUNCATE_MAX_RETRIES = 3

    def _copy_truncate_rotate(self, source, dest):
        """rename 失败时的兜底轮转：copy 到 dest + 截断 source。"""
        import shutil
        import time as _time

        for attempt in range(self._COPY_TRUNCATE_MAX_RETRIES):
            try:
                if not Path(source).exists():
                    return
                shutil.copyfile(source, dest)
                with open(source, "r+b") as fh:
                    fh.truncate(0)
                return
            except OSError:
                if attempt < self._COPY_TRUNCATE_MAX_RETRIES - 1:
                    _time.sleep(0.2)  # 占用常为瞬时，短暂退避后重试
        # 终极兜底：本轮放弃轮转（与旧行为一致），等下次 emit 再试

    def rotate(self, source, dest):
        """重写rotate方法，处理Windows文件锁问题"""
        try:
            super().rotate(source, dest)
            return
        except (PermissionError, OSError):
            # Windows下文件被其他进程占用 → copy+truncate 兜底（见类注释）
            self._copy_truncate_rotate(source, dest)

    def doRollover(self):
        """重写doRollover，处理轮转失败的情况"""
        try:
            super().doRollover()
        except (PermissionError, OSError):
            # rotate 已内置 copy+truncate 兜底；此处仅拦最后残余的 OSError
            # 【预期条件，刻意静默】轮转处理器内部禁止调用 logger（防递归）。
            pass


# ── 根日志器（单例） ──────────────────────────────────────
_ROOT_LOGGER: logging.Logger = None


def _get_root_logger() -> logging.Logger:
    """获取/创建根日志器（全局单例，确保只有一个 RotatingFileHandler）"""
    global _ROOT_LOGGER
    if _ROOT_LOGGER is not None:
        return _ROOT_LOGGER

    # ── PL5 专用日志器 ──
    pl5 = logging.getLogger("PL5")
    pl5.setLevel(logging.INFO)
    pl5.handlers.clear()
    pl5.propagate = False  # 不传播到 Python root logger

    # 控制台 handler（使用 UTF-8 编码避免 GBK 兼容问题）
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.INFO)
    console.setFormatter(CleanFormatter())
    # Windows 控制台默认为 GBK，强制使用 UTF-8 写入
    import io

    if hasattr(sys.stdout, "buffer"):
        console.setStream(io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8"))
    pl5.addHandler(console)

    # 文件 handler（轮转）- 使用SafeRotatingFileHandler避免Windows文件锁问题
    #
    # ─────────────────────── 【2026-11-08 O-57 根因修复】 ───────────────────────
    # `delay=True` 是**必需**的：构造期**不打开**文件，首次 ``emit`` 才 ``_open()``。
    #
    # 为什么不能省（两条实证路径）：
    #   ① 并行 worker 重新 import。joblib/loky 派生的 worker 进程会**重新 import**
    #      本模块，模块底部的 ``logger = get_logger("main")``（本文件末尾）随即执行
    #      ``_get_root_logger()``。``tests/conftest.py`` 的 O-8 隔离是
    #      ``monkeypatch.setattr(pl5_logger, "SYSTEM_LOG", target)``，**只作用于父进程**；
    #      worker 重新 import 后拿到的是真实 ``F:\\PL5\\logs\\system.log``。实测
    #      ``_RemoteTraceback: logger.py:330 → _get_root_logger():164 →
    #      SafeRotatingFileHandler('F:\\PL5\\logs\\system.log') →
    #      PermissionError [Errno 13]`` ⇒ ``BrokenProcessPool``，整个并行池崩。
    #   ② 生产瞬时独占。只要 ``system.log`` 被瞬时锁住（轮转 rename 竞争 /
    #      杀软扫描 / 第二个调度实例），**任何模块的 import 都会崩** —— 而
    #      ``get_logger(...)`` 在几乎所有模块的模块级被调用。
    #
    # 为什么 `delay=True` 就够（不需自建重试）：
    #   打开失败的异常由 **``RotatingFileHandler.emit``** 兜住 —— 它把
    #   「``shouldRollover`` / ``doRollover`` + ``FileHandler.emit``」整体套在
    #   ``try/except Exception → self.handleError(record)`` 里（只写 stderr，**不抛出**），
    #   且 ``self.stream`` 保持 ``None`` ⇒ 下一次 emit 会再次尝试 ``_open()``
    #   ⇒ 「导入期不再致命 + 瞬时锁自愈」。
    #   ⚠ **裸 ``FileHandler`` 没有这层保护**：``FileHandler.emit`` 里
    #   ``if self.stream is None: self.stream = self._open()`` 位于 try **之外**
    #   （Py3.12.9 实测源码），``_open()`` 抛的 OSError 会直接冒到调用方。
    #   所以此处**不得退化成裸 ``FileHandler``** —— 那等于把「静默降级」换成
    #   「每次写日志都可能抛」。
    #
    # ⛔ 勿改回 delay=False —— 会原样恢复上述导入期致命缺陷。
    #    回归锁：tests/unit/test_logger_handler_resilience.py
    #    ::test_root_file_handlers_have_delay_is_true（配置锁）。
    # ──────────────────────────────────────────────────────────────────────────
    file_handler: SafeRotatingFileHandler | None = None
    try:
        file_handler = SafeRotatingFileHandler(
            SYSTEM_LOG,
            maxBytes=10 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
            delay=True,  # ⛔ 勿改：延迟打开，见上方 O-57 说明
        )
    except (OSError, PermissionError) as exc:  # PermissionError ⊂ OSError，显式列出以表意图
        # ⚠ 诚实标注（2026-11-08 评审）：``delay=True`` 让构造期**零 IO**（只做
        # ``os.fspath`` + ``os.path.abspath``），连父目录不存在都能构造成功 ⇒
        # 本分支实际**不可达**，仅作为「将来若有人去掉 delay」的构造期防御保留。
        # 真正会发生的降级（路径不可写）由下方 `可写性探针` 兜住 —— **那条才是
        # 真正可达的路径**。
        # 注意：此处 ``_ROOT_LOGGER`` 仍为 None，**禁止**调用 get_logger()（会递归回本函数）；
        # 直接用上面已建好的 ``pl5``（console handler 已挂上，WARNING 一定能出）。
        file_handler = None
        pl5.warning(f"[logger] system.log 文件 handler 创建失败，降级为仅控制台日志: {exc}")

    # ── 可写性探针（2026-11-08 评审补充；**必须早于任何 addHandler**）─────────
    # `delay=True` 让构造期零 IO ⇒ 上面那个 except 不可达，真失败被推迟到首次 emit，
    # 痕迹只落 sys.stderr 的 `--- Logging error ---`：`system.log` 会静默断流而 PL5
    # 侧一条自家格式记录都没有。此处主动 open 一次，把「静默降级」变成 import 期一条
    # **真实可达**的 WARNING。
    #
    # ⚠ 为什么探针必须在 addHandler **之前**：此刻 pl5 上只有 console handler，
    #   警告干净。若挂在文件 handler 之后，这条 WARNING 会被**坏 handler** 接住，
    #   ``handleError`` 又往 stderr 吐整段 traceback（实测复现）。
    #
    # 【取舍】探针失败 ⇒ ``sink_writable = False`` ⇒ **一个文件 handler 都不挂**。
    #   理由：``delay=True`` 下每次 emit 都会 ``shouldRollover → _open()`` 重试，
    #   失败即 ``handleError`` 往 stderr 打整段 traceback；挂上去等于锁持续期间
    #   **按记录数刷屏**，而主链 ``pl5_launcher.py`` 是 ``stderr=subprocess.STDOUT``，
    #   traceback 会全灌进 ``daily_cycle_run_PROD_*.log``，污染行首解析器
    #   （``cycle_cost_audit.py:43``、``feature_input_fingerprint.py:45``、
    #   ``_recheck_selfheal_freshness.py:100/103``、``_recheck_audit_gate_order.py:36/40``、
    #   ``tests/unit/test_o96_cycle_log_anchor.py``）。
    #   **代价**：放弃「同进程内自愈」。可接受 —— 主链 console 日志经 stdout 重定向
    #   仍完整落在 PROD log，只有本进程的 ``system.log`` 缺记录；下次起进程自然重试。
    #   ⛔ 勿改回「挂上再试」。
    sink_writable = True
    try:
        with open(SYSTEM_LOG, "a", encoding="utf-8"):
            pass
    except (OSError, PermissionError) as exc:  # PermissionError ⊂ OSError，显式列出以表意图
        sink_writable = False
        pl5.warning(
            "[logger] system.log 当前不可写(%r)；本进程文件日志暂缺"
            "（不挂文件 handler，避免 traceback 刷屏），恢复后下次起进程自动生效",
            exc,
        )

    if file_handler is not None and sink_writable:
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(DetailFormatter())
        pl5.addHandler(file_handler)

    # ── Python 根日志器（捕获所有 logger.getLogger 调用）──
    python_root = logging.getLogger()
    # 避免重复添加（可能有第三方库已经设置了 handler）
    has_file = any(
        isinstance(h, RotatingFileHandler) and h.baseFilename == str(SYSTEM_LOG)
        for h in python_root.handlers
    )
    if not has_file and sink_writable:
        # 添加同一个文件 handler，但使用不同的 formatter（包含 logger name）
        # `delay=True`：同 file_handler 的理由（O-57，见上方长注释）——
        # 构造期零 IO，避免 import 期 ``system.log`` 被独占时抛 PermissionError。
        # 本处失败则**直接跳过添加**（python root 仍有其它 handler / 默认 stderr 兜底）。
        # ⛔ 勿改回 delay=False。
        try:
            root_fh = SafeRotatingFileHandler(
                SYSTEM_LOG,
                maxBytes=10 * 1024 * 1024,
                backupCount=5,
                encoding="utf-8",
                delay=True,  # ⛔ 勿改：延迟打开，见上方 O-57 说明
            )
        except (OSError, PermissionError) as exc:  # PermissionError ⊂ OSError，显式列出以表意图
            root_fh = None
            # 同样禁止调用 get_logger()（_ROOT_LOGGER 仍为 None 会递归），直接用 pl5。
            pl5.warning(f"[logger] python root 文件 handler 创建失败，已跳过: {exc}")
        if root_fh is not None:
            root_fh.setLevel(logging.WARNING)  # 非 PL5 日志只记录 WARNING 及以上
            root_fh.setFormatter(
                logging.Formatter("%(asctime)s | %(levelname)8s | %(name)-20s | %(message)s")
            )
            python_root.addHandler(root_fh)

    _ROOT_LOGGER = pl5
    return pl5


# ── 公共 API ──────────────────────────────────────────────


def get_logger(name: str = "main") -> logging.Logger:
    """
    获取统一日志器。
    所有 logger 共享同一个 RotatingFileHandler，写入同一个 system.log。
    """
    _get_root_logger()
    # 创建子 logger，继承 root 的 handler
    child = logging.getLogger(f"PL5.{name}")
    child.propagate = True  # 传播到 PL5 根日志器
    child.setLevel(logging.INFO)
    return child


def setup_logging(name: str | None = None) -> logging.Logger:  # 需人工确认（隐式 Optional）
    """兼容旧 API：返回与 get_logger 相同的日志器"""
    return get_logger(name or "main")


# ── 业务数据持久化 ─────────────────────────────────────────


def save_data_file(filename: str, data: dict) -> Path:
    """
    将业务数据（预测结果、训练信息等）保存到 logs/data/ 目录。
    返回值：Path 对象

    用法:
        save_data_file('prediction_2026111.json', {...})
        save_data_file('training_info.json', {...})
    """
    path = DATA_DIR / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False, default=str)
    return path


def read_data_file(filename: str) -> dict:
    """从 logs/data/ 读取业务数据 JSON"""
    path = DATA_DIR / filename
    if not path.exists():
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# ── 结构化日志写入 ─────────────────────────────────────────


def log_structured(level: str, module: str, message: str, **extra):
    """
    写入结构化 JSON 日志（追加到 system.json.log）。
    便于后续自动化分析和监控。

    Args:
        level: INFO / WARNING / ERROR
        module: 来源模块名（如 scheduler, orchestrator）
        message: 日志正文
        **extra: 额外字段（如 task_name, duration, record_count 等）
    """
    entry = {
        "timestamp": datetime.now(tz=ZoneInfo("Asia/Shanghai")).isoformat(),
        "level": level.upper(),
        "module": module,
        "message": message,
        **extra,
    }
    try:
        with open(STRUCTURED_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[logger.py:L205] 静默异常已留痕: {e!r}")


# ── 装饰器 ────────────────────────────────────────────────


def log_exception(func_name: str):
    """异常装饰器"""

    def decorator(func):
        def wrapper(*args, **kwargs):
            try:
                return func(*args, **kwargs)
            except Exception as e:
                logger = get_logger()
                logger.error(f"[{func_name}] 异常: {e!s}")
                raise

        return wrapper

    return decorator


def log_execution_time(func_name: str):
    """计时装饰器"""

    def decorator(func):
        def wrapper(*args, **kwargs):
            start = datetime.now(tz=ZoneInfo("Asia/Shanghai"))
            try:
                return func(*args, **kwargs)
            finally:
                dur = (datetime.now(tz=ZoneInfo("Asia/Shanghai")) - start).total_seconds()
                logger = get_logger()
                logger.info(f"[⏱ {func_name}] {dur:.2f}秒")

        return wrapper

    return decorator


# ── 兼容旧 API ────────────────────────────────────────────


def log_performance_metric(metric_name, value, unit=""):
    """记录性能指标（兼容旧版）"""
    get_logger().info(f"Performance metric: {metric_name} = {value} {unit}")
    log_structured(
        "INFO",
        "metrics",
        f"{metric_name}={value}{unit}",
        metric=metric_name,
        value=value,
        unit=unit,
    )


def log_system_status(status_message):
    """记录系统状态（兼容旧版）"""
    get_logger().info(f"System status: {status_message}")


# ── 初始化 ────────────────────────────────────────────────
# ⚠ 本行在 **import 期**执行，会触发 ``_get_root_logger()` 建 sink。它之所以安全，
#   完全依赖上方两处 ``delay=True``（O-57）：构造期零 IO，打开失败也不抛出。
# ⛔ 若把 delay 改回 False，这一行会让「每个模块的 import」都变成 PermissionError 现场。
logger = get_logger("main")
