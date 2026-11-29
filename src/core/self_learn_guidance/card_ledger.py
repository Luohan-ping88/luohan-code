"""src/core/self_learn_guidance/card_ledger.py

SG-02 并发安全原子台账：``logs/direction_cards/<date>.jsonl`` + 汇总
``logs/direction_cards_latest.json``，含 ``rejected`` 行。

设计要点（§7 共享约定）：
  - 全部落盘走 ``atomic_write_json``（整文件重写），天然容忍 scheduler 多 logger
    交错写共享 JSON（参考 auto_scheduler_v8.py:895 并发写约定）。
  - 被拒卡同样留 ``rejected`` 行（含原因），不得静默丢弃。
  - 内容级去重：同 ``card_id`` 只保留一条 accepted（rejected 保留留痕）。
"""
from __future__ import annotations

import json
import logging  # noqa: F401  # O-32 保留历史导入
from typing import Any

from src.core.config import LOGS_DIR
from src.core.self_learn_guidance.direction_card import DirectionCard
from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)

_LEDGER_DIR = LOGS_DIR / "direction_cards"


def _date_str(d: str | None = None) -> str:
    return d or now_utc8().strftime("%Y%m%d")


def write_card(
    card: Any,
    rejected: bool = False,
    reject_reason: str = "",
    date: str | None = None,
) -> dict:
    """原子写一张卡到当日 jsonl + 汇总 latest.json。

    Args:
        card: DirectionCard 实例或已 to_dict 的 dict。
        rejected: True 时写 rejected 行（不静默丢弃）。
        reject_reason: 拒收原因（rejected=True 时填写）。
        date: 记账日期（默认今天）。

    Returns:
        dict: 写入的台账条目（含 status / card / reject_reason）。
    """
    d = _date_str(date)
    record = card.to_dict() if isinstance(card, DirectionCard) else dict(card)
    entry = {
        "ts": now_utc8().isoformat(),
        "status": "rejected" if rejected else "accepted",
        "card": record,
    }
    if rejected:
        entry["reject_reason"] = reject_reason

    _append_jsonl(d, entry)
    _update_latest(d, entry)
    return entry


def _read_ledger_entries(path) -> list:
    """读回当日台账条目（【2026-09-27 修复】解析缺陷根治）。

    历史缺陷：写入用 ``atomic_write_json``（pretty-printed JSON **数组**），
    读回却逐行 ``json.loads`` -> 对多行 pretty 文本必然解析失败 -> ``lines=[]``
    -> 每次写入把当日文件重置为 1 条（2026092{4,5,6}.jsonl 各仅存 1 张卡的根因）。

    现按优先级：① 整体 ``json.load``（当前数组格式）；② 失败则逐行解析
    （兼容历史 JSONL 行式文件）；③ 单行坏行跳过不致命。
    """
    lines: list = []
    try:
        if not path.exists():
            return lines
        text = path.read_text(encoding="utf-8")
    except Exception:  # 边界统一捕获全部异常（兜底）  # pragma: no cover - 防御性
        return lines
    if not text.strip():
        return lines
    parsed = None
    try:
        obj = json.loads(text)
        if isinstance(obj, list):
            parsed = [x for x in obj if isinstance(x, dict)]
    except Exception:  # pragma: no cover - 防御性（旧行式/半截文件走兼容分支）
        parsed = None
    if parsed is None:
        for ln in text.splitlines():
            ln = ln.strip()
            if not ln:
                continue
            try:
                obj = json.loads(ln)
            except Exception:
                continue
            if isinstance(obj, dict):
                lines.append(obj)
        return lines
    return parsed


def _append_jsonl(d: str, entry: dict) -> None:
    path = _LEDGER_DIR / f"{d}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[dict] = list(_read_ledger_entries(path))
    cid = (entry.get("card") or {}).get("card_id")
    if cid:
        # 内容级去重：去掉同 card_id 旧 accepted 行（rejected 保留留痕）
        lines = [
            x
            for x in lines
            if not (x.get("status") == "accepted" and (x.get("card") or {}).get("card_id") == cid)
        ]
    lines.append(entry)
    atomic_write_json(path, lines)


def _update_latest(d: str, entry: dict) -> None:
    path = _LEDGER_DIR / "direction_cards_latest.json"
    try:
        cur: dict = {}
        if path.exists():
            cur = json.loads(path.read_text(encoding="utf-8")) or {}
    except Exception:  # pragma: no cover - 防御性  # 边界统一捕获全部异常（兜底）
        cur = {}
    # 仅当日期匹配时合并；否则重置为当日（新周期开始）
    if cur.get("date") != d:
        cur = {"date": d, "accepted": [], "rejected": []}
    if entry.get("status") == "accepted":
        cid = (entry.get("card") or {}).get("card_id")
        cur["accepted"] = [c for c in cur.get("accepted", []) if c.get("card_id") != cid] + [
            entry["card"]
        ]
    else:
        cur.setdefault("rejected", []).append(entry)
    cur["updated_at"] = now_utc8().isoformat()
    atomic_write_json(path, cur)
