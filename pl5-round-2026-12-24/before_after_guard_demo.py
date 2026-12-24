#!/usr/bin/env python3
"""契约降级守卫「上线前 / 上线后」对照实验（可复现，2026-12-24）。

目的：把「锁缺失 ⇒ 日循环把 select_top 从 171 改写成 50」这件事从代码推断变成
可执行证据，并证明本轮守卫（``src/core/features/contract_lock_guard.py``）在
同一输入下会拒绝写入。

做法（全程在临时目录，绝不碰生产 models/）：
  1. 从仓库 ``models/best_feature_config.json`` 复制出「上线前」的落盘状态（171）；
  2. 模拟动态特征验证的胜者载荷（select_top=50，即 2026-12-22 实跑的 cross_rfe_50）；
  3. 走「上线前」路径：直接 json.dump 覆写 → 观察 171 变成 50；
  4. 回到 171，走「上线后」路径：contract_lock_guard.write_best_feature_config
     → 观察写入被拒、文件仍是 171、判定与台账有留痕。

用法：
    python before_after_guard_demo.py [--repo /path/to/pl5-work]
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

DEFAULT_REPO = Path(__file__).resolve().parents[2] / "pl5-work"


def _dump(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _top(path: Path) -> int | None:
    return (json.loads(path.read_text(encoding="utf-8")).get("best_config") or {}).get("select_top")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=str(DEFAULT_REPO))
    args = ap.parse_args()
    repo = Path(args.repo)
    if not (repo / "src").exists():
        print(f"仓库路径无效: {repo}")
        return 2
    sys.path.insert(0, str(repo))

    from src.core.features import contract_lock_guard as guard

    src_conf = repo / "models" / "best_feature_config.json"
    original = json.loads(src_conf.read_text(encoding="utf-8"))
    tmp = Path(tempfile.mkdtemp(prefix="pl5_guard_demo_"))
    models = tmp / "models"
    logs = tmp / "logs"
    models.mkdir()
    logs.mkdir()

    winner_payload = {
        "best_config": {"select_top": 50, "feature_selection_method": "rfe",
                        "feature_groups": {}},
        "validation_history": [{"note": "2026-12-22 实跑胜者 cross_rfe_50（准确率 0.83）"}],
        "last_updated": "2026-12-24T15:10:00+08:00",
    }

    print("=" * 78)
    print("输入：生产落盘契约 select_top =", _top(src_conf), "（RFE 锁定 171 列）")
    print("输入：动态验证候选胜者 select_top =", winner_payload["best_config"]["select_top"])
    print("输入：models/feature_versions/CONTRACT_LOCK.json 是否存在 =",
          (repo / "models" / "feature_versions" / "CONTRACT_LOCK.json").exists())
    print("-" * 78)

    # ---------- 上线前：直接覆写 ----------
    for d in (models, logs):
        shutil.copy(src_conf, d / "best_feature_config.json")
    for d in (logs, models):  # 与旧 _save_feature_config 的目录顺序一致
        _dump(d / "best_feature_config.json", winner_payload)
    before = _top(models / "best_feature_config.json")
    print(f"[上线前] 旧路径（json.dump 覆写）→ models/best_feature_config.json = {before}"
          f"  {'（171 被改写）' if before != 171 else ''}")

    # ---------- 上线后：走守卫 ----------
    for d in (models, logs):
        shutil.copy(src_conf, d / "best_feature_config.json")
    decision = guard.write_best_feature_config(
        winner_payload,
        config_dirs=[logs, models],
        models_dir=models,
        source="dynamic_validation",
        decision_log=tmp / "decisions.jsonl",
    )
    after = _top(models / "best_feature_config.json")
    print(f"[上线后] 守卫路径（write_best_feature_config）→ = {after}"
          f"  written={decision.written} reason={decision.reason}")
    print(f"         现有契约 {decision.existing_select_top} / 候选 {decision.candidate_select_top}")
    ledger = tmp / "decisions.jsonl"
    if ledger.exists():
        for line in ledger.read_text(encoding="utf-8").splitlines():
            print("         台账:", line)
    print("-" * 78)
    ok = (before == 50 and after == 171 and decision.written is False)
    print("结论：上线前 171→50（事故形态复现）；上线后保持 171（写入被拒并留痕）。",
          "PASS" if ok else "FAIL")
    print("=" * 78)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
