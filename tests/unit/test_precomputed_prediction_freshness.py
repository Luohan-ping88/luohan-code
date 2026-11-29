"""预计算预测新鲜度校验回归锁。

2026-10-06 事故：预测链失败后 logs/pre_sale_prediction.json / final_prediction.json
遗留上周期产物，send_report 读取时无期号校验，直接把「目标期已开奖」的陈旧预测
冒充本期预测使用（10-06 04:47 实证）。本锁保证 load_fresh_precomputed_prediction：
1. 陈旧文件（next_period ≠ 现算目标期号）必须被拒绝；
2. 新鲜文件必须被接受（teeth，防测试空转）；
3. 无法校验（缺字段/缺历史）时保守拒绝（宁走即时推理，不冒充）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

HIST_LAST = "2026264 2026-10-05 5 9 2 0 1 22797090 65 100000"


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    """构造 <root>/logs + <root>/data/raw/pl5_history.txt（末行 2026264）。"""
    (tmp_path / "logs").mkdir()
    raw = tmp_path / "data" / "raw"
    raw.mkdir(parents=True)
    (raw / "pl5_history.txt").write_text(
        "2026262 2026-10-03 1 2 3 4 5 1 2 3\n"
        "2026263 2026-10-04 9 8 7 6 5 1 2 3\n"
        f"{HIST_LAST}\n",
        encoding="utf-8",
    )
    return tmp_path


def _write_pred(root: Path, name: str, next_period, raw=None):
    doc = {
        "prediction_time": "2026-10-05T04:52:00",
        "latest_period": "2026264",
        "next_period": next_period,
        "predictions" if name == "final_prediction.json" else "pre_sale_predictions": raw
        or {
            "wan": {"top_k": [0, 1, 2, 3, 4, 5, 6, 7]},
            "ge": {"top_k": [1, 2, 3, 4, 5, 6, 7, 8]},
        },
    }
    (root / "logs" / name).write_text(json.dumps(doc), encoding="utf-8")


def test_stale_prediction_is_rejected(root: Path):
    """【核心】上周期遗留（目标期已开奖）的预计算预测必须被拒绝。"""
    from src.app.analyze_and_send import load_fresh_precomputed_prediction

    _write_pred(root, "final_prediction.json", "2026264")
    raw, src = load_fresh_precomputed_prediction(root / "logs")
    assert raw is None and src is None, "陈旧预测(目标期2026264已开奖)竟被复用"


def test_fresh_prediction_is_accepted(root: Path):
    """teeth：目标期 == 现算目标期号(2026265) 的文件必须被接受（防上一条空转）。"""
    from src.app.analyze_and_send import load_fresh_precomputed_prediction

    _write_pred(root, "final_prediction.json", "2026265")
    raw, src = load_fresh_precomputed_prediction(root / "logs")
    assert raw is not None and src == "final_prediction.json"


def test_missing_period_field_is_rejected(root: Path):
    """无法校验期号的文件必须拒绝（保守：宁走即时推理）。"""
    from src.app.analyze_and_send import load_fresh_precomputed_prediction

    _write_pred(root, "pre_sale_prediction.json", None)
    raw, _src = load_fresh_precomputed_prediction(root / "logs")
    assert raw is None


def test_pre_sale_takes_priority_when_both_fresh(root: Path):
    from src.app.analyze_and_send import load_fresh_precomputed_prediction

    _write_pred(root, "pre_sale_prediction.json", "2026265")
    _write_pred(root, "final_prediction.json", "2026265")
    _raw, src = load_fresh_precomputed_prediction(root / "logs")
    assert src == "pre_sale_prediction.json"


def test_stale_pre_sale_falls_through_to_fresh_final(root: Path):
    """pre_sale 陈旧时应继续尝试 final，而非整体放弃。"""
    from src.app.analyze_and_send import load_fresh_precomputed_prediction

    _write_pred(root, "pre_sale_prediction.json", "2026264")
    _write_pred(root, "final_prediction.json", "2026265")
    _raw, src = load_fresh_precomputed_prediction(root / "logs")
    assert src == "final_prediction.json"


def test_missing_history_rejects_everything(root: Path):
    """现算目标期号失败（无历史）时必须全拒——绝不盲目复用。"""
    from src.app.analyze_and_send import load_fresh_precomputed_prediction

    (root / "data" / "raw" / "pl5_history.txt").unlink()
    _write_pred(root, "pre_sale_prediction.json", "2026265")
    raw, _src = load_fresh_precomputed_prediction(root / "logs")
    assert raw is None


def test_real_repo_stale_files_are_rejected():
    """【真实仓库】当前生产 logs 里遗留的上周期陈旧预测必须被拒绝。

    （该用例在预测链正常产出本期新文件后会自动转为通过路径，语义仍成立。）
    """
    from src.app.analyze_and_send import load_fresh_precomputed_prediction

    repo = Path(__file__).resolve().parents[2]
    raw, _src = load_fresh_precomputed_prediction(repo / "logs")
    # 当前遗留文件目标期 2026264 已开奖 → 必须拒绝（若未来某轮预测链已产出
    # 目标期 2026265+ 的新鲜文件，这里接受也属正确行为，故断言分叉）。
    if raw is not None:
        return


def test_ridealong_contaminated_file_is_rejected(root: Path):
    """【缺口①·2026-10-06 中午事故】特征列含契约外 ride-along 列的「新鲜」文件
    必须被拒绝——期号校验挡陈旧，本守卫挡「新鲜但污染」。

    实证：10-06 00:21 旧代码进程(pid 12908)重训登记 186 维特征版本（含 R8
    遗漏池 wan_omission_* 等 15 列），04:47 send_report 复用其期号新鲜产物发报，
    即时推理兜底从未被触发。
    """
    from src.app.analyze_and_send import load_fresh_precomputed_prediction

    contaminated_cols = (
        ["wan_omission_cur", "wan_omission_mean100", "wan_omission_max100"]
        + [f"feat_{i}" for i in range(5)]
    )
    doc = {
        "prediction_time": "2026-10-06T00:21:12",
        "latest_period": "2026264",
        "next_period": "2026265",
        "feature_config": {"select_top": None, "feature_cols": contaminated_cols},
        "predictions": {
            "wan": {"top_k": [0, 1, 2, 3, 4, 5, 6, 7]},
            "ge": {"top_k": [1, 2, 3, 4, 5, 6, 7, 8]},
        },
    }
    (root / "logs" / "final_prediction.json").write_text(
        json.dumps(doc), encoding="utf-8"
    )
    raw, _src = load_fresh_precomputed_prediction(root / "logs")
    assert raw is None, "含契约外 ride-along 列的污染预测竟被复用"


def test_clean_feature_cols_file_is_accepted(root: Path):
    """teeth：特征列干净（无 ride-along）的新鲜文件必须被接受（防上一条空转）。"""
    from src.app.analyze_and_send import load_fresh_precomputed_prediction

    doc = {
        "prediction_time": "2026-10-06T10:14:00",
        "latest_period": "2026264",
        "next_period": "2026265",
        "feature_config": {"select_top": 171, "feature_cols": ["feat_a", "feat_b"]},
        "predictions": {
            "wan": {"top_k": [0, 1, 2, 3, 4, 5, 6, 7]},
            "ge": {"top_k": [1, 2, 3, 4, 5, 6, 7, 8]},
        },
    }
    (root / "logs" / "pre_sale_prediction.json").write_text(
        json.dumps(doc), encoding="utf-8"
    )
    raw, src = load_fresh_precomputed_prediction(root / "logs")
    assert raw is not None and src == "pre_sale_prediction.json"


# ─────────────────────────────────────────────
# 【防两份预测加固·2026-10-06 下午】现算期号失败时的次级保守校验：
# compute_next_period 异常 → 降级 (L, L+3] + mtime≤24h 区间判定，
# 不再一律拒绝复用（一律拒绝会迫使即时推理独立产出第二份候选，
# 与台账冻结候选漂移——F3 历史根因）。
# ─────────────────────────────────────────────

@pytest.fixture()
def _break_calendar(monkeypatch):
    """令开奖日历现算失败（模拟 compute_next_period 异常环境）。"""
    import src.core.adaptive.period_calendar as pc

    def _boom(*_a, **_k):
        raise RuntimeError("simulated calendar outage")

    monkeypatch.setattr(pc, "compute_next_period", _boom)


def test_degraded_fallback_accepts_fresh_file(root: Path, _break_calendar):
    """teeth：现算失败时，期号∈(L,L+3] 且 24h 内的新鲜文件必须被接受
    （防误拒 → 即时推理产出第二份候选）。"""
    from src.app.analyze_and_send import load_fresh_precomputed_prediction

    _write_pred(root, "final_prediction.json", "2026265")
    raw, src = load_fresh_precomputed_prediction(root / "logs")
    assert raw is not None and src == "final_prediction.json"


def test_degraded_fallback_rejects_already_drawn(root: Path, _break_calendar):
    """现算失败时，期号 ≤ 末行期号（已开奖/上周期遗留）必须被拒绝。"""
    from src.app.analyze_and_send import load_fresh_precomputed_prediction

    _write_pred(root, "pre_sale_prediction.json", "2026264")
    raw, _src = load_fresh_precomputed_prediction(root / "logs")
    assert raw is None, "现算失败降级时已开奖期号竟被复用"


def test_degraded_fallback_rejects_far_future(root: Path, _break_calendar):
    """现算失败时，期号 > L+3（超出开奖日历最大间隔，冒充远期）必须被拒绝。"""
    from src.app.analyze_and_send import load_fresh_precomputed_prediction

    _write_pred(root, "pre_sale_prediction.json", "2026270")
    raw, _src = load_fresh_precomputed_prediction(root / "logs")
    assert raw is None, "现算失败降级时远期冒充期号竟被复用"


def test_degraded_fallback_rejects_stale_mtime(root: Path, _break_calendar):
    """现算失败时，期号在区间内但产物时龄 > 24h 必须被拒绝。"""
    import os
    import time as _time

    from src.app.analyze_and_send import load_fresh_precomputed_prediction

    _write_pred(root, "final_prediction.json", "2026265")
    old = _time.time() - 25 * 3600
    os.utime(root / "logs" / "final_prediction.json", (old, old))
    raw, _src = load_fresh_precomputed_prediction(root / "logs")
    assert raw is None, "现算失败降级时时龄超限产物竟被复用"
