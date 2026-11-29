#!/usr/bin/env python
"""登记一条预注册实验。

示例::

    python scripts/experiments/register_experiment.py \
        --id EXP-20261113-01 \
        --hypothesis "校准后的 Stacking 在 lockbox 上 log loss 优于当前生产" \
        --primary-metric log_loss \
        --owner algorithm \
        --status draft
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.evaluation.experiment_registry import (  # noqa: E402
    DEFAULT_REGISTRY,
    append_experiment,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="登记 PL5 预注册实验")
    parser.add_argument("--id", dest="experiment_id", required=True, help="实验 ID（EXP-...）")
    parser.add_argument("--hypothesis", required=True, help="可证伪假设")
    parser.add_argument("--primary-metric", default="log_loss", help="主指标（默认 log_loss）")
    parser.add_argument("--owner", required=True, help="负责人/角色")
    parser.add_argument(
        "--status",
        default="draft",
        choices=["draft", "running", "passed", "failed", "archived", "blocked"],
    )
    parser.add_argument("--data-window", default="", help="数据窗口（期号范围）")
    parser.add_argument("--sample-size", default="", help="样本量/功效说明")
    parser.add_argument("--decision-rule", default="", help="通过/不通过规则")
    parser.add_argument("--rollback", default="", help="回滚方式")
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    args = parser.parse_args(argv)

    record = {
        "experiment_id": args.experiment_id,
        "hypothesis": args.hypothesis,
        "primary_metric": args.primary_metric,
        "status": args.status,
        "owner": args.owner,
        "data_window": args.data_window,
        "sample_size": args.sample_size,
        "decision_rule": args.decision_rule,
        "rollback": args.rollback,
    }
    registry = append_experiment(record, path=args.registry)
    print(f"[registry] 已登记 {args.experiment_id}，当前共 {len(registry['experiments'])} 条")
    print(f"[registry] {args.registry}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
