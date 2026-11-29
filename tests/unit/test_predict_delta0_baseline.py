"""Δ=0 基线完整性回归锁（配合 scripts/predict_delta0.py）。

背景
----
`predict()` 是每天 2,000+ 次调用的热路径，重构无法靠"测试绿"自证行为未变。
2026-11-05 建立了 `deliverables/engineering-assurance/baselines/predict-delta0.json`
作为验收基线；本文件只做**零成本的结构校验**（不加载模型、不跑推理），
防止基线被误删/误改/格式漂移后，重构时才发现"没有可比对象"。

真正的等价性验证仍需人工跑：
    python scripts/predict_delta0.py --check
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_BASELINE = _ROOT / "deliverables" / "engineering-assurance" / "baselines" / "predict-delta0.json"
_POSITIONS = {"wan", "qian", "bai", "shi", "ge"}


@pytest.fixture(scope="module")
def baseline() -> dict:
    if not _BASELINE.exists():
        pytest.fail(
            f"Δ=0 基线缺失: {_BASELINE}。"
            "predict 重构前必须先跑 `python scripts/predict_delta0.py --snapshot` 重建。"
        )
    return json.loads(_BASELINE.read_text(encoding="utf-8"))


def test_meta_contract(baseline: dict) -> None:
    meta = baseline["meta"]
    assert meta["period"] == 2026295
    assert meta["n_features"] == 171, "特征契约 171 列；变动说明契约已改，基线需重建"
    assert meta["seed_env"] == "1"
    assert meta["weights_mode"] == "fixed_uniform", (
        "基线必须用固定权重（动态权重每次调用会更新 regret 权重，不可复现）"
    )
    assert meta["runs"] >= 3, "噪声带至少需 3 次重复"


def test_positions_complete(baseline: dict) -> None:
    positions = baseline["result"]["positions"]
    assert set(positions) == _POSITIONS
    for pos in _POSITIONS:
        payload = positions[pos]
        assert len(payload["top_k"]) == 8, f"{pos} top_k 必须为 8（契约 CONTRACT_TOPK=8）"
        assert len(payload["probabilities"]) == 8
        probs = payload["probabilities"]
        assert all(isinstance(p, (int, float)) for p in probs)
        # 注意：probabilities 是 top-8 截断，不是全 10 位分布 ⇒ 只能断言 (0, 1]，
        # 完整归一性由 fusion_trace 的 p_final（10 维）保证，见下。
        assert 0.0 < sum(probs) <= 1.0 + 1e-9, f"{pos} top-8 概率和越界: {sum(probs)}"

    traces = baseline["result"]["fusion_trace"]
    assert len(traces) == 5, "融合 trace 必须覆盖 5 个位置"
    for rec in traces:
        vec = rec["trace"].get("p_final")
        assert vec is not None, f"{rec['position']} 缺 p_final 快照"
        assert len(vec) == 10, f"{rec['position']} p_final 维度应为 10"
        assert abs(sum(vec) - 1.0) < 1e-6, f"{rec['position']} p_final 未归一: {sum(vec)}"


def test_noise_band_is_zero(baseline: dict) -> None:
    """固定权重下同代码重复调用应逐位一致；若出现非零噪声，说明引入了新的不确定性源。"""
    band = baseline["noise_band"]
    assert band, "噪声带为空，基线不完整"
    dirty = {k: v for k, v in band.items() if v not in (0, 0.0)}
    assert not dirty, f"固定权重下不应存在非零噪声，异常字段 {list(dirty)[:5]}"


def test_negative_sentinel_is_sensitive(baseline: dict) -> None:
    """负向哨兵：确认比对器对 ±0.01 的改动敏感（防 [*] 折叠类漏检复发）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "predict_delta0", _ROOT / "scripts" / "predict_delta0.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    tampered = json.loads(json.dumps(baseline["result"]))
    tampered["positions"]["wan"]["probabilities"][0] += 0.01
    diffs = mod._check_against(tampered, baseline["result"], baseline["noise_band"])
    assert any("probabilities[0]" in d for d in diffs), (
        "篡改首元素未被检出 —— 压平函数可能又退化成 [*] 折叠"
    )
