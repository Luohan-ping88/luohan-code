"""动作验证与学习回灌单测（闭环监督·阶段 3）。

覆盖：周期差（含跨年）、无执行/执行异常、validate_signal 刷新与无 edge 降级、
collect_more_data 数据前进/停滞/回退、incremental_retrain 新模型落盘、
熔断触发/自动复位/手动复位。所有写操作走 tmp_path，不碰生产 logs/ 与 models/。
"""
import json
from datetime import datetime

import src.core.supervisor.action_verifier as av
from src.core.supervisor.action_verifier import (
    _apply_breaker,
    _new_entry,
    _read_json,
    _ts_ge,
    cycle_gap,
    verify_action,
    verify_and_learn,
)

FAST_VERIFY = {"pending_max_cycles": 2, "no_edge_threshold": 1}
FAST_BREAKER = {"failure_threshold": 1, "reset_after_cycles": 3}


def _write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _exec(action, cycle, ts, result="ok", executed=True, detail=""):
    return {
        "action": action,
        "cycle": cycle,
        "timestamp": ts,
        "executed": executed,
        "result": result,
        "detail": detail,
    }


def _run(root, *, last_execution=None, prev=None, cycle="2026312",
         verify_cfg=None, breaker_cfg=None, reset=False):
    return verify_and_learn(
        last_execution=last_execution,
        prev_verify_state=prev,
        root=root,
        current_cycle=cycle,
        verify_cfg=verify_cfg if verify_cfg is not None else FAST_VERIFY,
        breaker_cfg=breaker_cfg if breaker_cfg is not None else FAST_BREAKER,
        reset_breaker=reset,
    )


class TestCycleGap:
    def test_same_and_adjacent(self):
        assert cycle_gap(2026311, 2026311) == 0
        assert cycle_gap(2026312, 2026311) == 1

    def test_year_rollover(self):
        assert cycle_gap(2027001, 2026366) == 1

    def test_invalid_or_reverse(self):
        assert cycle_gap("bad", 2026311) is None
        assert cycle_gap(2026310, 2026311) is None

    def test_iso_timestamp_fallback(self):
        """畸形期号按 ISO 时间戳整日差近似；7 位期号跨年逻辑不受影响。"""
        assert cycle_gap("2026-11-22T01:00:00+08:00", "2026-11-20T01:00:00+08:00") == 2
        assert cycle_gap("2026-11-22T01:00:00", "2026-11-22T09:00:00") == 0
        assert cycle_gap("2026-11-20T01:00:00", "2026-11-22T01:00:00") is None
        assert cycle_gap("2026-11-22", "bad") is None
        # 跨年 7 位期号保持原语义
        assert cycle_gap(2027001, 2026366) == 1


class TestNoExecution:
    def test_not_applicable_and_closed(self, tmp_path):
        out = _run(tmp_path)
        assert out["guard"]["all_closed"] is True
        assert out["state"]["tracking"] == {}
        assert out["last_verify"] is None
        assert out["state"]["schema"] == "pl5.auto_action_verify/1.0"


class TestExecutionError:
    def test_error_counts_and_trips(self, tmp_path):
        prev = None
        for i in range(1, 4):
            cycle = f"202631{i}"
            ex = _exec("validate_signal", cycle, f"2026-11-2{i}T01:00:00+08:00",
                       result="error", executed=False, detail="boom")
            out = _run(tmp_path, last_execution=ex, prev=prev, cycle=cycle,
                       breaker_cfg={"failure_threshold": 3, "reset_after_cycles": 3})
            prev = out["state"]
        entry = prev["tracking"]["validate_signal"]
        assert entry["status"] == "failed"
        assert entry["failed"] == 3 and entry["consecutive_bad"] == 3
        assert prev["breaker"]["validate_signal"]["open"] is True
        assert prev["guard"]["open_actions"] == ["validate_signal"]


