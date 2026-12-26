"""gate_v2 影子双写：开关、双写记录、分歧归因、零漂移与失败隔离。

这些用例锁住三件事：

1. **默认影子**：``off`` 之外的模式才写盘，且默认模式是 ``shadow``；
2. **零漂移**：影子记录不修改入参、不改变返回值，只追加独立的 JSONL；
3. **可追溯**：每条记录同时含旧裁决、gate_v2 裁决、证据与分歧原因，
   并显式标注 ``decision_authority="legacy"`` / ``applied=false``。

真实数据对照（仓库归档回放）由 ``scripts`` 下的对照脚本产出，见交付报告；
本文件只做纯函数与接线契约测试，不读写生产 ``data/`` / ``models/``。
"""

from __future__ import annotations

import copy
import json
from datetime import datetime
from pathlib import Path

import pytest

from src.core.evaluation.gate_v2 import shadow


def _legacy_block(verdict: str = "HOLD", n: int = 150, delta_nll: float = 0.0012) -> dict:
    return {
        "verdict": verdict,
        "n": n,
        "delta_nll": delta_nll,
        "logloss": 2.303785,
        "se": 0.017,
        "t": 0.0706,
        "p_value": 0.4719,
        "p_worse": 0.5281,
        "alpha": 0.05,
        "min_samples": 30,
    }


def _evaluation_result() -> dict:
    return {
        "test_window": 30,
        "best_strategy": {"name": "default", "score": 0.8},
        "strategies": {
            "default": {"overall": {"proper_scoring": _legacy_block("HOLD", 150, 0.001)}},
            "aggressive": {
                "overall": {"proper_scoring": _legacy_block("ACCEPT", 400, -0.02)}
            },
            "no_block": {"overall": {}},
        },
    }


# ── 开关 ──────────────────────────────────────────────────────
def test_normalize_mode_falls_back_to_shadow():
    assert shadow.normalize_mode("off") == "off"
    assert shadow.normalize_mode("shadow") == "shadow"
    assert shadow.normalize_mode("ENFORCE") == "enforce"
    assert shadow.normalize_mode("typo") == shadow.DEFAULT_MODE
    assert shadow.normalize_mode(None) == shadow.DEFAULT_MODE


def test_resolve_mode_precedence():
    cfg = {"mode": "enforce"}
    env = {shadow.ENV_KEY: "off"}
    # 显式参数最高
    assert shadow.resolve_mode("shadow", env=env, config=cfg) == "shadow"
    # 环境变量次之
    assert shadow.resolve_mode(None, env=env, config=cfg) == "off"
    # 配置文件再次之
    assert shadow.resolve_mode(None, env={}, config=cfg) == "enforce"
    # 全空 → 默认 shadow
    assert shadow.resolve_mode(None, env={}, config={}) == shadow.DEFAULT_MODE


# ── 双写记录 ──────────────────────────────────────────────────
def test_build_record_has_both_sides_and_divergence():
    block = _legacy_block("HOLD", 150, 0.0012)
    snapshot = copy.deepcopy(block)
    rec = shadow.build_shadow_record(
        block,
        scope="evaluation",
        claim_id="evaluation:default",
        context={"strategy": "default"},
        now=datetime(2026, 12, 26, 12, 0, 0),
    )
    assert rec["schema"] == shadow.SCHEMA
    assert rec["scope"] == "evaluation"
    assert rec["decision_authority"] == "legacy"
    assert rec["applied"] is False
    assert rec["legacy"]["verdict"] == "HOLD"
    assert rec["legacy"]["n"] == 150
    assert rec["gate_v2"]["verdict"] in {"PASS", "INCONCLUSIVE", "FAIL"}
    assert rec["gate_v2"]["claim_type"] == "prediction"
    assert rec["gate_v2_explore"]["track"] == "explore"
    assert rec["evidence"]["n"] == 150
    assert rec["divergence"]["code"]
    assert rec["context"]["strategy"] == "default"
    # 纯函数：入参不被修改
    assert block == snapshot


def test_divergence_mapping_is_stable():
    assert shadow.divergence_reason("ACCEPT", "PASS")[0] == "agree"
    assert shadow.divergence_reason("INSUFFICIENT", "INCONCLUSIVE")[0] == "agree_insufficient"
    assert shadow.divergence_reason("HOLD", "INCONCLUSIVE")[0] == "v2_underpowered_not_hold"
    assert shadow.divergence_reason("HOLD", "FAIL")[0] == "v2_has_power_to_reject"
    assert shadow.divergence_reason("ACCEPT", "FAIL")[0] == "v2_conflict"
    assert shadow.divergence_reason("HOLD", "HOLD")[0] == "agree"


def test_record_off_mode_writes_nothing(tmp_path):
    out = tmp_path / "shadow.jsonl"
    rec = shadow.record_legacy_decision(
        _legacy_block(), scope="evaluation", mode="off", output=out
    )
    assert rec is None
    assert not out.exists()


