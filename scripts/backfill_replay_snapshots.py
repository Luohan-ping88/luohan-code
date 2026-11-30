#!/usr/bin/env python3
r"""
F1 历史回补：archive(权威命中源) 候选 → 经验回放台账无快照期补写预测快照
=====================================================================
背景（docs/audit/计算精度排查_20260920.md）：
  - 台账 prediction_records.jsonl 中 kind="prediction" 快照仅 21/178 期，
    hit_results（命中源=archive）与之不同源；补写后行内
    per_strategy_topk / per_model_topk 与 hit_results 同源（archive）。
  - 仅补"台账无快照"的期，已有快照期（含 2026232/2026234 候选漂移两期）
    保持 append-only 诚实不动，避免重复计数（merit_ledger 按 target_period 聚合）。

【F2-3 扩展·2026-09-21】
  - 新增 `--from-gate`：直接消费 `logs/experience_replay/replay_gate.json` 的 `missing`
    清单（F2-2 覆盖率舱门输出），只回补缺口期 → 形成 F2-2→F2-3 闭环。
  - 新增 `backfill_ledger.jsonl`（append-only 审计台账）：逐期记录
    {ts, period, action, source, run_id, ok, dry_run}，回答「谁在何时补了哪期、成没成」。
  - 回补记录 `extra` 增 `backfilled=True` / `backfill_ts` / `backfill_source`（**只增字段**，
    不改 kind="prediction" → merit_ledger 按目标期聚合语义不变）。

用法：
  python scripts/backfill_replay_snapshots.py                 # 全量实际回补
  python scripts/backfill_replay_snapshots.py --dry-run       # 只统计不下发
  python scripts/backfill_replay_snapshots.py --from-gate     # 只补 replay_gate.missing
  python scripts/backfill_replay_snapshots.py --from-gate --dry-run
幂等：重复执行只跳过已补期。
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

# [P0-bootstrap 2026-10-04] src 导入移至引导后（零行为变更，仅位置调整）
from src.core.utils.logger import get_logger  # noqa: E402  # O-32 补全：统一 PL5 命名空间

log = get_logger(__name__)

from src.core.learning.experience_replay import (  # noqa: E402
    record_prediction,
)

POS = ("wan", "qian", "bai", "shi", "ge")
ARCHIVE_PATH = _ROOT / "data" / "archive" / "prediction_archive.json"
REPLAY_PATH = _ROOT / "logs" / "experience_replay" / "prediction_records.jsonl"
GATE_PATH = _ROOT / "logs" / "experience_replay" / "replay_gate.json"
LEDGER_PATH = _ROOT / "logs" / "experience_replay" / "backfill_ledger.jsonl"


def _now_iso() -> str:
    try:
        from src.core.utils.time_utils import now_utc8

        return now_utc8().isoformat(timespec="seconds")
    except Exception:
        return datetime.now().isoformat(timespec="seconds")


def _append_ledger(entry: dict) -> None:
    """append-only 审计台账（失败不抛，绝不阻断回补主流程）。"""
    try:
        LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(LEDGER_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception as e:  # P2：台账写失败不影响回补
        log.warning(f"backfill_ledger 写入失败(不影响回补): {e!r}")


def _read_gate_missing() -> list[int]:
    """读取 F2-2 覆盖率舱门的 missing 清单（升序去重）。"""
    try:
        gate = json.loads(GATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    out: list[int] = []
    for p in gate.get("missing") or []:
        try:
            out.append(int(p))
        except (TypeError, ValueError):
            continue
    return sorted(set(out))



def _existing_snapshot_periods() -> set[int]:
    tps: set[int] = set()
    if not REPLAY_PATH.exists():
        return tps
    for line in REPLAY_PATH.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except Exception:
            continue
        if r.get("kind") == "prediction" and r.get("target_period") is not None:
            tps.add(int(r["target_period"]))
    return tps


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="只统计，不写入台账")
    ap.add_argument(
        "--from-gate",
        action="store_true",
        help="只回补 replay_gate.json 的 missing 缺口期（F2-2→F2-3 闭环）",
    )
    args = ap.parse_args()

    if not ARCHIVE_PATH.exists():
        log.error(f"archive 不存在: {ARCHIVE_PATH}")
        return 2

    arch = json.loads(ARCHIVE_PATH.read_text(encoding="utf-8"))
    existing = _existing_snapshot_periods()

    if args.from_gate:
        gate_missing = _read_gate_missing()
        log.info(f"--from-gate：replay_gate.missing={gate_missing}")
        if not gate_missing:
            log.info("无缺口期（gap-free），无需回补")
            if not args.dry_run:
                _append_ledger({
                    "ts": _now_iso(), "action": "gate_no_missing",
                    "source": "replay_gate", "ok": True, "dry_run": False,
                })
            return 0
        gate_set = set(gate_missing)
        if isinstance(arch, dict):
            def _per_of(r):
                try:
                    return int(r.get("period"))
                except (TypeError, ValueError, AttributeError):
                    return None
            arch = {k: r for k, r in arch.items() if _per_of(r) in gate_set}

    log.info(f"archive 期数={len(arch)}，台账已有快照期数={len(existing)}")

    n_backfilled = n_skip_has_snapshot = n_skip_not_reconciled = n_fail = 0
    drift_periods = []
    for key, rec in arch.items():
        try:
            per = rec.get("period")
            if per is None:
                continue
            per = int(per)
            if not (rec.get("reconciled") and rec.get("hits") and rec.get("actual")):
                n_skip_not_reconciled += 1
                continue
            if per in existing:
                n_skip_has_snapshot += 1
                continue
            _apreds = rec.get("predictions") or {}
            _ens = {p: ((_apreds.get(p) or {}).get("top_k") or []) for p in POS}
            _pmod = {p: ((_apreds.get(p) or {}).get("model_top_k") or {}) for p in POS}
            _pc = None
            try:
                # 【口径修复 2026-09-20】优先 fused_probs（未归一 top-8 真实概率和）；
                # probabilities 为 top-8 重归一化（和恒≈1）作分数退化无区分度。
                _sums = []
                for p in POS:
                    _fp = (_apreds.get(p) or {}).get("fused_probs") or []
                    if len(_fp) >= 10:
                        _sums.append(sum(sorted(_fp, reverse=True)[:8]))
                    elif (_apreds.get(p) or {}).get("probabilities"):
                        _sums.append(sum((_apreds.get(p) or {}).get("probabilities")))
                if len(_sums) == 5:
                    _pc = {
                        "mean8": round(sum(_sums) / 5, 6),
                        "min8": round(min(_sums), 6),
                        "prod8": round(_sums[0] * _sums[1] * _sums[2] * _sums[3] * _sums[4], 6),
                    }
            except Exception:
                _pc = None
            if not _ens.get("wan"):
                n_skip_not_reconciled += 1  # 无 predictions 视为不可回补
                continue
            if args.dry_run:
                n_backfilled += 1
                continue  # dry-run 全程零副作用（不写快照、不写 ledger）
            _run_id = f"backfill-{per}"
            ok = record_prediction(
                run_id=_run_id,
                cycle=str(rec.get("reconciled_at", ""))[:10] or "unknown",
                target_period=per,
                used_features={"source": "archive_reconcile"},
                per_strategy_topk={"ensemble": _ens},
                per_model_topk=_pmod,
                period_confidence=_pc,
                # 【F2-3】只增字段，不改 kind：merit_ledger 按目标期聚合语义不变
                extra={
                    "candidate_source": "archive_reconcile",
                    "backfilled": True,
                    "backfill_ts": _now_iso(),
                    "backfill_source": "from_gate" if args.from_gate else "full_archive",
                },
            )
            if ok:
                n_backfilled += 1
                existing.add(per)
            else:
                n_fail += 1
                log.warning(f"补快照失败: {per}")
            _append_ledger({
                "ts": _now_iso(), "period": per, "action": "backfill",
                "source": "from_gate" if args.from_gate else "full_archive",
                "run_id": _run_id, "ok": bool(ok), "dry_run": False,
            })
            if per in (2026232, 2026234):  # 已知候选漂移两期（保留，仅标注）
                drift_periods.append(per)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            n_fail += 1
            log.warning(f"回补异常 {key}: {e!r}")

    log.info(
        f"完成: 回补={n_backfilled} 已有快照跳过={n_skip_has_snapshot} "
        f"未对账/无候选跳过={n_skip_not_reconciled} 失败={n_fail}"
    )
    if drift_periods:
        log.info(f"候选漂移既有期(保留不重写): {sorted(set(drift_periods))}")
    if not args.dry_run:
        _append_ledger({
            "ts": _now_iso(), "action": "backfill_summary",
            "source": "from_gate" if args.from_gate else "full_archive",
            "backfilled": n_backfilled,
            "skip_has_snapshot": n_skip_has_snapshot,
            "skip_not_reconciled": n_skip_not_reconciled,
            "fail": n_fail, "ok": n_fail == 0, "dry_run": False,
        })
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