class TestValidateSignal:
    def test_verified_when_state_fresh(self, tmp_path):
        _write(tmp_path / "models" / "signal_gate_state.json", {
            "verdict": "EDGE", "fdr_edge": True, "updated_at": "2026-11-22T02:00:00",
        })
        ex = _exec("validate_signal", "2026311", "2026-11-22T01:00:00+08:00")
        out = _run(tmp_path, last_execution=ex, cycle="2026312",
                   verify_cfg={"pending_max_cycles": 2, "no_edge_threshold": 3})
        entry = out["state"]["tracking"]["validate_signal"]
        assert entry["status"] == "verified" and entry["verified"] == 1
        assert out["guard"]["all_closed"] is True

    def test_stale_state_failed(self, tmp_path):
        _write(tmp_path / "models" / "signal_gate_state.json", {
            "verdict": "BELOW_GATE", "fdr_edge": False, "updated_at": "2026-11-22T00:00:00",
        })
        ex = _exec("validate_signal", "2026311", "2026-11-22T01:00:00+08:00")
        out = _run(tmp_path, last_execution=ex, cycle="2026312")
        assert out["state"]["tracking"]["validate_signal"]["status"] == "failed"

    def test_no_edge_streak_trips_breaker(self, tmp_path):
        _write(tmp_path / "models" / "signal_gate_state.json", {
            "verdict": "BELOW_GATE", "fdr_edge": False, "updated_at": "2026-11-22T02:00:00",
        })
        ex = _exec("validate_signal", "2026311", "2026-11-22T01:00:00+08:00")
        out = _run(tmp_path, last_execution=ex, cycle="2026312")
        entry = out["state"]["tracking"]["validate_signal"]
        assert entry["status"] == "ineffective"
        assert out["guard"]["open_actions"] == ["validate_signal"]
        # 2026-12-14：无 edge 属「动作无效」，不得写成「验证未通过」（易误读为链路故障）
        assert "动作无效" in out["guard"]["reason"]
        assert "验证未通过" not in out["guard"]["reason"]


class TestCollectMoreData:
    def test_pending_then_verified(self, tmp_path):
        _write(tmp_path / "models" / "data_version.json", {"latest_period": "2026311", "record_count": 1})
        ex = _exec("collect_more_data", "2026311", "2026-11-22T01:00:00+08:00")
        first = _run(tmp_path, last_execution=ex, cycle="2026311")
        assert first["state"]["tracking"]["collect_more_data"]["status"] == "pending"

        _write(tmp_path / "models" / "data_version.json", {"latest_period": "2026312", "record_count": 2})
        second = _run(tmp_path, prev=first["state"], cycle="2026312")
        entry = second["state"]["tracking"]["collect_more_data"]
        assert entry["status"] == "verified" and entry["verified"] == 1

    def test_stalled_escalates_to_ineffective(self, tmp_path):
        _write(tmp_path / "models" / "data_version.json", {"latest_period": "2026311", "record_count": 1})
        ex = _exec("collect_more_data", "2026311", "2026-11-22T01:00:00+08:00")
        first = _run(tmp_path, last_execution=ex, cycle="2026311")
        later = _run(tmp_path, prev=first["state"], cycle="2026314")
        entry = later["state"]["tracking"]["collect_more_data"]
        assert entry["status"] == "ineffective"
        assert later["guard"]["open_actions"] == ["collect_more_data"]

    def test_regressed_failed(self, tmp_path):
        _write(tmp_path / "models" / "data_version.json", {"latest_period": "2026310", "record_count": 1})
        ex = _exec("collect_more_data", "2026311", "2026-11-22T01:00:00+08:00")
        out = _run(tmp_path, last_execution=ex, cycle="2026312")
        assert out["state"]["tracking"]["collect_more_data"]["status"] == "failed"


class TestIncrementalRetrain:
    def test_pending_until_new_save(self, tmp_path):
        _write(tmp_path / "models" / "model_version_log.json", [
            {"timestamp": "2026-11-20T01:00:00", "operation": "save", "to_version": "V1"},
        ])
        ex = _exec("incremental_retrain", "2026311", "2026-11-22T01:00:00+08:00")
        first = _run(tmp_path, last_execution=ex, cycle="2026312")
        assert first["state"]["tracking"]["incremental_retrain"]["status"] == "pending"

        _write(tmp_path / "models" / "model_version_log.json", [
            {"timestamp": "2026-11-20T01:00:00", "operation": "save", "to_version": "V1"},
            {"timestamp": "2026-11-22T03:00:00", "operation": "save", "to_version": "V2"},
        ])
        second = _run(tmp_path, prev=first["state"], cycle="2026313")
        entry = second["state"]["tracking"]["incremental_retrain"]
        assert entry["status"] == "verified"
        assert entry["evidence"]["latest_version"] == "V2"

    def test_unconsumed_escalates(self, tmp_path):
        _write(tmp_path / "models" / "model_version_log.json", [])
        ex = _exec("incremental_retrain", "2026311", "2026-11-22T01:00:00+08:00")
        first = _run(tmp_path, last_execution=ex, cycle="2026311")
        later = _run(tmp_path, prev=first["state"], cycle="2026314")
        assert later["state"]["tracking"]["incremental_retrain"]["status"] == "ineffective"


