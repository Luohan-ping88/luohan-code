"""逐模型概率台账单测。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from src.core.models.enhanced_predictor import EnhancedPL5Predictor
from src.core.models.model_probs_ledger import is_enabled, record_model_probs


def _payload() -> dict:
    p = [0.1] * 10
    return {
        "period": 2026303,
        "position": "wan",
        "model_probs": {
            "stacking": p,
            "hmm": p,
            "copula": p,
            "bsts": p,
            "mamba": p,
            "itransformer": p,
        },
        "weights": np.array([0.2, 0.1, 0.1, 0.1, 0.25, 0.25]),
        "weights_effective": np.array([0.2, 0.1, 0.0, 0.1, 0.3, 0.3]),
        "abstained": ["copula"],
        "fused_probs": p,
        "final_probs": p,
        "top_k": list(range(8)),
        "temperature": 1.0,
        "fusion_mode": "consensus",
    }


def test_disabled_by_default(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("PL5_MODEL_PROBS_LEDGER", raising=False)
    monkeypatch.setenv("PL5_MODEL_PROBS_LEDGER_DIR", str(tmp_path))
    assert is_enabled(False) is False
    assert record_model_probs(**_payload(), config_enabled=False) is False
    assert not list(tmp_path.glob("*.jsonl"))


def test_writes_when_enabled(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PL5_MODEL_PROBS_LEDGER", "1")
    monkeypatch.setenv("PL5_MODEL_PROBS_LEDGER_DIR", str(tmp_path))
    assert is_enabled(False) is True
    assert record_model_probs(**_payload(), config_enabled=True) is True
    files = list(tmp_path.glob("*.jsonl"))
    assert len(files) == 1
    lines = files[0].read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["schema"] == "pl5.model_probs/1.0"
    assert rec["period"] == 2026303
    assert rec["position"] == "wan"
    assert set(rec["model_probs"]) == {
        "stacking",
        "hmm",
        "copula",
        "bsts",
        "mamba",
        "itransformer",
    }
    assert rec["abstained_models"] == ["copula"]
    assert rec["top_k"] == list(range(8))


def test_skips_none_period_without_all_flag(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PL5_MODEL_PROBS_LEDGER", "1")
    monkeypatch.delenv("PL5_MODEL_PROBS_LEDGER_ALL", raising=False)
    monkeypatch.setenv("PL5_MODEL_PROBS_LEDGER_DIR", str(tmp_path))
    payload = _payload()
    payload["period"] = None
    assert record_model_probs(**payload, config_enabled=True) is False
    assert not list(tmp_path.glob("*.jsonl"))


def test_all_flag_allows_none_period(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PL5_MODEL_PROBS_LEDGER", "1")
    monkeypatch.setenv("PL5_MODEL_PROBS_LEDGER_ALL", "1")
    monkeypatch.setenv("PL5_MODEL_PROBS_LEDGER_DIR", str(tmp_path))
    payload = _payload()
    payload["period"] = None
    assert record_model_probs(**payload, config_enabled=True) is True
    assert len(list(tmp_path.glob("*.jsonl"))) == 1


def test_predict_writes_ledger_when_enabled(monkeypatch, tmp_path: Path) -> None:
    """预测路径集成：default-off 之外，开启后应为 5 个位置各写一条。"""
    monkeypatch.setenv("PL5_MODEL_PROBS_LEDGER", "1")
    monkeypatch.setenv("PL5_MODEL_PROBS_LEDGER_DIR", str(tmp_path))
    # 预测路径会写 fusion_trace/raw_model_scores（生产归档）；测试必须隔离。
    monkeypatch.setattr(
        "src.core.models.enhanced_predictor._persist_fusion_trace",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        "src.core.models.enhanced_predictor._persist_raw_model_scores",
        lambda *args, **kwargs: None,
    )
    predictor = EnhancedPL5Predictor()
    predictor.is_trained = True
    predictor.trained_feature_dim = 0
    predictor.stacking = {}
    predictor.hmm_models = {}
    predictor.copula_model = None
    predictor.bsts_models = {}
    predictor.mamba_predictor = None
    predictor.itransformer_predictor = None
    predictor.bayesian_quantifier = None
    predictor._enhancement_cfg = {"model_probs_ledger_enabled": True}
    recent = {pos: np.array([1, 2, 3, 4]) for pos in ["wan", "qian", "bai", "shi", "ge"]}
    result = predictor.predict(
        np.zeros(10),
        recent_original_data=recent,
        top_k=8,
        period=2026303,
    )
    assert set(result) == {"wan", "qian", "bai", "shi", "ge"}
    files = list(tmp_path.glob("*.jsonl"))
    assert len(files) == 1
    records = [json.loads(x) for x in files[0].read_text(encoding="utf-8").splitlines()]
    assert len(records) == 5
    assert {r["position"] for r in records} == {"wan", "qian", "bai", "shi", "ge"}
    assert all(r["period"] == 2026303 for r in records)
    assert all(len(r["final_probs"]) == 10 for r in records)
