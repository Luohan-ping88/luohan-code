#!/usr/bin/env python3
"""配置结构门（config/*.json 的单一 schema 棘轮）。

背景：此前 23 个配置没有任何结构约束，删键/改类型只有运行期才炸
（上一轮 P0-2 特征配置双源漂移即此模式）。本门把结构变成可执行断言：

* ``--snapshot``：从当前文件推导基线（``config_schema_baseline.json``），评审后入库；
* ``--check``（CI 默认）：逐文件比对基线 —— **缺键 / 类型变更 = 失败**，
  新增键只提示（打印但退出码 0），JSON 解析失败一律失败。

额外叠加**手写不变量**（比自动推导更强的业务约束），只登记最关键的几条：
`scheduler_config_v8` 的时间字段必须是 ``HH:MM`` 字符串、
`stage_budgets` 必须含 evaluation/feature_experiments 且 target_minutes > 0。

用法：
    python scripts/lint/config_schema_gate.py --check
    python scripts/lint/config_schema_gate.py --snapshot
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.utils.config_schema import derive_schema, validate  # noqa: E402

BASELINE = ROOT / "scripts" / "lint" / "config_schema_baseline.json"
CONFIG_DIR = ROOT / "config"
TIME_RE = re.compile(r"^\d{2}:\d{2}$")


def config_files() -> list[Path]:
    return sorted(p for p in CONFIG_DIR.glob("*.json") if p.is_file())


def invariant_errors(name: str, payload) -> list[str]:
    """手写不变量：自动推导看类型，这里看「业务上必须成立」的语义。"""
    errs: list[str] = []
    if name.endswith("scheduler_config_v8.json"):
        time_keys = (
            "data_fetch_time", "evaluation_time", "optimization_start", "training_start",
            "training_deadline", "email_send_time", "final_prediction_time",
        )
        for key in time_keys:
            if key not in payload:
                continue
            v = payload[key]
            if not (isinstance(v, str) and TIME_RE.match(v)):
                errs.append(f"{name}.{key}: {v!r} 不是 HH:MM")
        budgets = payload.get("stage_budgets")
        if not isinstance(budgets, dict):
            errs.append(f"{name}.stage_budgets: 缺失或非对象（P2-1 阶段预算）")
        else:
            for stage in ("evaluation", "feature_experiments"):
                sec = budgets.get(stage)
                if not isinstance(sec, dict):
                    errs.append(f"{name}.stage_budgets.{stage}: 缺失")
                    continue
                tgt = sec.get("target_minutes")
                if not (isinstance(tgt, (int, float)) and tgt > 0):
                    errs.append(f"{name}.stage_budgets.{stage}.target_minutes: 必须 > 0")
    if name.endswith("workflow_config.json"):
        if not isinstance(payload.get("enabled"), bool):
            errs.append(f"{name}.enabled: 必须为 bool")
    return errs


def snapshot() -> int:
    base: dict[str, dict] = {}
    for path in config_files():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"[config_schema_gate] FAIL 解析失败 {path.name}: {exc}")
            return 1
        base[path.name] = derive_schema(payload)
    BASELINE.write_text(json.dumps(base, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[config_schema_gate] snapshot -> {BASELINE.relative_to(ROOT)} ({len(base)} 个文件)")
    return 0


def check() -> int:
    if not BASELINE.exists():
        print(f"[config_schema_gate] FAIL 基线缺失: {BASELINE.relative_to(ROOT)}（先 --snapshot）")
        return 1
    base = json.loads(BASELINE.read_text(encoding="utf-8"))
    failures: list[str] = []
    notices: list[str] = []
    files = config_files()
    names = {p.name for p in files}
    for missing in sorted(set(base) - names):
        failures.append(f"{missing}: 基线登记的文件已不存在（删配置必须同步评审基线）")

    for path in files:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            failures.append(f"{path.name}: JSON 解析失败: {exc}")
            continue
        schema = base.get(path.name)
        if schema is None:
            notices.append(f"{path.name}: 未登记的新配置文件（--snapshot 入库后可受门控）")
        else:
            errs, notes = validate(payload, schema, name=path.name)
            failures.extend(errs)
            notices.extend(notes)
        for msg in invariant_errors(path.name, payload):
            failures.append(msg)

    print(f"[config_schema_gate] 扫描 {len(files)} 个 config/*.json")
    if notices:
        print(f"  · 提示 {len(notices)} 条：")
        for n in notices[:20]:
            print(f"    - {n}")
    if failures:
        print(f"\n[config_schema_gate] BLOCK: {len(failures)} 处结构违规")
        for f in failures[:40]:
            print(f"  - {f}")
        print("  修复：补回键/改回类型；确需变更结构则 --snapshot 更新基线并在评审中说明。")
        return 1
    print("[config_schema_gate] PASS（无缺键、无类型漂移、不变量成立）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="config/*.json 结构门（schema 棘轮）")
    ap.add_argument("--check", action="store_true", help="运行校验（CI）")
    ap.add_argument("--snapshot", action="store_true", help="从当前配置重建基线")
    args = ap.parse_args()
    if args.snapshot:
        return snapshot()
    if args.check:
        return check()
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
