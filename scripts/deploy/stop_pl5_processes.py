#!/usr/bin/env python3
"""
停止 PL5 相关进程 - 安全精确匹配版（统一实现）
【V4.0】所有进程识别逻辑收敛到 src.utils.pl5_process_identity，
        彻底消除子串误杀外部 Python 进程的风险。

策略（详见 pl5_process_identity 文档）：
  1. 优先读取 PID 文件 logs/pl5_runtime.pid 中的 PID，逐一二次校验仍属本系统后终止；
  2. 兜底扫描发现其余本系统进程并终止；
  3. 绝不依赖命令行子串匹配，外部进程（pytest/jupyter/临时脚本等）不受影响。
"""

import argparse
import sys
from pathlib import Path

# 将项目根加入 sys.path，确保可导入 src.utils.pl5_process_identity
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.utils.pl5_process_identity import (  # noqa: E402
    get_pl5_processes,
)
from src.utils.pl5_process_identity import stop_pl5_processes as _stop  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="安全停止 PL5 进程")
    parser.add_argument(
        "--dry-run", action="store_true", help="仅列出将终止的进程，不实际终止（安全审计）"
    )
    args = parser.parse_args()

    if args.dry_run:
        print("[dry-run] 仅列出将终止的进程，不实际终止")
        stopped = _stop(dry_run=True)
        print(f"[dry-run] 将终止 {len(stopped)} 个 PL5 进程")
        return

    print("[1/3] 精确终止 PL5 相关进程（统一安全版）...")
    stopped = _stop()
    print(f"  已安全终止 {len(stopped)} 个 PL5 进程")

    print("[2/3] 验证状态...")
    remaining = get_pl5_processes()
    if remaining:
        print(f"  [警告] 仍有 {len(remaining)} 个 PL5 进程残留")
        for p in remaining:
            try:
                print(f"    PID={p.pid}: {' '.join(p.cmdline())[:120]}")
            except Exception as e:
                import sys as _sw
                print(f"[stop_pl5_processes.py:L55] 静默异常已留痕: {e!r}", file=_sw.stderr)
    else:
        print("  [确认] 无 PL5 相关进程残留")

    print("[3/3] 完成")


if __name__ == "__main__":
    main()
