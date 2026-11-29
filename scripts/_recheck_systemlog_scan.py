"""复检用：扫描 logs/system.log(.1) 在指定窗口内的告警与打点（只读）。

用法:
    venv/Scripts/python.exe scripts/_recheck_systemlog_scan.py \
        --since "2026-10-07 22:20" --until "2026-10-08 04:20"
（默认取「昨天 22:20 → 今天 04:20」，即一个日循环夜晚窗口）
"""
import argparse
import re
from datetime import datetime, timedelta

_ap = argparse.ArgumentParser()
_ap.add_argument("--since", default="")
_ap.add_argument("--until", default="")
_a = _ap.parse_args()
_today = datetime.now()
if _a.since and _a.until:
    WIN_START = datetime.strptime(_a.since, "%Y-%m-%d %H:%M")
    WIN_END = datetime.strptime(_a.until, "%Y-%m-%d %H:%M")
else:
    WIN_START = (_today - timedelta(days=1)).replace(hour=23, minute=21, second=0, microsecond=0)
    WIN_END = _today.replace(hour=4, minute=20, second=0, microsecond=0)
print(f"窗口: {WIN_START} ~ {WIN_END}")

TS_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})")


def read_lines(path):
    out = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                out.append(line.rstrip("\n"))
    except FileNotFoundError:
        pass
    except OSError as exc:
        print("READ FAIL", path, exc)
    return out


KEYS = {
    # system.log 同时存在三种格式：① PL5 处理器 `2026-.. | ERROR    | name |`
    # ② 标准 logging `name - ERROR - msg` ③ 带毫秒的标准 logging
    # `2026-..,123 |  WARNING | name |`（级别两侧空格数不定）。只匹配一种会漏报
    # （O-52 首版踩坑：3 条 ERROR 全漏；10-09 复检又漏 3 条 WARNING：
    # C++ 核心回退 ×2、[重列名] ×1），故级别类一律用正则 `\|\s*LEVEL\s*\|`。
    # 约定：以 "re:" 前缀开头的模式按正则 search，其余按子串 `in` 匹配。
    "ERROR": ("re:\\|\\s*ERROR\\s*\\|", " - ERROR - "),
    "WARNING": ("re:\\|\\s*WARNING\\s*\\|", " - WARNING - "),
    "CRITICAL": ("re:\\|\\s*CRITICAL\\s*\\|", " - CRITICAL - "),
    "TOPK-MARGIN": "[TOPK-MARGIN]",
    "COPULA-RAMP": "[COPULA-RAMP]",
    "PATTERN-SCAN": "[O-29][PATTERN-SCAN]",
    "PATTERN-EXHAUSTED": "[O-29][PATTERN-EXHAUSTED]",
    "O35-MARGIN": "[O-35]",
    "SSWITCH": "S-SWITCH",
    "INNER-FAILED": "[INNER-FAILED]",
    "INNER-DEGRADED": "[INNER-DEGRADED]",
}

counts = {k: 0 for k in KEYS}
samples = {k: [] for k in KEYS}
in_win = 0
total = 0

for path in ["logs/system.log", "logs/system.log.1"]:
    for line in read_lines(path):
        total += 1
        m = TS_RE.match(line)
        if not m:
            continue
        ts = datetime(*[int(g) for g in m.groups()])
        if not (WIN_START <= ts <= WIN_END):
            continue
        in_win += 1
        if "[LightGBM]" in line:
            continue
        for k, pat in KEYS.items():
            pats = (pat,) if isinstance(pat, str) else pat
            if any(
                (re.search(p[3:], line) if p.startswith("re:") else p in line)
                for p in pats
            ):
                counts[k] += 1
                if len(samples[k]) < 3:
                    samples[k].append(line[:220])

print("total lines", total, "in-window", in_win)
for k in KEYS:
    print("%-18s %d" % (k, counts[k]))
    for s in samples[k]:
        print("      |", s)
