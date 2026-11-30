"""独立运行信号门控扫描（周刷新用）。

调用 src.core.adaptive.signal_gate.run_signal_gate_sweep 完成:
  构造历史对 -> 条件化 FDR 检验 -> 置换门 -> 写 ledger + state。

无模型训练、秒级完成，可在任意空闲窗口运行；供周自动化刷新
models/signal_gate_state.json（当前会长期陈旧，如 2026-08-14 后未更新）。
"""

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
os.environ.setdefault("LOKY_MAX_CPU_COUNT", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "1")

from src.core.adaptive.signal_gate import run_signal_gate_sweep  # noqa: E402


def main() -> int:
    t0 = time.time()
    result = run_signal_gate_sweep({})
    bc = result.get("best_cell") or {}
    print(
        f"[signal_gate_sweep] verdict={result.get('verdict')} "
        f"fdr_edge={result.get('fdr_edge')} "
        f"perm_passed={result.get('perm', {}).get('perm_passed')} "
        f"n_periods={result.get('n_periods')} n_cells={result.get('n_cells')}"
    )
    if bc:
        print(
            f"[signal_gate_sweep] best_cell: pos={bc.get('position')} "
            f"tau={bc.get('threshold')} n={bc.get('n')} k={bc.get('k')} "
            f"rate={bc.get('rate')} coverage={result.get('coverage')} "
            f"flagged_hit_rate={result.get('flagged_hit_rate')}"
        )
    print(f"[signal_gate_sweep] 完成, 耗时 {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
