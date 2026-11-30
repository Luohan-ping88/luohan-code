"""D 路验证（严格版）：用「最近一条前导时间戳」归属每一行，仅统计本轮 23:01 之后的危险标记。

修复点：system.log 等累积文件无行内时间戳的 Traceback 行，不能用文件 mtime 归属，
必须用其上方最近一条带时间戳的日志行时间。
"""
import logging  # noqa: F401  # O-32 保留历史导入
import os
import re
import sys

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
from datetime import datetime, timedelta
from pathlib import Path as _p5_Path

_p5_root = _p5_Path(__file__).resolve().parents[1]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

ROOT = r"F:\PL5"
LOGS = os.path.join(ROOT, "logs")


def _default_anchor():
    """按周期起点推算：当前 >= 今日 23:01 则用今日 23:01，否则用昨日 23:01。

    对齐 current_cycle_start 语义，避免上一轮硬编码日期导致的跨周期误归属。
    """
    now = datetime.now()
    today_2200 = now.replace(hour=23, minute=1, second=0, microsecond=0)
    return today_2200 if now >= today_2200 else today_2200 - timedelta(days=1)


# 【2026-09-09 修正】原实现硬编码 "%Y-%m-%d %H:%M"，不支持秒。主链实际启动时刻
# 带秒（如 22:17:45），只能传 22:18 时被迫向上取整，会漏掉 22:17:45~22:18:00
# 之间的日志行。故改为按下列顺序依次尝试；纯日期按 00:00:00 处理。
_ANCHOR_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
)


def _parse_anchor(raw: str):
    """按 _ANCHOR_FORMATS 依次解析锚点字符串。

    Args:
        raw: 原始锚点字符串，允许前后带空白。

    Returns:
        datetime | None: 解析成功返回 datetime；全部格式失败返回 None。
    """
    text = (raw or "").strip()
    if not text:
        return None
    for fmt in _ANCHOR_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _resolve_anchor():
    """解析周期锚点。

    优先级：命令行 --anchor > env PL5_CYCLE_ANCHOR > 自动推算 _default_anchor()。
    任何解析失败都只告警并回退自动推算，绝不抛异常 —— 本脚本在日循环启动后的
    验证环节被调用，崩溃会打断整轮巡检。
    """
    raw = None
    if "--anchor" in sys.argv:
        i = sys.argv.index("--anchor")
        if i + 1 < len(sys.argv):
            raw = sys.argv[i + 1]
    if raw is None:
        raw = os.environ.get("PL5_CYCLE_ANCHOR")

    if raw is not None and raw.strip():
        parsed = _parse_anchor(raw)
        if parsed is not None:
            return parsed
        print(
            f"[WARN] 锚点 {raw!r} 无法解析（支持 'YYYY-MM-DD HH:MM:SS' / "
            "'YYYY-MM-DD HH:MM' / 'YYYY-MM-DD' / ISO-8601 'YYYY-MM-DDTHH:MM:SS'），"
            "回退自动推算周期起点。",
            file=sys.stderr,
        )
    return _default_anchor()


ANCHOR = _resolve_anchor()

# 【2026-09-09 修正】原 `OOM` 无词边界，配合 re.IGNORECASE 会匹配任何含 "oom"
# 的单词 —— room / zoom / boom / groom / mushroom 全部误报。实测误报实例：
# logs/daily_cycle_run_PROD_20260908.log L6855「...significant room for
# improvement」，一条良性优化建议被判成 OOM。
# 改为 \bOOM\b 消除误报，并显式补 OutOfMemory（单独出现时也要能抓到）；
# 其余 MemoryError / Traceback / FAILED / leaked / CRITICAL 保持原样。
PAT = re.compile(r"\bOOM\b|OutOfMemory|MemoryError|Traceback|FAILED|leaked|CRITICAL", re.IGNORECASE)
TS = re.compile(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})")

# 【2026-10-27 降噪①】空列表字面量：`critical=[]` / `pending_or_failed=[]` / `failed=[]`
# 语义上是「**无**该项」，却被 PAT 的 CRITICAL / FAILED 命中。实测 2026-10-26 轮：
#   `... overall=degraded critical=[] degraded=[...]`     <- critical=[] 被当 CRITICAL
#   `... finalize_cycle: status=completed ... pending_or_failed=[]`  <- 被当 FAILED
# 仅剥离**空列表片段**后再测 PAT，非空列表（如 `failed=['workflow_terminal']`）仍照常报，
# 因此这是精度修正而非放宽门限。
_EMPTY_LIST = re.compile(
    r"\b(?:critical|failed|pending_or_failed|errors|exceptions)\s*=\s*\[\s*\]",
    re.IGNORECASE,
)

hits = {}
scanned = 0
for name in sorted(os.listdir(LOGS)):
    path = os.path.join(LOGS, name)
    if not os.path.isfile(path):
        continue
    # 【2026-10-27 降噪②】不再扫 .md：logs/ 下 264 个 .md **全部**是分析报告
    # （daily_cycle_start_* 70、daily_cycle_verify_* 62、recheck_*/review_* 等），
    # 正文必然**讨论**危险关键词本身 ⇒ 自指误报。实测 recheck_2026286_20261027.md
    # 的表格表头 `| 口径 | ERROR | WARNING | CRITICAL | Traceback |` 与
    # 「本轮 ERROR 归零」一句各命中一次，且会随报告数量线性放大。
    # 真危险标记只应来自运行日志（.log / .jsonl）。
    if not (name.endswith(".log") or name.endswith(".jsonl")):
        continue
    scanned += 1
    last_ts = None
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            for ln, line in enumerate(fh, 1):
                m = TS.search(line[:120])
                if m:
                    try:
                        last_ts = datetime.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H:%M:%S")
                    except ValueError:
                        get_logger(__name__).warning('[silent-except] scripts/danger_scan_this_cycle.py:L34 in <module>: ValueError 异常被静默吞掉，已留痕', exc_info=True)
                # 先剥离空列表片段再测 PAT（见 _EMPTY_LIST 注释）；
                # 只在含方括号的行做正则替代，避免对百万行日志无条件 sub 的性能损失
                probe = _EMPTY_LIST.sub("", line) if ("[" in line and "]" in line) else line
                if not PAT.search(probe):
                    continue
                if last_ts is None or last_ts < ANCHOR:
                    continue
                hits.setdefault(name, []).append((ln, last_ts.strftime("%m-%d %H:%M:%S"), line.strip()[:180]))
    except Exception as e:
        print(f"[skip] {name}: {e}")

print(f"== D 路危险标记（严格归属，锚点 {ANCHOR:%Y-%m-%d %H:%M:%S} 之后；扫描 {scanned} 个日志文件）==")
total = sum(len(v) for v in hits.values())
if total == 0:
    print("本轮危险标记命中: 0  → DANGER_CLEAN")
else:
    for name, items in sorted(hits.items()):
        print(f"\n--- {name} ({len(items)} 命中) ---")
        for ln, ts, txt in items[:20]:
            print(f"  L{ln} [{ts}] {txt}")
    print(f"\n本轮危险标记命中: {total}")
print(f"JSON={{\"anchor\": \"{ANCHOR:%Y-%m-%d %H:%M:%S}\", \"hits\": {total}, \"files\": {sorted(hits)}}}")
