"""F-03（2026-10-28）phase2 A/B 实验退役的回归锁。

锁三件事，任何一条被"顺手改回来"都必须在这里红：
  1. `SelfLearningSystem._phase2_ab_state()` 的冻结集合**只**含 running / paused；
  2. `retired` 是终态，`phase2_ab_gate.register()` 必须拒绝自动复活；
  3. `TERMINAL_STATUSES` 包含 retired（这是 register 的唯一判据，改名/漏项都会失防）。

为什么值得单独锁：
    冻结集合是「一个状态文件、两个消费者、两种解读」的典型现场——
    enhanced_predictor._phase2_ab_active() 只认 running，
    而 self_learning._phase2_ab_state() 把 paused 也算作"实验进行中"。
    后者在有活对照时是对的，在终态时是纯粹的生产能力压制（实证 22 天）。
    这类缺陷不会崩，只会让系统长期少做一件事而没人发现，故必须用测试钉住语义。

本文件不读也不写生产 logs/phase2_ab_experiment.json 的内容（只做存在性断言时
不涉及），全部状态都在 tmp_path 构造。
"""

from __future__ import annotations

import json

import pytest


# ---------------------------------------------------------------------------
# 1. self_learning 侧：冻结判据
# ---------------------------------------------------------------------------
def _state_of(tmp_path, payload, name="phase2_ab_experiment.json"):
    """把 payload 写成状态文件，返回路径。payload=None 表示不建文件。"""
    p = tmp_path / name
    if payload is not None:
        p.write_text(
            payload if isinstance(payload, str) else json.dumps(payload),
            encoding="utf-8",
        )
    return p


@pytest.mark.parametrize(
    ("payload", "expect_freeze", "expect_status"),
    [
        ({"status": "running"}, True, "running"),
        ({"status": "paused"}, True, "paused"),
        # —— 终态：不冻结。这是 F-03 的核心断言 ——
        ({"status": "retired"}, False, "retired"),
        ({"status": "completed"}, False, "completed"),
        ({"status": "abandoned"}, False, "abandoned"),
        ({"status": "  RUNNING  "}, True, "running"),  # 大小写/空白归一
        ({"status": "PAUSED"}, True, "paused"),
    ],
)
def test_phase2_ab_state_freeze_set(monkeypatch, tmp_path, payload, expect_freeze, expect_status):
    import src.core.self_learning as sl

    monkeypatch.setattr(
        sl, "_AB_EXPERIMENT_STATE_PATH", _state_of(tmp_path, payload)
    )
    frozen, status = sl.SelfLearningSystem()._phase2_ab_state()
    assert frozen is expect_freeze, f"status={payload['status']} 的冻结判定不符"
    assert status == expect_status


@pytest.mark.parametrize(
    "raw",
    [
        None,                      # 文件缺失
        "{not json",               # JSON 损坏
        "[1, 2, 3]",               # 结构异常（不是 dict）
        '"running"',               # 顶层是字符串
        '{"status": null}',        # status 为空
        "{}",                      # 无 status 键
    ],
)
def test_phase2_ab_state_degrades_to_no_experiment(monkeypatch, tmp_path, raw):
    """任何不可解析/不可解释的状态一律按"无实验"处理 —— 绝不冻结、绝不抛异常。"""
    import src.core.self_learning as sl

    monkeypatch.setattr(sl, "_AB_EXPERIMENT_STATE_PATH", _state_of(tmp_path, raw))
    frozen, _status = sl.SelfLearningSystem()._phase2_ab_state()
    assert frozen is False


def test_retired_is_not_silently_frozen(monkeypatch, tmp_path):
    """显式区分 paused 与 retired：这是本条裁决的全部意义，写死成独立用例。

    若将来有人把 retired 加进冻结集合（"看起来更安全"），这条会红。
    """
    import src.core.self_learning as sl

    p = _state_of(tmp_path, {"status": "paused"})
    monkeypatch.setattr(sl, "_AB_EXPERIMENT_STATE_PATH", p)
    assert sl.SelfLearningSystem()._phase2_ab_state()[0] is True

    p.write_text(json.dumps({"status": "retired"}), encoding="utf-8")
    assert sl.SelfLearningSystem()._phase2_ab_state()[0] is False


