#!/usr/bin/env python3
"""一次性审计运行器: 用科研平台四重门重新检验旧收益优化三变体, 归档并产出对照 manifest。

用法:
  venv/Scripts/python.exe scripts/_run_legacy_yield_audit.py            # 完整历史, 默认预算
  venv/Scripts/python.exe scripts/_run_legacy_yield_audit.py --tw 2000 --step 2000
"""

import argparse
import json
import sys

sys.path.insert(0, ".")

from src.research import legacy_yield_audit as L


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=8)
    ap.add_argument("--tw", "--train-window", dest="train_window", type=int, default=2000)
    ap.add_argument("--step", type=int, default=2000)
    ap.add_argument("--n-perm", dest="n_perm", type=int, default=0)
    ap.add_argument("--seed", type=int, default=20260805)
    ap.add_argument("--alpha", type=float, default=0.05)
    ap.add_argument("--recent", type=int, default=0)
    args = ap.parse_args()

    m = L.run_legacy_yield_audit(
        k=args.k,
        train_window=args.train_window,
        step=args.step,
        n_perm=args.n_perm,
        seed=args.seed,
        alpha=args.alpha,
        recent_periods=args.recent,
    )
    print(json.dumps(m, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
