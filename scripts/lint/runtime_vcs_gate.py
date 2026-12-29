#!/usr/bin/env python3
"""CI gate: 禁止把运行态产物提交进版本库（``data/`` / ``models/`` 棘轮）。

为什么需要这一档
----------------
``.gitignore`` 的 ``/data/`` 与 ``/models/*`` 只对**未跟踪**文件生效。初始快照
``0c2e7ab`` 把 data/models 下若干文件纳入跟踪后，忽略规则对它们彻底失效，于是：

* ``data/archive/reports/email_*.html`` —— 370 份历史邮件正文（7.2 MB）；
* ``data/archive/fusion_trace.jsonl`` / ``raw_model_scores.jsonl`` —— 追加式台账；
* ``data/processed/tmp4jn8xoy0``、``*.bak_20260815150530`` —— 临时/备份残留；
* ``data/users.db`` —— 归档层 SQLite。

全部在版本库里，且**每次日循环都会产生新的同类文件**。2026-12-29 合并时为了不带入
运行态改动，必须逐条 ``git checkout <base> -- data models`` 手工回退（见
``merge_20261229_eve/MERGE_RECORD.md`` §3.3）—— 成本高且易漏。

与既有护栏的分工
----------------
* ``scripts/lint/runtime_restore_guard.py``：防「``git restore -- data models`` 抹掉
  当天运行态」（**误回滚**方向）；
* 本脚本：防「运行态产物进入提交」（**误入库**方向）。两者互补，不重叠。

判定口径
--------
1. 取 ``git ls-files`` 的**已跟踪**文件（只看 index，不看工作树未跟踪文件）；
2. 命中 ``DENY`` 规则 ⇒ 违规；命中 ``ALLOW``（``models/*.json`` 白名单、少量种子数据）
   优先放行；
3. 与 ``runtime_vcs_baseline.json`` 的历史欠账比对，**只减不增**：新增违规即 exit 1。

``.gitignore`` 中已记录「``models/*.json`` 白名单必须保留」（09-27 事故的唯一逐值
还原锚点），故 ``models/*.json`` 属 ALLOW，不在清理目标内 —— 本门禁只盯**新增**。

用法::

    python scripts/lint/runtime_vcs_gate.py --check      # CI 棘轮（只减不增）
    python scripts/lint/runtime_vcs_gate.py --report     # 只列现状，恒 exit 0
    python scripts/lint/runtime_vcs_gate.py --update-baseline
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import subprocess
import sys
from pathlib import Path

BASELINE = "scripts/lint/runtime_vcs_baseline.json"

#: 运行态产物：一旦入库就每期新增，且可用上游数据重生成
DENY_GLOBS = (
    "data/archive/reports/*.html",
    "data/archive/reports/**/*.html",
    "data/archive/*.jsonl",
    "data/**/*.jsonl",
    "data/**/tmp*",
    "data/processed/tmp*",
    "data/**/*.bak*",
    "data/**/*.log",
    "data/*.db",
    "data/**/*.db",
    "data/archive/*heartbeat*.json",
    "data/archive/audit_report.*",
    "models/*.pkl",
    "models/**/*.pkl",
    "models/*.bin",
    "models/**/*.bin",
    "models/cache/**",
    "models/feature_versions/**",
)

#: 有意入库的例外（.gitignore 白名单 / 采集种子 / 派生基线）
ALLOW_GLOBS = (
    "models/*.json",
    "data/raw/pl5_history.txt",
    "data/raw/backups/*.csv",
    "data/processed/pl5_processed.csv",
    "data/quality/cross_validation_report.json",
    "data/tech_collection/*.json",
    "data/archive/prediction_archive.json",
)


def _match(path: str, globs: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(path, g) for g in globs)


def classify(path: str) -> str:
    """返回 ``"allow"`` / ``"deny"`` / ``"ignore"``。

    **DENY 优先于 ALLOW**（fail-closed）：若某路径同时命中两边（例如
    ``models/*.json`` 的 ``*`` 在 fnmatch 语义下会跨越 ``/`` 命中
    ``models/feature_versions/latest.json``），按运行态处理，避免白名单过宽放行。
    """
    if _match(path, DENY_GLOBS):
        return "deny"
    if _match(path, ALLOW_GLOBS):
        return "allow"
    return "ignore"


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def tracked_files(root: Path) -> list[str]:
    """``git ls-files`` —— 只读 index，不触碰工作树。"""
    proc = subprocess.run(
        ["git", "ls-files", "-z", "data", "models"],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git ls-files 失败: {proc.stderr.strip()[:200]}")
    return [p for p in proc.stdout.split("\0") if p]


def scan(root: Path | None = None) -> dict:
    root = root or repo_root()
    files = tracked_files(root)
    denied = sorted(p for p in files if classify(p) == "deny")
    allowed = sorted(p for p in files if classify(p) == "allow")
    by_prefix: dict[str, int] = {}
    for p in denied:
        parts = p.split("/")
        key = "/".join(parts[:3]) if len(parts) > 3 else "/".join(parts[:2])
        by_prefix[key] = by_prefix.get(key, 0) + 1
    return {
        "tracked_total": len(files),
        "denied_total": len(denied),
        "allowed_total": len(allowed),
        "denied_by_prefix": dict(sorted(by_prefix.items(), key=lambda kv: -kv[1])),
        "denied": denied,
    }


def load_baseline(root: Path) -> dict:
    p = root / BASELINE
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def run_ratchet(root: Path | None = None, update: bool = False, report: bool = False) -> int:
    root = root or repo_root()
    cur = scan(root)
    if report:
        print(json.dumps({k: v for k, v in cur.items() if k != "denied"},
                         ensure_ascii=False, indent=2))
        print(f"denied 明细（前 20，共 {cur['denied_total']}）:")
        for p in cur["denied"][:20]:
            print(f"  {p}")
        return 0

    if update:
        payload = {
            "denied_total": cur["denied_total"],
            "denied_by_prefix": cur["denied_by_prefix"],
            "denied_paths": cur["denied"],
            "note": "运行态入库历史欠账基线（只减不增，按**路径集合**比对，不是仅比总数）。"
                    "清理后由 --update-baseline 重算，不得手工下调。",
        }
        (root / BASELINE).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"OK: baseline updated -> denied_total={cur['denied_total']}")
        return 0

    base = load_baseline(root)
    if not base:
        print(f"ERROR: 缺少基线 {BASELINE}（先跑 --update-baseline 固化当前值）")
        return 1
    known = set(base.get("denied_paths") or [])
    limit = int(base.get("denied_total", len(known)))
    new_paths = [p for p in cur["denied"] if p not in known]
    if new_paths:
        print(
            f"ERROR: 新增运行态产物入库 {len(new_paths)} 个"
            f"（当前 {cur['denied_total']} / 基线 {limit}）"
        )
        for p in new_paths[:30]:
            print(f"  新增: {p}")
        print(
            "\n修复：`git rm --cached <path>` 后把它加入 .gitignore（运行态可重生成，"
            "不应入库）；若确为种子数据，加入本脚本 ALLOW_GLOBS 并说明理由。"
        )
        return 1
    if cur["denied_total"] < limit:
        print(
            f"OK: 运行态入库 {cur['denied_total']} < 基线 {limit}"
            f"（已清理 {limit - cur['denied_total']}；跑 --update-baseline 固化）"
        )
        return 0
    print(f"OK: 运行态入库 {cur['denied_total']} == 基线（无新增路径）")
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--check", action="store_true", help="棘轮模式（CI）")
    ap.add_argument("--report", action="store_true", help="只输出现状")
    ap.add_argument("--update-baseline", action="store_true")
    args = ap.parse_args(argv[1:])
    try:
        return run_ratchet(update=args.update_baseline, report=args.report)
    except RuntimeError as exc:
        print(f"ERROR: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