# ---------------------------------------------------------------------------
# 2. phase2_ab_gate 侧：终态不被自动复活
# ---------------------------------------------------------------------------
@pytest.fixture()
def gate(monkeypatch, tmp_path):
    """导入门脚本模块并把状态文件指到 tmp_path（不触碰生产状态）。"""
    import scripts.phase2_ab_gate as g

    monkeypatch.setattr(g, "EXP_STATE_FILE", tmp_path / "phase2_ab_experiment.json")
    monkeypatch.setattr(g, "METRIC_LOG", tmp_path / "phase2_ab_metrics.jsonl")
    return g


def test_terminal_statuses_covers_retired(gate):
    assert "retired" in gate.TERMINAL_STATUSES
    assert gate.RETIRED_STATUS == "retired"
    # paused 仍必须在里面：TTL 自动暂停靠它防次日注册复活（P-6b 的老前提）。
    assert "paused" in gate.TERMINAL_STATUSES
    assert "completed" in gate.TERMINAL_STATUSES


@pytest.mark.parametrize("status", ["retired", "paused", "completed"])
def test_register_refuses_to_resurrect_terminal(gate, monkeypatch, status):
    """日循环每天无条件调 register()；终态必须挡住，否则裁决会被次日自动撤销。"""
    gate.EXP_STATE_FILE.write_text(json.dumps({"status": status}), encoding="utf-8")

    called = {"n": 0}

    def _boom():
        called["n"] += 1
        return True

    monkeypatch.setattr(gate, "_register_and_start", _boom)

    assert gate.register() is False
    assert called["n"] == 0, "终态下不得调用 _register_and_start"
    # 状态不得被改写
    assert json.loads(gate.EXP_STATE_FILE.read_text(encoding="utf-8"))["status"] == status


def test_register_is_idempotent_on_running(gate, monkeypatch):
    """running 仍是幂等 True（不重写 updated_at ⇒ 不重置 TTL 时钟）。"""
    gate.EXP_STATE_FILE.write_text(
        json.dumps({"status": "running", "updated_at": "2026-01-01T00:00:00"}), encoding="utf-8"
    )
    monkeypatch.setattr(gate, "_register_and_start", lambda: pytest.fail("不应对 running 重启"))
    assert gate.register() is True
    assert json.loads(gate.EXP_STATE_FILE.read_text(encoding="utf-8"))["updated_at"] == (
        "2026-01-01T00:00:00"
    )


def test_retired_assigns_control_only(gate):
    """retired 期间一律 control —— treatment 不得因状态残留而进生产。"""
    gate.EXP_STATE_FILE.write_text(json.dumps({"status": "retired"}), encoding="utf-8")
    assert {gate.assign_variant(p) for p in range(2000, 2100)} == {gate.CONTROL}


def test_retired_evaluate_is_not_running(gate):
    gate.EXP_STATE_FILE.write_text(json.dumps({"status": "retired"}), encoding="utf-8")
    out = gate.evaluate()
    assert out["verdict"] == "experiment_not_running"
    assert out["promote"] is False


# ---------------------------------------------------------------------------
# 3. 记录"死仪器"事实：record_daily 的存在不构成采数能力
# ---------------------------------------------------------------------------
def test_record_daily_still_has_no_caller():
    """F-03 的根因是「有记录函数、无调用点」。这条锁住的是事实本身。

    用 AST 找 Call 节点而不是 grep：注释与 docstring 里反复出现 `record_daily`
    （正是本次裁决的叙述），文本匹配会把自己写的解释当成调用点。
    如果将来真有人接线，本用例会红——那时应当同步删除本文与模块顶部的退役注释，
    而不是让"已退役"的叙述继续留在代码里变成新的失真。
    """
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    def_files: set[str] = set()
    calls: list[str] = []
    for sub in ("src", "scripts"):
        base = root / sub
        if not base.exists():
            continue
        for py in base.rglob("*.py"):
            try:
                src_text = py.read_text(encoding="utf-8", errors="ignore")
                tree = ast.parse(src_text)
            except (OSError, SyntaxError):
                continue
            rel = py.relative_to(root).as_posix()
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name == "record_daily":
                    def_files.add(rel)
                    continue  # 定义本身不算调用
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "record_daily"
                ):
                    calls.append(f"{rel}:{node.lineno}")

    assert def_files == {"scripts/phase2_ab_gate.py"}, f"record_daily 定义位置变了: {def_files}"
    assert calls == [], (
        "record_daily 出现了调用点，说明采数链可能已被接通；"
        f"请复核 F-03 退役结论是否仍然成立：{calls}"
    )
