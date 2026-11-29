# -*- coding: utf-8 -*-
"""[2026-09-27] card_ledger._append_jsonl 解析缺陷根治回归。

历史缺陷：写入用 ``atomic_write_json``（pretty-printed JSON **数组**），
读回却逐行 ``json.loads`` -> 对多行 pretty 文本必然解析失败 -> ``lines=[]``
-> 每次写入把当日文件重置为仅 1 条（2026092{4,5,6}.jsonl 各仅存 1 张卡、
09-27 污染事故中"N-1 张卡无凭据可恢复"的根因）。

修复后：优先整体 ``json.load``（数组格式），失败回退逐行解析（兼容历史
JSONL 行式），坏行跳过不致命。本文件锁定该行为。

台账路径经 conftest ``_isolate_selflearn_ledgers`` 重定向到 tmp 沙箱
（``src.core.self_learn_guidance.card_ledger`` 已在 targets）。
"""
import json

from src.core.self_learn_guidance import card_ledger as cl


def _card(cid: str) -> dict:
    return {
        "card_id": cid,
        "knob": "K1",
        "direction": {"category": "local_state_kinetics"},
        "strength": "L0_OBSERVE",
        "generated_at": "2026-09-27T00:00:00+08:00",
    }


def _read(d: str) -> list:
    return cl._read_ledger_entries(cl._LEDGER_DIR / f"{d}.jsonl")


def test_append_persists_multiple_entries():
    """核心回归：连写 3 张不同卡，当日文件保留 3 条（修复前只剩 1 条）。"""
    d = "20260927"
    for i in range(3):
        cl.write_card(_card(f"DC-T-{i}"), date=d)
    entries = _read(d)
    assert len(entries) == 3, f"修复前缺陷：当日文件被重置为 1 条；实际={len(entries)}"
    assert [e["card"]["card_id"] for e in entries] == ["DC-T-0", "DC-T-1", "DC-T-2"]


def test_same_card_id_accepted_dedup():
    d = "20260927"
    cl.write_card(_card("DC-T-A"), date=d)
    cl.write_card(_card("DC-T-A"), date=d)
    entries = _read(d)
    assert len(entries) == 1 and entries[0]["status"] == "accepted"


def test_rejected_kept_alongside_accepted():
    d = "20260927"
    cl.write_card(_card("DC-T-R"), rejected=True, reject_reason="below gate", date=d)
    cl.write_card(_card("DC-T-R"), date=d)
    ids = [(e["status"], e["card"]["card_id"]) for e in _read(d)]
    # 同 card_id 去重只针对 accepted；rejected 行保留留痕
    assert ("rejected", "DC-T-R") in ids and ("accepted", "DC-T-R") in ids
    assert len(ids) == 2


def test_legacy_jsonl_line_format_compat():
    """历史 JSONL 行式文件（若有）读回兼容：append 后旧条目全保留。"""
    d = "20260927"
    p = cl._LEDGER_DIR / f"{d}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    legacy = [
        json.dumps({"ts": "t1", "status": "accepted", "card": {"card_id": "OLD-1"}}, ensure_ascii=False),
        json.dumps({"ts": "t2", "status": "accepted", "card": {"card_id": "OLD-2"}}, ensure_ascii=False),
    ]
    p.write_text("\n".join(legacy) + "\n", encoding="utf-8")
    cl.write_card(_card("DC-T-N"), date=d)
    ids = [e["card"]["card_id"] for e in _read(d)]
    assert ids == ["OLD-1", "OLD-2", "DC-T-N"]


def test_corrupt_line_skipped_not_fatal():
    """半截/坏行不致命：能解析的条目保留。"""
    d = "20260927"
    p = cl._LEDGER_DIR / f"{d}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text('{"ts":"t1","status":"accepted","card":{"card_id":"OK-1"}}\n{"ts":"t2","sta\n', encoding="utf-8")
    cl.write_card(_card("DC-T-N"), date=d)
    ids = [e["card"]["card_id"] for e in _read(d)]
    assert ids == ["OK-1", "DC-T-N"]


def test_latest_json_accepts_accumulate():
    """latest.json 汇总与当日台账一致：3 张卡全在 accepted（修复前 latest 亦只剩 1 张）。"""
    d = "20260927"
    for i in range(3):
        cl.write_card(_card(f"DC-T-{i}"), date=d)
    latest = json.loads(
        (cl._LEDGER_DIR / "direction_cards_latest.json").read_text(encoding="utf-8")
    )
    assert latest["date"] == d
    assert [c["card_id"] for c in latest["accepted"]] == ["DC-T-0", "DC-T-1", "DC-T-2"]
    assert latest["rejected"] == []
