#!/usr/bin/env python
"""
PL5 巡检内存门控（规范化口径）。

【已拍板口径，覆盖早期字面"可用>80%"误读】
  - 语义：与训练内存门一致，使用"已用内存百分比"。
  - 阈值：已用 > 85% 才拦截（THRESHOLD=85.0，较训练门 80% 上调）。
  - 原因：本机仅 ~7.9GB 内存，长期"可用"仅 ~16%，若按字面"可用>80%拦截"
         则永远不拦截，门控形同虚设；且会与训练门语义冲突。

输出 JSON 到 stdout，并通过退出码告知调用方：
  退出码 0 = 放行(PROCEED)       巡检继续
  退出码 2 = 拦截(BLOCK)         巡检停止（不强行跑）

用法（巡检 step0）：
  venv/Scripts/python.exe scripts/memory_gate_check.py
  if [ $? -ne 0 ]; then echo "内存门拦截，巡检停止"; exit 0; fi
"""
import json
import sys

import psutil

THRESHOLD = 85.0  # 已用内存百分比阈值（上限，>此值才拦截）


def main() -> int:
    mem = psutil.virtual_memory()
    used_pct = float(mem.percent)            # 已用百分比（psutil 直接给出）
    avail_pct = mem.available / mem.total * 100.0

    info = {
        "used_pct": round(used_pct, 2),
        "available_pct": round(avail_pct, 2),
        "total_gb": round(mem.total / (1024 ** 3), 1),
        "available_gb": round(mem.available / (1024 ** 3), 1),
        "threshold": THRESHOLD,
        "semantics": "used_pct > threshold -> BLOCK (与训练门一致, 阈值上调至 85%)",
    }

    if used_pct > THRESHOLD:
        info["decision"] = "BLOCK"
        info["reason"] = (
            f"已用内存 {used_pct:.1f}% > 阈值 {THRESHOLD:.0f}%，触发内存门拦截，"
            f"巡检停止（不强行跑，避免 OOM）"
        )
        print(json.dumps(info, ensure_ascii=False))
        return 2

    info["decision"] = "PROCEED"
    info["reason"] = f"已用内存 {used_pct:.1f}% <= 阈值 {THRESHOLD:.0f}%，放行"
    print(json.dumps(info, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
