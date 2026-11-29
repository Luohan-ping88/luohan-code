#!/usr/bin/env python
"""混合编码日志读取器（只读）。

背景（O-16）：launcher 以 UTF-8 重定向写出 daily_cycle_run_*.log，但主链
legacy ``setup_logging()`` 的裸 ``StreamHandler()`` 在 Windows 上绑定 cp936 的
sys.stderr —— 同一个日志文件里因此同时存在 UTF-8 行与 GBK 行。
用单一编码整体解码必然出现「一边正常、一边乱码」，故这里逐行解码回退。

解码顺序（**不可颠倒**）：utf-8 → gbk → utf-8/errors="replace"
    GBK 的双字节空间几乎能解释任意字节序列，若放在 utf-8 之前，会把真正的
    UTF-8 中文行二次解成「涓㈠純」式乱码且**不抛异常**，属于静默错误。

用法：
    python scripts/log_reader_mixed.py <日志文件> <正则>
    python scripts/log_reader_mixed.py <日志文件> <正则> --stats   # 额外统计解码分布

输出：``行号 行内容``（1 起编号）。只读，不写任何文件。
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
from pathlib import Path

logger = logging.getLogger("PL5.scripts.log_reader_mixed")
logger.addHandler(logging.NullHandler())

# 解码回退链：utf-8 必须最先，gbk 次之（见模块 docstring）
_DECODE_CHAIN = ("utf-8", "gbk")


def decode_line(raw: bytes) -> tuple[str, str]:
    """逐行解码回退。

    返回 ``(文本, 命中的编码名)``；全部失败时返回 ``("utf-8/replace", ...)``
    形态的编码名 ``"undecodable"``。
    """
    for enc in _DECODE_CHAIN:
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
        except (LookupError, TypeError) as exc:
            # 编解码器不可用/参数类型异常 —— 属环境问题，留痕后继续回退
            logger.debug("[log_reader_mixed] codec %s unusable: %s", enc, exc)
            continue
    return raw.decode("utf-8", errors="replace"), "undecodable"


def scan_file(
    path: Path,
    pattern: re.Pattern[str] | None = None,
) -> tuple[list[tuple[int, str]], dict[str, int]]:
    """扫描文件。

    返回 ``([(行号, 行内容), ...], {"utf-8": n, "gbk": n, "undecodable": n, "total": n})``。
    只读打开，不写任何文件。
    """
    stats = {"utf-8": 0, "gbk": 0, "undecodable": 0, "total": 0}
    hits: list[tuple[int, str]] = []
    with open(path, "rb") as fh:
        for lineno, raw in enumerate(fh, start=1):
            text, enc = decode_line(raw.rstrip(b"\r\n"))
            stats[enc] = stats.get(enc, 0) + 1
            stats["total"] += 1
            if pattern is None or pattern.search(text):
                hits.append((lineno, text))
    return hits, stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="混合编码日志读取器（utf-8 优先、gbk 回退），只读"
    )
    parser.add_argument("logfile", help="日志文件路径")
    parser.add_argument("regex", help="行过滤正则")
    parser.add_argument(
        "--stats",
        action="store_true",
        help="额外输出解码命中分布（utf-8 / gbk / undecodable / total）",
    )
    args = parser.parse_args(argv)

    path = Path(args.logfile)
    if not path.is_file():
        print(f"[ERROR] 文件不存在: {path}", file=sys.stderr)
        return 2

    try:
        compiled = re.compile(args.regex)
    except re.error as exc:
        print(f"[ERROR] 正则非法: {exc}", file=sys.stderr)
        return 2

    try:
        hits, stats = scan_file(path, compiled)
    except OSError as exc:
        print(f"[ERROR] 读取失败: {exc}", file=sys.stderr)
        return 1

    for lineno, text in hits:
        print(f"{lineno} {text}")

    if args.stats:
        print(
            "[STATS] utf8=%d gbk=%d undecodable=%d total=%d"
            % (stats["utf-8"], stats["gbk"], stats["undecodable"], stats["total"])
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