def test_record_shadow_appends_jsonl(tmp_path):
    out = tmp_path / "nested" / "shadow.jsonl"
    rec = shadow.record_legacy_decision(
        _legacy_block("ACCEPT", 400, -0.02),
        scope="prediction",
        claim_id="prediction:default",
        context={"round": "首次佐证"},
        mode="shadow",
        output=out,
    )
    assert rec is not None
    lines = out.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    parsed = json.loads(lines[0])
    assert parsed["scope"] == "prediction"
    assert parsed["legacy"]["verdict"] == "ACCEPT"
    assert parsed["context"]["round"] == "首次佐证"
    # 再记一条 → 追加而不是覆盖
    shadow.record_legacy_decision(
        _legacy_block(), scope="prediction", mode="shadow", output=out
    )
    assert len(out.read_text(encoding="utf-8").strip().splitlines()) == 2


def test_record_never_raises_on_io_failure(tmp_path):
    # 输出路径是一个目录 → 打开必然失败；接口必须吞掉异常并返回 None
    blocker = tmp_path / "shadow.jsonl"
    blocker.mkdir()
    rec = shadow.record_legacy_decision(
        _legacy_block(), scope="evaluation", mode="shadow", output=blocker
    )
    assert rec is None


def test_record_evaluation_result_covers_strategies_and_is_zero_drift(tmp_path):
    result = _evaluation_result()
    snapshot = copy.deepcopy(result)
    before = json.dumps(result, sort_keys=True, ensure_ascii=False)

    rows = shadow.record_evaluation_result(
        result, scope="evaluation", mode="shadow", output=tmp_path / "s.jsonl"
    )

    # 2 个含 proper_scoring 的策略被记录，缺 block 的跳过
    assert [r["claim_id"] for r in rows] == ["evaluation:default", "evaluation:aggressive"]
    # 零漂移：入参与其序列化结果逐位不变
    assert result == snapshot
    assert json.dumps(result, sort_keys=True, ensure_ascii=False) == before
    assert rows[0]["context"]["best_strategy"] == "default"


def test_record_evaluation_result_off_mode_returns_empty(tmp_path):
    out = tmp_path / "s.jsonl"
    rows = shadow.record_evaluation_result(
        _evaluation_result(), scope="evaluation", mode="off", output=out
    )
    assert rows == []
    assert not out.exists()


def test_record_evaluation_result_respects_limit(tmp_path):
    rows = shadow.record_evaluation_result(
        _evaluation_result(),
        scope="evaluation",
        mode="shadow",
        output=tmp_path / "s.jsonl",
        max_records=1,
    )
    assert len(rows) == 1


# ── 主链接线 ──────────────────────────────────────────────────
def test_scheduler_shadow_hook_writes_and_swallows_errors(tmp_path, monkeypatch):
    from src.app.auto_scheduler_v8 import AutoSchedulerV8

    # 用进程级环境变量指定落盘路径（而非 patch 模块常量）：若同进程内有模块被
    # reload，模块对象可能不是同一个，环境变量仍然稳定生效。
    # 同时清掉 PL5_GATE_V2_SHADOW，避免 CI/演练把它设成 off 导致零写入。
    monkeypatch.delenv(shadow.ENV_KEY, raising=False)
    out = tmp_path / "hook.jsonl"
    monkeypatch.setenv(shadow.ENV_OUT, str(out))
    rows = AutoSchedulerV8._emit_gate_v2_shadow(
        None, _evaluation_result(), scope="evaluation", extra_context={"task": "evaluation"}
    )
    assert len(rows) == 2
    assert out.exists()
    first = json.loads(out.read_text(encoding="utf-8").splitlines()[0])
    assert first["scope"] == "evaluation"
    assert first["context"]["source"] == "auto_scheduler_v8"

    # 影子写盘失败 → 返回空列表且不抛异常（主链不受影响）
    blocker = tmp_path / "as_dir"
    blocker.mkdir()
    monkeypatch.setenv(shadow.ENV_OUT, str(blocker))
    assert AutoSchedulerV8._emit_gate_v2_shadow(None, _evaluation_result(), scope="prediction") == []


def test_resolve_output_precedence(tmp_path):
    explicit = tmp_path / "explicit.jsonl"
    env_out = tmp_path / "env.jsonl"
    cfg_out = tmp_path / "cfg.jsonl"
    env = {shadow.ENV_OUT: str(env_out)}
    cfg = {"output": str(cfg_out)}
    assert shadow.resolve_output(explicit, env=env, config=cfg) == explicit
    assert shadow.resolve_output(None, env=env, config=cfg) == env_out
    assert shadow.resolve_output(None, env={}, config=cfg) == cfg_out
    # 配置里的相对路径按仓库根解析，且默认值就是 logs/gate_v2_shadow.jsonl
    assert shadow.resolve_output(None, env={}, config={"output": "logs/x.jsonl"}) == (
        shadow._REPO_ROOT / "logs" / "x.jsonl"
    )
    assert shadow.resolve_output(None, env={}, config={}) == shadow.DEFAULT_OUTPUT_PATH


def test_gate_v2_shadow_import_has_no_write_side_effects():
    before = {p for p in shadow._REPO_ROOT.rglob("*") if p.is_file()}
    shadow.load_shadow_config()
    after = {p for p in shadow._REPO_ROOT.rglob("*") if p.is_file()}
    assert before == after


def test_config_file_defaults_to_shadow():
    cfg = shadow.load_shadow_config()
    if Path(shadow.DEFAULT_CONFIG_PATH).exists():
        assert shadow.normalize_mode(cfg.get("mode")) == "shadow"
    else:  # 配置缺失时仍须回落到默认 shadow
        assert shadow.normalize_mode(cfg.get("mode")) == shadow.DEFAULT_MODE


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
