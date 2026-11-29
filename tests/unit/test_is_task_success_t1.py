"""T-1 回归测试：_is_task_success 对 evaluation 返回值形态的判定。

背景（2026-09-20）：task_evaluate 原返回 (should_retrain, reason) 元组，
should_retrain=False（决策"策略微调"）时被 `result[0] is not False` 误判 FAILED。
修复后 evaluation 成功路径返回 {"status":"SUCCESS", ...} dict。
本测试覆盖：修复后形态、历史兼容形态、失败路径，确保判定正确且评估不再假失败。
"""
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from app.scheduler.helpers import _is_task_success


def test_eval_success_should_retrain_false():
    # 本轮根因：决策"策略微调" -> should_retrain=False，必须判成功
    r = {"status": "SUCCESS", "should_retrain": False, "reason": "表现很好", "decision": "策略微调"}
    assert _is_task_success(r) is True


def test_eval_success_should_retrain_true():
    r = {"status": "SUCCESS", "should_retrain": True, "reason": "表现一般", "decision": "轻量训练+策略微调"}
    assert _is_task_success(r) is True


def test_eval_failure_path_bare_false():
    # task_evaluate 失败路径 return False（裸 bool）-> 必须判失败
    assert _is_task_success(False) is False


def test_legacy_tuple_false_err():
    # M-23 历史兼容：(False, "错误信息") -> 失败
    assert _is_task_success((False, "错误信息")) is False


def test_legacy_tuple_true_ok():
    assert _is_task_success((True, "ok")) is True


def test_none_is_failure():
    assert _is_task_success(None) is False


def test_empty_tuple_failure():
    assert _is_task_success(()) is False


def test_nonempty_dict_no_status_is_success():
    # 返回了非空 dict 但没有 status 字段 -> 有产出即成功
    assert _is_task_success({"should_retrain": False, "reason": "x"}) is True


def test_status_completed():
    assert _is_task_success({"status": "COMPLETED"}) is True


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print("PASS", t.__name__)
        except AssertionError as e:
            failed += 1
            print("FAIL", t.__name__, "->", e)
    print(f"\n{failed} failed / {len(tests)} total")
    sys.exit(1 if failed else 0)
