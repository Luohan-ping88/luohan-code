"""O-35 决策影响门（update_from_archive 的 decision_floor）单元测试。

用真实生产 archive（只读）+ tmp STATE_PATH（零生产写入）：
1. 基线跑：Δw 超过死区 → 正常写盘，meta 含 dw_linf/dw_l1/decision_floor
2. 死区跑：把 cur 权重设为上次 new_w+1e-5 → Δw 必然 <1e-4 → skipped；
   【O-110·2026-10-27】仍落盘（权重不变，仅刷新 updated_at），见
   tests/unit/test_o110_evidence_age_regression.py
3. 回滚跑：decision_floor=0 → 即使 Δw 极小也写盘
4. 兼容性：meta 含 baseline_mode/shrink（pre_deploy_smoke 断言依赖）
"""
import json
import pathlib
import tempfile

import pytest

from src.core.models import online_regret_weights as rw

ROOT = pathlib.Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "data/archive/prediction_archive.json"


@pytest.fixture()
def tmp_state(monkeypatch):
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="pl5_o35_test_"))
    path = tmp / "regret_weights.json"
    monkeypatch.setattr(rw, "STATE_PATH", path)
    return path


def _run(**kw):
    return rw.update_from_archive(ARCHIVE, **kw)


def _write_cur(path, weights: dict):
    path.write_text(
        json.dumps({"weights": {m: round(float(w), 6) for m, w in weights.items()},
                    "updated_at": "2026-09-30T00:00:00+08:00"}),
        encoding="utf-8",
    )


def test_baseline_update_writes_and_records_dw(tmp_state):
    r = _run()
    assert r["ok"] is True
    assert r.get("skipped") in (None, False)
    assert abs(sum(r["weights"].values()) - 1.0) < 1e-6
    m = r["meta"]
    # 兼容性：冒烟脚本断言依赖这些键
    assert m["baseline_mode"] == "mean"
    assert abs(m["shrink"] - 0.30) < 1e-9
    # O-35 新增字段
    assert m["dw_linf"] >= 0 and m["dw_l1"] >= m["dw_linf"]
    assert m["decision_floor"] == rw.DECISION_FLOOR_DEFAULT
    assert m["decision_skipped"] is False
    assert tmp_state.exists(), "正常更新必须写盘"


def test_deadzone_skips_weight_change(tmp_state):
    """乘性更新是几何收敛：new = 0.7·cur·exp(rates) + 0.3·DEFAULT，每期步长
    ≈ 0.69×(cur 距固定点距离)。反复对同一 archive 迭代，步长必然递减到
    死区（1e-4）以内 → 此后 cur≈固定点，dw≈0，每次都应触发死区跳过。

    【O-110·2026-10-27 语义订正】死区跳过的是「权重变更」，不是「写盘」：
    仍落盘刷新 updated_at（否则 48h 后被 EvidenceGuard 判 stale，regret 链静默退出）。
    """
    skipped_at = None
    last_dw = None
    for i in range(60):
        r = _run()
        assert r["ok"] is True
        last_dw = r["meta"]["dw_linf"]
        if r.get("skipped") is True:
            skipped_at = i
            break
    assert skipped_at is not None, (
        f"60 次迭代内应几何收敛到死区（最后 dw_linf={last_dw}）"
    )
    assert last_dw < rw.DECISION_FLOOR_DEFAULT
    # 死区后 cur 停在最后一次写盘值；再跑一次仍应死区（dw 不变）
    r_again = _run()
    assert r_again.get("skipped") is True
    assert r_again["meta"]["dw_linf"] < rw.DECISION_FLOOR_DEFAULT


def _unchanged(path, weights):
    d = json.loads(path.read_text(encoding="utf-8"))
    return all(abs(d["weights"][m] - weights[m]) < 1e-9 for m in rw.MODELS)


def test_rollback_floor_zero_always_writes(tmp_state):
    """decision_floor=0 完全关闭决策影响门 → 保持旧行为：无论 Δw 多小都写盘。
    即使权重已收敛到固定点附近（死区本会触发），floor=0 也必须照常写盘。"""
    # 先迭代到死区（cur≈固定点）
    for _ in range(60):
        r = _run()
        if r.get("skipped") is True:
            break
    # 关闭决策影响门再跑：必须恢复写盘
    r = _run(decision_floor=0)
    assert r["ok"] is True
    assert r.get("skipped") in (None, False), "decision_floor=0 必须保持旧行为（恒写盘）"
    assert r["meta"]["decision_floor"] == 0
    assert tmp_state.exists()


def test_negative_floor_falls_back_to_default(tmp_state):
    r = _run(decision_floor=-1)
    assert r["meta"]["decision_floor"] == rw.DECISION_FLOOR_DEFAULT, "负值回退默认"
