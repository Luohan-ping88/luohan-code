"""回归锁：日循环算力成本审计（只读）的解析口径。

冻结三件事：
  c1  `[OPERATION_SUCCESS] <OP> | duration=<ms>` 必须被正确聚合（含 [HH:MM:SS] 前缀行）
  c2  `TASK_SCHEDULE` 是任务级容器（覆盖子操作）⇒ 归 container，不参与按类占比
  c3  wall time 取日志首末时间戳之差（跨零点取模），占比分母恒为 wall 而非各项之和
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _load():
    path = os.path.join(ROOT, "scripts", "cycle_cost_audit.py")
    spec = importlib.util.spec_from_file_location("cost_lock", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


COST = _load()

SAMPLE = """[00:00:00] [INFO] ============================================================
[00:00:00] [INFO] PL5 V10.3 自动调度器
[00:00:00] [INFO] ============================================================
[00:00:10] [INFO] [OPERATION_SUCCESS] TASK_SCHEDULE | duration=120000.00ms | result={'task': 'a'}
[00:00:12] [INFO] [OPERATION_SUCCESS] FEATURE_ENGINEERING | duration=60000.00ms | result={}
[00:00:20] [INFO] [OPERATION_SUCCESS] PREDICTION | duration=50.00ms | result={}
[00:00:21] [INFO] [OPERATION_SUCCESS] PREDICTION | duration=50.00ms | result={}
[00:00:25] [INFO] [OPERATION_SUCCESS] DATA_FETCH | duration=2000.00ms | result={}
[00:00:30] [INFO] [OPERATION_SUCCESS] WEIRD_NEW_OP | duration=3000.00ms | result={}
[00:01:40] [INFO] 单次流程执行成功
"""


def _write(tmp_path, text):
    p = tmp_path / "log.txt"
    p.write_text(text, encoding="utf-8")
    return str(p)


def test_c1_aggregates_ops_with_timestamp_prefix(tmp_path):
    res = COST.audit(_write(tmp_path, SAMPLE))
    ops = {r["op"]: r for r in res["ops"]}
    # 打点行带 [HH:MM:SS] 前缀也必须被解析（曾因 continue 漏掉全部分支）
    assert ops["FEATURE_ENGINEERING"]["count"] == 1
    assert ops["FEATURE_ENGINEERING"]["seconds"] == 60.0
    assert ops["PREDICTION"]["count"] == 2
    assert ops["PREDICTION"]["seconds"] == 0.1
    assert ops["DATA_FETCH"]["seconds"] == 2.0


def test_c2_task_schedule_is_container_not_counted(tmp_path):
    res = COST.audit(_write(tmp_path, SAMPLE))
    ops = {r["op"]: r for r in res["ops"]}
    assert ops["TASK_SCHEDULE"]["class"] == "container"
    assert "TASK_SCHEDULE" not in res["by_class_seconds"]
    # 容器不得把按类汇总放大
    assert "predictive" in res["by_class_seconds"]
    assert res["by_class_seconds"]["predictive"] == 60.1


def test_c3_share_uses_wall_time(tmp_path):
    res = COST.audit(_write(tmp_path, SAMPLE))
    assert res["wall_seconds"] == 100  # 00:00:00 → 00:01:40
    ops = {r["op"]: r for r in res["ops"]}
    assert ops["FEATURE_ENGINEERING"]["share_of_wall"] == 60.0 / 100


def test_c4_unknown_op_goes_to_other_not_dropped(tmp_path):
    res = COST.audit(_write(tmp_path, SAMPLE))
    ops = {r["op"]: r for r in res["ops"]}
    assert ops["WEIRD_NEW_OP"]["class"] == "other"
    assert res["by_class_seconds"]["other"] == 3.0


def test_c5_missing_log_returns_none(tmp_path):
    assert COST.audit(str(tmp_path / "nope.log")) is None


def test_c6_json_output_shape(tmp_path):
    log = _write(tmp_path, SAMPLE)
    out = tmp_path / "cost.json"
    rc = COST.main(["--log", log, "--json-out", str(out), "--quiet"])
    assert rc == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    for key in ("wall_seconds", "ops", "by_class_seconds", "by_class_share_of_wall", "note"):
        assert key in data
    assert data["note"].startswith("TASK_SCHEDULE")


# ───────── c7–c8：标签纠错 + 周期切分（2026-10-21 O-97/降本归因订正） ─────────
_TRAIN_LABEL = """[00:00:00] [INFO] PL5 V10.3 自动调度器
[00:00:10] [INFO] [OPERATION_SUCCESS] FEATURE_ENGINEERING | duration=600000.00ms | result={'positions_trained': 5, 'models': ['stacking']}
[00:10:10] [INFO] [OPERATION_SUCCESS] PREDICTION | duration=50.00ms | result={}
[00:10:20] [INFO] V10.0 特征工程完成: 1694 列, 耗时: 30.00s | 缓存统计: {'size': 1}
[00:10:50] [INFO] V10.0 特征工程完成（缓存）: 1694 列, 耗时: 0.05s
[00:11:00] [INFO] 单次流程执行成功
"""


def test_c7_feature_engineering_label_is_flagged_as_training(tmp_path):
    """⛔ `FEATURE_ENGINEERING` 打点的 result 含 positions_trained ⇒ 实为训练整段，
    必须被标 label_suspect 并产出告警；否则会把 835s 误当特征工程成本。"""
    res = COST.audit(_write(tmp_path, _TRAIN_LABEL))
    ops = {r["op"]: r for r in res["ops"]}
    assert ops["FEATURE_ENGINEERING"]["label_suspect"] is True
    assert ops["FEATURE_ENGINEERING"]["train_like_count"] == 1
    assert ops["PREDICTION"]["label_suspect"] is False
    assert res["label_warnings"], "标签名不副实必须告警，不能静默"


def test_c8_real_feature_engineering_is_measured_separately(tmp_path):
    """真特征工程只认 engineer 完成打点：1 全量(30s) + 1 命中(0.05s)。"""
    res = COST.audit(_write(tmp_path, _TRAIN_LABEL))
    fe = res["real_feature_engineering"]
    assert fe["calls"] == 2 and fe["full_calls"] == 1 and fe["cached_calls"] == 1
    assert fe["per_call_p50"] == 30.0
    assert abs(fe["total_seconds"] - 30.05) < 1e-6


def test_c9_last_cycle_uses_last_banner_segment(tmp_path):
    """O-96：单日志含多轮 ⇒ last_cycle 必须只算最后一段，不得两轮相加。"""
    two = _TRAIN_LABEL + _TRAIN_LABEL
    res = COST.audit(_write(tmp_path, two))
    assert res["cycles_detected"] == 2
    lfe = res["last_cycle"]["real_feature_engineering"]
    assert lfe["calls"] == 2, f"本轮应只有 2 次调用，实得 {lfe['calls']}"
    assert res["real_feature_engineering"]["calls"] == 4
