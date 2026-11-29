"""逐模型概率 shadow 评估单测。"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from scripts.experiments.run_model_probs_shadow import build_report, dedup_last


def _probs(peak: int) -> list[float]:
    p = [0.033] * 10
    p[peak] = 0.033 + 0.667
    s = sum(p)
    return [x / s for x in p]


def _record(period: int, pos: str, occasional: bool = False) -> dict:
    models = {
        "stacking": _probs(0),
        "hmm": [0.1] * 10,
        "copula": [0.1] * 10,
        "bsts": [0.1] * 10,
        "mamba": _probs(1 if not occasional else 2),
        "itransformer": [0.1] * 10,
    }
    weights = {
        "stacking": 0.2,
        "hmm": 0.1,
        "copula": 0.1,
        "bsts": 0.1,
        "mamba": 0.4,
        "itransformer": 0.1,
    }
    final = [sum(weights[m] * models[m][d] for m in models) for d in range(10)]
    s = sum(final)
    return {
        "schema": "pl5.model_probs/1.0",
        "timestamp": f"2026-11-13T09:{period % 60:02d}:00+08:00",
        "period": period,
        "position": pos,
        "model_probs": models,
        "weights_used": weights,
        "weights_effective": weights,
        "abstained_models": [],
        "fused_probs": [x / s for x in final],
        "final_probs": [x / s for x in final],
        "top_k": list(range(8)),
        "temperature": 1.0,
        "fusion_mode": "weighted",
    }


def _write_ledger(path: Path, periods: list[int], occasional: bool = False) -> None:
    path.mkdir(parents=True, exist_ok=True)
    lines = []
    for p in periods:
        for pos in ["wan", "qian", "bai", "shi", "ge"]:
            lines.append(json.dumps(_record(p, pos, occasional), ensure_ascii=False))
    (path / "model_probs_20261113.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_processed(path: Path, periods: list[int]) -> None:
    df = pd.DataFrame(
        {
            "period": periods,
            "wan": [0] * len(periods),
            "qian": [0] * len(periods),
            "bai": [0] * len(periods),
            "shi": [0] * len(periods),
            "ge": [0] * len(periods),
        }
    )
    df.to_csv(path, index=False)


def test_shadow_not_ready_when_empty(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger"
    ledger.mkdir()
    csv_path = tmp_path / "processed.csv"
    _write_processed(csv_path, [2026303])
    archive = tmp_path / "archive.json"
    archive.write_text("{}", encoding="utf-8")
    report = build_report(ledger, archive, csv_path, min_periods=1)
    assert report["status"] == "NOT_READY"


def test_dedup_last() -> None:
    first = _record(2026303, "wan")
    second = _record(2026303, "wan", occasional=True)
    out = dedup_last([first, second])
    assert len(out) == 1
    assert out[0]["model_probs"]["mamba"] == second["model_probs"]["mamba"]


def test_zero_mamba_improves_when_mamba_is_bad(tmp_path: Path) -> None:
    periods = [2026303, 2026304, 2026305, 2026306]
    ledger = tmp_path / "ledger"
    _write_ledger(ledger, periods)
    csv_path = tmp_path / "processed.csv"
    _write_processed(csv_path, periods)
    archive = tmp_path / "archive.json"
    archive.write_text("{}", encoding="utf-8")

    report = build_report(ledger, archive, csv_path, min_periods=4)
    assert report["status"] == "READY"
    base = report["baselines"]
    assert "zero_mamba" in base
    assert base["zero_mamba"]["log_loss"] < base["current_effective"]["log_loss"]
    assert "zero_itransformer" in base
    assert "zero_mamba" in report["decision"]["candidates"]