class TestBreakerReset:
    def _trip(self, tmp_path):
        prev = None
        for i in range(1, 4):
            cycle = f"202631{i}"
            ex = _exec("validate_signal", cycle, f"2026-11-2{i}T01:00:00+08:00",
                       result="error", executed=False)
            prev = _run(tmp_path, last_execution=ex, prev=prev, cycle=cycle,
                        breaker_cfg={"failure_threshold": 3, "reset_after_cycles": 3})["state"]
        assert prev["breaker"]["validate_signal"]["open"] is True
        return prev

    def test_auto_reset_after_interval(self, tmp_path):
        prev = self._trip(tmp_path)
        out = _run(tmp_path, prev=prev, cycle="2026316")
        assert out["state"]["breaker"]["validate_signal"]["open"] is False
        assert out["guard"]["all_closed"] is True
        assert "自动复位" in out["state"]["breaker"]["validate_signal"]["reason"]

    def test_manual_reset(self, tmp_path):
        prev = self._trip(tmp_path)
        out = _run(tmp_path, prev=prev, cycle="2026313", reset=True)
        assert out["state"]["breaker"]["validate_signal"]["open"] is False
        assert out["state"]["tracking"]["validate_signal"]["consecutive_bad"] == 0
        assert out["guard"]["all_closed"] is True


class TestPendingSinceContinuity:
    """P0-D：连续执行时 pending 起点必须跨周期保留，否则熔断空转。"""

    def test_new_entry_keeps_pending_since_when_prev_pending(self):
        prev = {"status": "pending", "pending_since": "2026311", "consecutive_bad": 2}
        entry = _new_entry(prev, "2026312", "ts-2026312")
        assert entry["status"] == "pending"
        assert entry["pending_since"] == "2026311", "上条 pending 时起点被重置 ⇒ 攻击用例应红"
        assert entry["consecutive_bad"] == 2
        assert entry["exec_cycle"] == "2026312"

    def test_new_entry_resets_pending_since_on_terminal_prev(self):
        for status in ("verified", "failed", "ineffective"):
            prev = {"status": status, "pending_since": "2026311"}
            assert _new_entry(prev, "2026312", "ts")["pending_since"] == "2026312"
        assert _new_entry(None, "2026312", "ts")["pending_since"] == "2026312"
        # pending 但起点缺失时也要能自愈
        assert _new_entry({"status": "pending"}, "2026312", "ts")["pending_since"] == "2026312"

    def test_consecutive_exec_escalates_and_trips_breaker(self, tmp_path):
        """同一动作连续 3 周期执行且始终 pending：第 3 周期升级 ineffective 并累积 bad。"""
        _write(tmp_path / "models" / "model_version_log.json", [])  # 永远 pending
        prev = None
        bads: list[int] = []
        for i in range(1, 10):
            cycle = f"202631{i}"
            ex = _exec("incremental_retrain", cycle, f"2026-11-2{i}T01:00:00+08:00")
            out = _run(
                tmp_path,
                last_execution=ex,
                prev=prev,
                cycle=cycle,
                verify_cfg={"pending_max_cycles": 2, "no_edge_threshold": 3},
                breaker_cfg={"failure_threshold": 3, "reset_after_cycles": 100},
            )
            prev = out["state"]
            entry = prev["tracking"]["incremental_retrain"]
            bads.append(entry["consecutive_bad"])
            if i == 3:
                assert entry["status"] == "ineffective"
                assert entry["detail"].startswith("连续 2 周期未见生效")
            if i == 4:
                # 上条 ineffective ⇒ 起点重置、状态回 pending，但 bad 不丢失
                assert entry["status"] == "pending"
        assert bads == [0, 0, 1, 1, 1, 2, 2, 2, 3]
        assert prev["breaker"]["incremental_retrain"]["open"] is True
        assert prev["guard"]["open_actions"] == ["incremental_retrain"]

    def test_interrupted_exec_keeps_bad_count(self, tmp_path):
        """中断执行一周期后 bad 应保持，而不是被冻结/清零。"""
        _write(tmp_path / "models" / "model_version_log.json", [])
        breaker_cfg = {"failure_threshold": 3, "reset_after_cycles": 100}
        prev = None
        for i in range(1, 4):
            cycle = f"202631{i}"
            ex = _exec("incremental_retrain", cycle, f"2026-11-2{i}T01:00:00+08:00")
            prev = _run(tmp_path, last_execution=ex, prev=prev, cycle=cycle,
                        breaker_cfg=breaker_cfg)["state"]
        assert prev["tracking"]["incremental_retrain"]["consecutive_bad"] == 1

        skipped = _run(tmp_path, prev=prev, cycle="2026314", breaker_cfg=breaker_cfg)["state"]
        assert skipped["tracking"]["incremental_retrain"]["consecutive_bad"] == 1

        ex = _exec("incremental_retrain", "2026315", "2026-11-25T01:00:00+08:00")
        resumed = _run(tmp_path, last_execution=ex, prev=skipped, cycle="2026315",
                       breaker_cfg=breaker_cfg)["state"]
        assert resumed["tracking"]["incremental_retrain"]["consecutive_bad"] == 1


