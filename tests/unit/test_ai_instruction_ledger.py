"""回归锁：客户指示台账工具（scripts/ai_instruction_ledger.py）。

防的核心回归：
1. 重复指示必须被查出来并给出「已登记」结论 —— 这是本工具存在的唯一理由，
   一旦退化成「查不出」，客户就会重新陷入重复指示 → AI 反复改口。
2. SUPERSEDED 条目被命中时必须警告「不得沿用旧口径」，否则覆盖关系形同虚设。
3. 交付门禁遇禁语/缺段必须 NO-GO，不得静默放行（I-001 / I-007 / I-010 的机械执行）。
4. 发布版台账本身必须 lint 通过 —— 防止有人手改 JSON 改坏真源。
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOL_PATH = ROOT / "scripts" / "ai_instruction_ledger.py"
REAL_LEDGER = ROOT / "config" / "client_instruction_ledger.json"


def _load_tool():
    spec = importlib.util.spec_from_file_location("ai_instruction_ledger", TOOL_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ledger_tool = _load_tool()


def _entry(eid: str, **over) -> dict:
    base = {
        "id": eid,
        "date": "2026-10-30",
        "kind": "DIRECTIVE",
        "title": "占位标题",
        "verbatim": "占位原文",
        "verbatim_source": "chat",
        "decoded": "占位解读",
        "scope": "delivery",
        "binding": "demo",
        "status": "ACTIVE",
        "supersedes": [],
        "superseded_by": None,
        "contradicts": [],
        "keywords": ["占位"],
        "checklist": [],
        "evidence": [],
        "expires": None,
    }
    base.update(over)
    return base


def _write_ledger(tmp: Path, entries: list[dict]) -> Path:
    doc = {
        "schema_version": "1.0",
        "kind_values": list(ledger_tool.KINDS),
        "status_values": list(ledger_tool.STATUSES),
        "instructions": entries,
    }
    path = tmp / "ledger.json"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return path


# --------------------------------------------------------------------- lint


def test_real_ledger_lints_clean() -> None:
    """发布版台账必须自洽：id 唯一、枚举合法、引用可解析。"""
    assert REAL_LEDGER.exists(), "指示台账真源缺失"
    path = str(REAL_LEDGER)
    assert ledger_tool.main(["--ledger", path, "lint"]) == 0


def test_lint_rejects_bad_status(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _write_ledger(tmp_path, [_entry("I-001", status="DONE")])
    assert ledger_tool.main(["--ledger", str(path), "lint"]) == 1
    assert "status 非法" in capsys.readouterr().out


# -------------------------------------------------------------------- match


def test_match_reports_already_registered(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """⭐ 核心用例：同一个意思换个说法，必须判为「已登记」。"""
    path = _write_ledger(
        tmp_path,
        [
            _entry(
                "I-011",
                title="换球是观测到集中触发的控制环",
                verbatim="某个位置的号码集中出现多期后，说明形成了特定记忆，就必须要换球了",
                decoded="换球由集中度触发，历史序列被截断，全期齐性检验不能反驳有记忆",
                keywords=["换球", "记忆", "截断"],
            )
        ],
    )
    rc = ledger_tool.main(["--ledger", str(path), "match", "换球是因为有记忆才换的"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "I-011" in out
    assert "已经登记过" in out


def test_match_unrelated_is_new(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _write_ledger(tmp_path, [_entry("I-001", title="换球", keywords=["换球"])])
    rc = ledger_tool.main(["--ledger", str(path), "match", "帮我把上周报表导出成PDF发我"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "未命中" in out


def test_match_ambiguous_group_does_not_ask_again(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """多条相关指示同时命中时，应判「全部适用」，而不是让客户再选一次。"""
    path = _write_ledger(
        tmp_path,
        [
            _entry(
                "I-006",
                title="开奖数据不等于销售数据",
                verbatim="排列五开奖数据不是等同于销售数据，这点要区分",
                keywords=["销售数据", "区分"],
                binding="data_class",
            ),
            _entry(
                "I-007",
                title="不能用分析销售数据的逻辑分析开奖数据",
                verbatim="不能用分析检验销售数据那样的逻辑来分析排列五开奖数据",
                keywords=["销售数据", "逻辑"],
                binding="paradigm",
            ),
        ],
    )
    rc = ledger_tool.main(["--ledger", str(path), "match", "别再用销售数据那套逻辑来分析开奖号码"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "多条相关指示" in out
    assert "全部适用" in out


def test_match_warns_on_superseded(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """命中旧口径必须警告，否则 AI 会沿用已作废的解读继续干活。"""
    path = _write_ledger(
        tmp_path,
        [
            _entry(
                "I-002",
                title="旧的 i.i.d. 口径",
                status="SUPERSEDED",
                superseded_by="I-004",
                keywords=["iid"],
                decoded="旧口径",
            ),
            _entry("I-004", title="新的 i.i.d. 口径", keywords=["边界"], decoded="新口径", binding="iid2"),
        ],
    )
    rc = ledger_tool.main(["--ledger", str(path), "match", "iid 口径怎么算"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "已被" in out
    assert "不得沿用" in out


# ---------------------------------------------------------------- conflicts


def test_conflicts_hard_requires_arbitration(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write_ledger(
        tmp_path,
        [
            _entry("I-001", contradicts=["I-002"], binding="a"),
            _entry("I-002", contradicts=["I-001"], binding="b"),
        ],
    )
    assert ledger_tool.main(["--ledger", str(path), "conflicts"]) == 1
    assert "HARD" in capsys.readouterr().out


def test_conflicts_soft_on_same_scope_binding(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write_ledger(
        tmp_path,
        [
            _entry("I-001", scope="analysis-method", binding="iid_premise"),
            _entry("I-002", scope="analysis-method", binding="iid_premise"),
        ],
    )
    path_out = capsys.readouterr().out
    rc = ledger_tool.main(["--ledger", str(path), "conflicts"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "SOFT" in out
    assert "iid_premise" in out
    assert path_out == ""


# -------------------------------------------------------------------- gate


def test_gate_no_go_when_ledger_broken(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _write_ledger(tmp_path, [_entry("I-001", kind="BOGUS")])
    rc = ledger_tool.main(["--ledger", str(path), "gate", "--task", "随便"])
    out = capsys.readouterr().out
    assert rc == 2
    assert "NO-GO" in out


def test_gate_flags_forbidden_phrase(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """禁语扫描是 I-001 / I-007 的机械执行点，绝不能失效。"""
    ledger = _write_ledger(tmp_path, [_entry("I-001")])
    doc = tmp_path / "report.md"
    doc.write_text("# 结论\n\n序列是完美 i.i.d. 的。\n", encoding="utf-8")
    rc = ledger_tool.main(
        ["--ledger", str(ledger), "gate", "--task", "汇报", "--deliverable", str(doc)]
    )
    out = capsys.readouterr().out
    assert rc == 2
    assert "出现禁语" in out


def test_gate_flags_missing_sections(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ledger = _write_ledger(tmp_path, [_entry("I-001")])
    doc = tmp_path / "report.md"
    doc.write_text("# 结论\n\n未拒绝均匀。\n", encoding="utf-8")
    rc = ledger_tool.main(
        ["--ledger", str(ledger), "gate", "--task", "汇报", "--deliverable", str(doc)]
    )
    out = capsys.readouterr().out
    assert rc == 2
    assert "缺必需段" in out


# -------------------------------------------------------------------- add


def test_add_assigns_next_id_and_marks_unresolved(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """新增条目默认 UNRESOLVED：含义未定不得直接当 ACTIVE 执行。"""
    ledger = _write_ledger(tmp_path, [_entry("I-001")])
    payload = tmp_path / "new.json"
    payload.write_text(
        json.dumps(
            {
                "kind": "CORRECTION",
                "title": "新指示",
                "verbatim": "原话",
                "decoded": "解读",
                "scope": "analysis-method",
                "binding": "x",
                "keywords": ["新"],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    rc = ledger_tool.main(["--ledger", str(ledger), "add", "--file", str(payload)])
    assert rc == 0
    saved = json.loads(ledger.read_text(encoding="utf-8"))
    assert [e["id"] for e in saved["instructions"]] == ["I-001", "I-002"]
    assert saved["instructions"][1]["status"] == "UNRESOLVED"


# ------------------------------------------------------------- set-status


def test_set_status_superseded_backfills(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """覆盖关系必须双向成立：A 被 B 覆盖时，B.supersedes 要自动含 A。"""
    ledger = _write_ledger(tmp_path, [_entry("I-001"), _entry("I-002", binding="b")])
    rc = ledger_tool.main(
        ["--ledger", str(ledger), "set-status", "I-001", "SUPERSEDED", "--superseded-by", "I-002"]
    )
    assert rc == 0
    saved = json.loads(ledger.read_text(encoding="utf-8"))
    by_id = {e["id"]: e for e in saved["instructions"]}
    assert by_id["I-001"]["status"] == "SUPERSEDED"
    assert by_id["I-001"]["superseded_by"] == "I-002"
    assert "I-001" in by_id["I-002"]["supersedes"]


def test_set_status_requires_successor(tmp_path: Path) -> None:
    ledger = _write_ledger(tmp_path, [_entry("I-001")])
    with pytest.raises(SystemExit):
        ledger_tool.main(["--ledger", str(ledger), "set-status", "I-001", "SUPERSEDED"])


def test_set_status_activates_unresolved(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """UNRESOLVED → ACTIVE 是收尾时的常规动作：含义确定后才允许执行。"""
    ledger = _write_ledger(tmp_path, [_entry("I-001", status="UNRESOLVED")])
    rc = ledger_tool.main(["--ledger", str(ledger), "set-status", "I-001", "ACTIVE"])
    assert rc == 0
    saved = json.loads(ledger.read_text(encoding="utf-8"))
    assert saved["instructions"][0]["status"] == "ACTIVE"


# ----------------------------------------------------------------- export


def test_export_md_writes_table(tmp_path: Path) -> None:
    ledger = _write_ledger(tmp_path, [_entry("I-001", title="可读标题")])
    out_md = tmp_path / "out.md"
    rc = ledger_tool.main(["--ledger", str(ledger), "export-md", "--out", str(out_md)])
    assert rc == 0
    text = out_md.read_text(encoding="utf-8")
    assert "客户指示台账" in text
    assert "可读标题" in text
