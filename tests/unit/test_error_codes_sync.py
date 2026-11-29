# -*- coding: utf-8 -*-
"""error_codes 单源同步契约测试（SDD Spec v2.1 §2.3，M1-T2a）。

锁定 ``docs/error_codes.md``（单源）与 ``src/core/self_learn_loop/error_codes.py``
（镜像）严格等值：reason 名集合、归属 code、类别、code↔decision 映射全等。
文档表格格式变更（列序/分隔）会被本测试捕获，防止两侧漂移。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from src.core.self_learn_loop import error_codes as ec

DOCS = Path(__file__).resolve().parents[2] / "docs" / "error_codes.md"


def _parse_doc_tables() -> tuple[dict[str, tuple[str, str]], dict[str, str], tuple[str, ...], tuple[str, ...]]:
    """解析 docs/error_codes.md 的 §2 reason 表与 §3 映射表 + §1 code 表。"""
    text = DOCS.read_text(encoding="utf-8")
    reasons: dict[str, tuple[str, str]] = {}
    mapping: dict[str, str] = {}
    codes: list[str] = []

    current = None
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("## "):
            current = s
            continue
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 2 or set(cells[0]) <= {"-", ":"}:
            continue  # 分隔行
        # §2 reason 表: | reason_code | 归属 code | 类别 | 语义 |
        if current and "reason_codes 受控枚举" in current and len(cells) >= 4 and cells[0] != "reason_code":
            reasons[cells[0]] = (cells[1], cells[2])
        # §3 映射表: | decision | code |
        elif current and "code ↔ decision" in current and len(cells) >= 2 and cells[0] != "decision":
            mapping[cells[0]] = cells[1]
        # §1 code 表: | code | 语义 |
        elif current and "响应主 code" in current and len(cells) >= 2 and cells[0] != "code":
            codes.append(cells[0])

    assert reasons, "docs/error_codes.md §2 reason 表解析为空——表格格式是否被改动？"
    assert mapping, "docs/error_codes.md §3 映射表解析为空——表格格式是否被改动？"
    assert codes, "docs/error_codes.md §1 code 表解析为空——表格格式是否被改动？"
    return reasons, mapping, tuple(codes), tuple(mapping.keys())


def test_reason_table_matches_py_wordlist():
    doc_reasons, _, _, _ = _parse_doc_tables()
    assert doc_reasons == ec.REASONS, (
        "docs/error_codes.md §2 与 error_codes.py.REASONS 漂移——"
        f"仅文档有: {sorted(set(doc_reasons) - set(ec.REASONS))}; "
        f"仅 py 有: {sorted(set(ec.REASONS) - set(doc_reasons))}"
    )


def test_mapping_table_matches_py():
    _, doc_map, _, _ = _parse_doc_tables()
    assert doc_map == ec.CODE_BY_DECISION


def test_code_table_matches_py():
    _, _, doc_codes, _ = _parse_doc_tables()
    assert tuple(sorted(doc_codes)) == tuple(sorted(ec.CODES))


def test_every_decision_has_mapping():
    for d in ec.DECISIONS:
        assert d in ec.CODE_BY_DECISION, f"decision {d!r} 无规范 code 映射"


def test_attach_reasons_have_allowlist():
    for reason, (_, kind) in ec.REASONS.items():
        if kind == "attach":
            assert reason in ec.ATTACH_ALLOWED_CODES, f"attach reason {reason} 缺允许组声明"
            assert ec.ATTACH_ALLOWED_CODES[reason], f"attach reason {reason} 允许组为空"


def test_validate_response_happy_paths():
    ec.validate_response("SUCCESS", "apply", [])
    ec.validate_response("SUCCESS", "gray", ["SHADOW_PERIOD"])
    ec.validate_response("REJECTED", "observe", ["GATE_BELOW_THRESHOLD"])
    ec.validate_response("REJECTED", "review", ["NEED_HUMAN_REVIEW"])
    ec.validate_response("DEGRADED", "fallback", ["FALLBACK_ACTIVATED", "RISK_CLAMPED"])
    ec.validate_response("ERROR", "fallback", ["INTERNAL_ERROR"])  # ERROR 无专属 decision


@pytest.mark.parametrize(
    "code,decision,reasons",
    [
        ("SUCCESS", "observe", []),  # 映射不符
        ("REJECTED", "observe", ["FALLBACK_ACTIVATED"]),  # primary 归属不符
        ("DEGRADED", "fallback", ["GATE_BELOW_THRESHOLD"]),  # primary 归属不符
        ("REJECTED", "observe", ["SHADOW_PERIOD"]),  # attach 不在允许组
        ("REJECTED", "observe", ["FREE_TEXT_REASON"]),  # 自由文本
        ("BOGUS", "apply", []),  # 未知 code
        ("SUCCESS", "bogus", []),  # 未知 decision
    ],
)
def test_validate_response_rejects_bogus(code, decision, reasons):
    with pytest.raises(ec.ResponseContractError):
        ec.validate_response(code, decision, reasons)


def test_doc_parse_regex_sanity():
    """防回归：解析器对表格分隔行的跳过逻辑。"""
    text = DOCS.read_text(encoding="utf-8")
    sep_lines = [ln for ln in text.splitlines() if re.match(r"^\|\s*-+", ln)]
    assert sep_lines, "docs 表格应含分隔行（|---|）"
