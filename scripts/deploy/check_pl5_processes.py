#!/usr/bin/env python3
"""
PL5 进程存在性检查（统一实现，供启动/停止脚本调用）
【V4.0】委托 src.utils.pl5_process_identity，避免 .bat 内联重复子串匹配。

退出码：
  默认（无参数）：发现 PL5 进程 -> 1，未发现 -> 0
  --expect-running：发现 >=1 个 PL5 进程 -> 0，否则 -> 1
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from src.utils.pl5_process_identity import get_pl5_processes  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--expect-running", action="store_true", help="期望本系统进程正在运行（用于启动后校验）"
    )
    args = ap.parse_args()

    procs = get_pl5_processes()
    for p in procs:
        try:
            print(f"  PID={p.pid}: {' '.join(p.cmdline())[:120]}")
        except Exception:
            print(f"  PID={p.pid}: <无法读取命令行>")

    if args.expect_running:
        if procs:
            print(f"[OK] 守护进程启动成功！发现 {len(procs)} 个PL5进程")
            sys.exit(0)
        else:
            print("[错误] 守护进程启动失败，未检测到 PL5 进程")
            sys.exit(1)
    else:
        if procs:
            print(f"[警告] 发现 {len(procs)} 个PL5进程已在运行")
            sys.exit(1)
        else:
            print("[OK] 未发现PL5进程在运行")
            sys.exit(0)


if __name__ == "__main__":
    main()
