"""D 路验证（严格版）：用「最近一条前导时间戳」归属每一行，仅统计本轮 22:00 之后的危险标记。

修复点：system.log 等累积文件无行内时间戳的 Traceback 行，不能用文件 mtime 归属，
必须用其上方最近一条带时间戳的日志行时间。
"""
import os
import re
from datetime import datetime
import logging

ROOT = r"F:\PL5"
LOGS = os.path.join(ROOT, "logs")
ANCHOR = datetime(2026, 9, 5, 22, 0, 0)

PAT = re.compile(r"OOM|MemoryError|Traceback|FAILED|leaked|CRITICAL", re.IGNORECASE)
TS = re.compile(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})")

hits = {}
scanned = 0
for name in sorted(os.listdir(LOGS)):
    path = os.path.join(LOGS, name)
    if not os.path.isfile(path):
        continue
    if not (name.endswith(".log") or name.endswith(".md") or name.endswith(".jsonl")):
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
                        logging.getLogger(__name__).warning('[silent-except] scripts/danger_scan_this_cycle.py:L34 in <module>: ValueError 异常被静默吞掉，已留痕', exc_info=True)
                        pass
                if not PAT.search(line):
                    continue
                if last_ts is None or last_ts < ANCHOR:
                    continue
                hits.setdefault(name, []).append((ln, last_ts.strftime("%m-%d %H:%M:%S"), line.strip()[:180]))
    except Exception as e:
        print(f"[skip] {name}: {e}")

print(f"== D 路危险标记（严格归属，锚点 {ANCHOR:%Y-%m-%d %H:%M} 之后；扫描 {scanned} 个日志文件）==")
total = sum(len(v) for v in hits.values())
if total == 0:
    print("本轮危险标记命中: 0  → DANGER_CLEAN")
else:
    for name, items in sorted(hits.items()):
        print(f"\n--- {name} ({len(items)} 命中) ---")
        for ln, ts, txt in items[:20]:
            print(f"  L{ln} [{ts}] {txt}")
    print(f"\n本轮危险标记命中: {total}")
