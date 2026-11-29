# -*- coding: utf-8 -*-
"""独立离线 CLI（默认路径 A）。

⛔ 不进 ``task_train`` 主链、⛔ 不改任何既有生产 .py、
⛔ 不改任何配置 JSON/YAML、⛔ 不自动 commit / push（仓库无远端）。
产物只落 ``.tmp/``。

退出码：
  0 = 完成（含 ``NOT_ADMITTED`` 也返回 0，⛔ 不许用退出码伪装有提升）；
  2 = 阴性对照 FPR 越界禁准入；
  3 = 契约违规 / 阶段显式失败。
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.ssl_pretrain.config import (  # noqa: E402
    SSLContractViolation,
    SSLStageError,
    resolve_config,
)
from src.core.ssl_pretrain.stage import run_ssl_pretrain_stage  # noqa: E402

DEFAULT_CSV = "data/processed/pl5_processed.csv"
DEFAULT_REPORT_DIR = ".tmp/ssl_pretrain_20261106/"


def build_parser() -> argparse.ArgumentParser:
    """构造命令行参数解析器。"""
    parser = argparse.ArgumentParser(
        description=(
            "PL5 自监督预训练 · 独立离线量化对照（默认路径 A，不进主链）"
        )
    )
    parser.add_argument(
        "--csv", default=DEFAULT_CSV, help="只读 CSV 快照（默认 %(default)s）"
    )
    parser.add_argument(
        "--arm",
        choices=("off", "on", "both"),
        default="both",
        help="报告主臂标识；A/B 两臂始终同窗同数据同种子计算（默认 %(default)s）",
    )
    parser.add_argument(
        "--seed", type=int, default=20261106, help="固定随机种子（默认 %(default)s）"
    )
    parser.add_argument(
        "--report-dir",
        default=DEFAULT_REPORT_DIR,
        help="对照报告目录，必须落在 .tmp/ 下（默认 %(default)s）",
    )
    parser.add_argument(
        "--repeats",
        type=int,
        default=2000,
        help="阴性对照 / 阳性对照 MC 重复次数 N（默认 %(default)s，可减小便于快速验证）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI 主入口：返回退出码。"""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.repeats < 20:
        print(
            f"[契约违规] --repeats 需 ≥ 20，实际={args.repeats}；"
            "阴性对照 MC 样本量不足以给 [α−3SE, α+3SE] 判定",
            file=sys.stderr,
        )
        return 3

    # 抑制既有守护监控的 INFO 逐透镜日志，保证 stdout 只有量化结果表。
    # ⛔ 静默必须**可复原**：``main()`` 可被同进程调用（测试 / 编排），
    # 裸 ``logging.disable`` 不复原会让调用方此后所有 INFO 永久静默
    # （与 ``stage.py::_run_active`` 同一修复模式）。
    previous_disable = logging.root.manager.disable
    logging.disable(logging.INFO)
    try:
        env = dict(os.environ)
        env["PL5_SSL_PRETRAIN"] = "1"
        env["PL5_SSL_SEED"] = str(args.seed)
        env["PL5_SSL_AB_ARM"] = args.arm
        env["PL5_SSL_REPORT_DIR"] = args.report_dir

        try:
            config = resolve_config(env=env)
            config = replace(config, repeats=args.repeats)
            result = run_ssl_pretrain_stage(config, args.csv)
        except SSLContractViolation as exc:
            print(f"[契约违规] {exc}", file=sys.stderr)
            return 3
        except SSLStageError as exc:
            print(f"[阶段失败] {exc}", file=sys.stderr)
            return 3

        if not result.active:
            print(
                "OFF ARM (总开关关闭): 未读数据、未 import 重模块、"
                "online_delta_s=0.0"
            )
            print(result.message)
            return 0

        report = result.control_report
        print(report.render_text())
        print()
        print(f"[产物] 对照报告 JSON : {result.report_path}")
        print(
            "[产物] 对照报告 TXT  : "
            f"{Path(result.report_path).with_name('control_report.txt')}"
        )
        proof = report.verification.get("equivalence_proof", {})
        print(
            "[凭证] off 臂 AST 等价性: "
            f"{proof.get('verdict')} | "
            f"自检变异注入 PASS={proof.get('selftest_pass')} | "
            f"既有生产 .py 零改动={proof.get('production_files_unchanged')}"
        )
        print(
            f"[阶段] active={result.active} "
            f"elapsed_offline_s={result.elapsed_offline_s:.4f} "
            f"online_delta_s={result.online_delta_s:.4f} "
            f"verdict={result.verdict} exit_code={result.exit_code}"
        )
        return int(result.exit_code)
    finally:
        logging.disable(previous_disable)


if __name__ == "__main__":
    raise SystemExit(main())