class TestNoEdgeStreakSource:
    """P1-J：no_edge_streak 必须依据判定量 edge_detected，而非诊断量 fdr_edge。"""

    def test_fdr_edge_true_but_edge_not_detected_counts_no_edge(self, tmp_path):
        _write(tmp_path / "models" / "signal_gate_state.json", {
            "verdict": "BELOW_GATE", "fdr_edge": True, "edge_detected": False,
            "updated_at": "2026-11-22T02:00:00",
        })
        ex = _exec("validate_signal", "2026311", "2026-11-22T01:00:00+08:00")
        out = _run(
            tmp_path, last_execution=ex, cycle="2026312",
            verify_cfg={"pending_max_cycles": 2, "no_edge_threshold": 1},
        )
        entry = out["state"]["tracking"]["validate_signal"]
        assert entry["evidence"]["fdr_edge"] is True
        assert entry["evidence"]["edge_detected"] is False
        assert entry["no_edge_streak"] == 1, "fdr_edge=True 不应掩盖 edge_detected=False"
        assert entry["status"] == "ineffective"

    def test_legacy_state_falls_back_to_fdr_edge(self, tmp_path):
        _write(tmp_path / "models" / "signal_gate_state.json", {
            "verdict": "EDGE", "fdr_edge": True,  # 老状态文件无 edge_detected
            "updated_at": "2026-11-22T02:00:00",
        })
        ex = _exec("validate_signal", "2026311", "2026-11-22T01:00:00+08:00")
        out = _run(
            tmp_path, last_execution=ex, cycle="2026312",
            verify_cfg={"pending_max_cycles": 2, "no_edge_threshold": 1},
        )
        entry = out["state"]["tracking"]["validate_signal"]
        assert entry["status"] == "verified"
        assert entry["evidence"]["edge_detected"] is True
        assert entry["no_edge_streak"] == 0


def test_breaker_reason_separates_failed_from_ineffective():
    """failed 仍写「验证未通过」；ineffective 写「动作无效」（2026-12-14 文案区分）。"""
    failed = {"x": {"status": "failed", "consecutive_bad": 3}}
    b = _apply_breaker({}, failed, "2026312", {"failure_threshold": 3, "reset_after_cycles": 5}, False)
    assert "验证未通过" in b["reason"]

    ineff = {"y": {"status": "ineffective", "consecutive_bad": 3}}
    b2 = _apply_breaker({}, ineff, "2026312", {"failure_threshold": 3, "reset_after_cycles": 5}, False)
    assert "动作无效" in b2["reason"]
    assert "验证未通过" not in b2["reason"]


# ───────────────────────── 降级 / 异常分支（2026-12-14 补齐）─────────────────────────


class TestReadJsonDegrade:
    """_read_json 对缺失/损坏文件必须 fail-open 返回 {}，不得向上抛。"""

    def test_missing_file_returns_empty(self, tmp_path):
        assert _read_json(tmp_path / "no_such_file.json") == {}

    def test_corrupt_file_returns_empty(self, tmp_path):
        path = tmp_path / "corrupt.json"
        path.write_text("{not valid json", encoding="utf-8")
        assert _read_json(path) == {}


class TestCycleGapEdgeCases:
    """cycle_gap 剩余分支：混合时区 ISO 回退、跨年跳 >1 年、非 7 位整数。"""

    def test_iso_fallback_mixed_tzinfo(self):
        # 一端 tz-aware、一端 naive：剥 tz 后按本地墙钟比整日差（98-99）
        assert cycle_gap("2026-11-22T01:00:00+08:00", "2026-11-21T01:00:00") == 1

    def test_multi_year_jump(self):
        # cy > by+1：(cy-by)*366 - b_issue + c_issue（113）
        assert cycle_gap(2028001, 2026365) == 368

    def test_non_seven_digit_ints(self):
        # 两端均为整数但 < 1_000_000：直接差（114）
        assert cycle_gap(105, 100) == 5


class TestTsGeDegrade:
    """_ts_ge 任一输入不可解析（None）→ None，不做判断。"""

    def test_either_none_returns_none(self):
        now = datetime.now()
        assert _ts_ge(None, None) is None
        assert _ts_ge(now, None) is None
        assert _ts_ge(None, now) is None


class TestVerifyActionDegrade:
    """逐动作验证的降级路径：状态缺失/缺字段/未知动作/异常一律 fail-safe。"""

    def test_validate_signal_missing_state(self, tmp_path):
        status, detail, evidence = verify_action("validate_signal", tmp_path, {})
        assert status == "failed"
        assert "信号门状态缺失" in detail
        assert evidence == {}

    def test_validate_signal_missing_verdict(self, tmp_path):
        _write(tmp_path / "models" / "signal_gate_state.json", {
            "fdr_edge": False, "edge_detected": False,
            "updated_at": "2026-11-22T02:00:00",
        })
        status, detail, evidence = verify_action("validate_signal", tmp_path, {})
        assert status == "failed"
        assert "缺少 verdict" in detail
        assert evidence["edge_detected"] is False

    def test_collect_more_data_missing_state(self, tmp_path):
        status, detail, _ = verify_action("collect_more_data", tmp_path, {})
        assert status == "pending"
        assert "数据版本状态缺失" in detail

    def test_collect_more_data_unparseable_period(self, tmp_path):
        _write(tmp_path / "models" / "data_version.json", {"latest_period": "not-an-int"})
        status, detail, evidence = verify_action("collect_more_data", tmp_path, {})
        assert status == "pending"
        assert "期号不可比较" in detail
        assert evidence["latest_period"] == "not-an-int"

    def test_incremental_retrain_missing_log(self, tmp_path):
        status, detail, _ = verify_action("incremental_retrain", tmp_path, {})
        assert status == "pending"
        assert "模型版本日志缺失" in detail

    def test_unknown_action_not_applicable(self, tmp_path):
        status, detail, evidence = verify_action("no_such_action", tmp_path, {})
        assert status == "not_applicable"
        assert "no_such_action" in detail
        assert "无验证口径" in detail
        assert evidence == {}

    def test_verifier_exception_degrades_to_pending(self, tmp_path, monkeypatch):
        def boom(root, entry):
            raise RuntimeError("disk full")
        monkeypatch.setitem(av._VERIFIERS, "boom", boom)
        status, detail, evidence = verify_action("boom", tmp_path, {})
        assert status == "pending"
        assert "验证异常(降级 pending)" in detail
        assert "disk full" in detail
        assert evidence == {}


class TestCycleDedup:
    """同一周期已检查过的 pending 项不再重复验证（last_check_cycle 去重）。"""

    def test_pending_already_checked_this_cycle_is_skipped(self, tmp_path):
        prev = {
            "tracking": {
                "validate_signal": {
                    "exec_cycle": "2026311",
                    "exec_ts": "2026-11-22T01:00:00+08:00",
                    "status": "pending",
                    "detail": "待验证",
                    "evidence": {},
                    "verified": 0, "failed": 0, "ineffective": 0,
                    "consecutive_bad": 0, "no_edge_streak": 0,
                    "pending_since": "2026311",
                    "last_check_cycle": "2026312",  # == current_cycle
                },
            },
            "breaker": {},
        }
        out = _run(tmp_path, prev=prev, cycle="2026312")
        entry = out["state"]["tracking"]["validate_signal"]
        # 未被重新验证：状态保持 pending、计数不增、无 verification 记录（347）
        assert entry["status"] == "pending"
        assert entry["verified"] == 0 and entry["failed"] == 0
        assert entry["last_check_cycle"] == "2026312"
        assert out["last_verify"] is None
        assert out["state"]["last_verify"] is None
