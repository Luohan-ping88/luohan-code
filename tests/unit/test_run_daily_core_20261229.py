# -*- coding: utf-8 -*-
"""核心六段执行器回归锁（2026-12-29，14f3bd2）。

``scripts/run_daily_core.py``（338 行）是云端/离线复现「采集→特征→训练→
样本外→预测→报告」的手动入口，此前无任何测试引用。它直接决定对外交付的
日循环产物：报告里怎么写、判定怎么给、失败怎么退出，运维只会看这些。

本文件只锁**纯逻辑与产物诚实性**，不训练真实模型（预测器/采集器全部替身）：
1. 样本外判定数学：覆盖率恰好等于均匀基线时必须 NO_EDGE（不得造出假 EDGE）；
2. 报告诚实性：跳过样本外、无凭据跳过邮件必须如实标注，不得伪装已发；
3. 采集失败必须 rc=1 且落盘 FAILED 清单，不得静默成功；
4. 特征构筑读取 best_feature_config：文件损坏回退 171/rfe，契约外列计入丢弃数。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

_REPO = Path(__file__).resolve().parents[2]
_SCRIPT = _REPO / "scripts" / "run_daily_core.py"
_POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def _load_script():
    spec = importlib.util.spec_from_file_location("_run_daily_core_probe", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_run_daily_core_probe"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def script():
    """加载脚本模块（不触碰生产结果/日志目录）。"""
    return _load_script()


class _FakePredictor:
    """按位置注入 top_k；记录 fit 调用。"""

    def __init__(self, top8_by_pos):
        self.top8_by_pos = top8_by_pos
        self.fitted = False

    def fit(self, *_a, **_k):
        self.fitted = True
        return self

    def predict(self, _row, _recent, top_k=10):
        return {
            p: {"top_k": list(self.top8_by_pos[p]), "probabilities": [0.1] * 10}
            for p in _POSITIONS
        }


def _feats(n: int, digit: int = 0) -> pd.DataFrame:
    data = {p: [digit] * n for p in _POSITIONS}
    return pd.DataFrame(data)


def _inject_predictor(monkeypatch, fake):
    monkeypatch.setitem(
        sys.modules,
        "src.core.models.enhanced_predictor",
        SimpleNamespace(EnhancedPL5Predictor=lambda *a, **k: fake),
    )


def test_oos_coverage_equal_to_uniform_is_no_edge(monkeypatch):
    """4/5 命中 = 0.8（恰为均匀基线）⇒ z=0 ⇒ NO_EDGE。

    若阈值写错（如把 <2 改成 <=2 以外的比较、或 z 用错标准误），
    会把「没有优势」误报成 EDGE_CANDIDATE，直接误导上线决策。
    """
    mod = _load_script()
    # 真值恒为 0；四个位置把 0 排第 1，ge 把 0 排第 10（miss）
    top8 = {p: [0, 1, 2, 3, 4, 5, 6, 7, 8, 9] for p in _POSITIONS}
    top8["ge"] = [1, 2, 3, 4, 5, 6, 7, 8, 9, 0]
    _inject_predictor(monkeypatch, _FakePredictor(top8))

    feats = _feats(4)
    out = mod.evaluate_oos(feats, feats, _POSITIONS, holdout=2)

    assert out["n_eval"] == 2 and out["train_rows"] == 2
    assert out["overall_top8_coverage"] == pytest.approx(0.8)
    assert out["z_vs_uniform"] == pytest.approx(0.0, abs=1e-12)
    assert out["verdict"] == "NO_EDGE"
    # ge 的均名次必须体现 miss（10），其余为 1
    assert out["positions"]["ge"]["mean_rank"] == pytest.approx(10.0)
    assert out["positions"]["wan"]["mean_rank"] == pytest.approx(1.0)


def test_oos_full_coverage_is_edge_candidate(monkeypatch):
    mod = _load_script()
    top8 = {p: [0, 1, 2, 3, 4, 5, 6, 7, 8, 9] for p in _POSITIONS}
    _inject_predictor(monkeypatch, _FakePredictor(top8))

    feats = _feats(6)
    out = mod.evaluate_oos(feats, feats, _POSITIONS, holdout=4)

    assert out["n_eval"] == 4
    assert out["overall_top8_coverage"] == pytest.approx(1.0)
    assert out["verdict"] == "EDGE_CANDIDATE_REQUIRES_GATE"


def _manifest() -> dict:
    return {
        "script": "scripts/run_daily_core.py",
        "started_at": "2026-12-29T08:00:00+08:00",
        "offline_mode": True,
        "stages": {"fetch": {"status": "SUCCESS", "rows": 10, "data_source": "offline"}},
    }


def test_report_is_honest_about_skipped_oos_and_email(monkeypatch, tmp_path):
    """跳过样本外 + 无凭据跳过邮件：报告必须明写，不得伪装已发/已验。"""
    mod = _load_script()
    import src.core.config as cfg

    monkeypatch.setattr(cfg, "RESULTS_DIR", tmp_path)
    df = _feats(3)

    path = mod._write_report(
        _manifest(), None, "2026350", 2026349, df, _POSITIONS,
        email_status="skipped:no_credentials_in_env",
    )

    text = path.read_text(encoding="utf-8")
    assert "跳过样本外验证" in text
    assert "skipped:no_credentials_in_env" in text
    assert "2026350" in text and "2026349" in text


def test_report_renders_prediction_table_when_present(monkeypatch, tmp_path):
    mod = _load_script()
    import src.core.config as cfg

    monkeypatch.setattr(cfg, "RESULTS_DIR", tmp_path)
    (tmp_path / "prediction_2026350.json").write_text(
        json.dumps(
            {
                "predictions": {
                    p: {"top_k": [1, 2, 3, 4, 5, 6, 7, 8], "probabilities": [0.12] * 8}
                    for p in _POSITIONS
                }
            }
        ),
        encoding="utf-8",
    )

    path = mod._write_report(_manifest(), None, "2026350", 2026349, _feats(3), _POSITIONS)
    text = path.read_text(encoding="utf-8")
    assert "[1, 2, 3, 4, 5, 6, 7, 8]" in text
    assert "0.120" in text


def test_main_fetch_failure_returns_rc1_and_writes_manifest(monkeypatch, tmp_path):
    """采集空数据：必须 rc=1 并落盘 FAILED，不得继续训练/预测。"""
    mod = _load_script()
    import src.core.config as cfg
    import src.core.data.collector as collector_mod

    monkeypatch.setattr(cfg, "LOGS_DIR", tmp_path / "logs")
    monkeypatch.setattr(cfg, "RESULTS_DIR", tmp_path / "results")
    monkeypatch.setitem(sys.modules, "src.core.config", cfg)

    class _EmptyCollector:
        def update_data(self):
            return None

    monkeypatch.setattr(collector_mod, "PL5DataCollector", _EmptyCollector)
    monkeypatch.setattr(sys, "argv", ["run_daily_core.py"])

    assert mod.main() == 1
    manifests = list((tmp_path / "results").glob("daily_run_*.json"))
    assert len(manifests) == 1
    data = json.loads(manifests[0].read_text(encoding="utf-8"))
    assert data["stages"]["fetch"] == {"status": "FAILED", "reason": "no data"}


def test_build_features_uses_config_and_counts_ridealong(monkeypatch, tmp_path):
    """best_feature_config 损坏时回退 171/rfe；契约外列必须计入 ridealong 并剔除。"""
    mod = _load_script()
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "best_feature_config.json").write_text("{bad", encoding="utf-8")

    seen = {}

    def fake_extract_all(df, **kwargs):
        seen.update(kwargs)
        return pd.DataFrame({c: [0.0] for c in (*_POSITIONS, "date", "f_ok", "f_ride")})

    def fake_purge(cols):
        kept = [c for c in cols if c != "f_ride"]
        dropped = [c for c in cols if c == "f_ride"]
        return kept, dropped

    monkeypatch.setitem(
        sys.modules,
        "src.core.features.engineer",
        SimpleNamespace(
            FeatureEngineer=lambda: SimpleNamespace(extract_all_features=fake_extract_all),
            purge_ridealong_from_contract=fake_purge,
        ),
    )

    feats, cols, meta = mod.build_features(_feats(2))

    assert seen["select_top"] == 171 and seen["feature_selection_method"] == "rfe"
    assert seen["honor_contract"] is True
    assert cols == ["f_ok"]
    assert meta["ridealong_dropped"] == 1


def test_report_renders_oos_table(monkeypatch, tmp_path):
    """样本外结果存在时报告必须给出逐位置表格（数值可被运维直接读）。"""
    mod = _load_script()
    import src.core.config as cfg

    monkeypatch.setattr(cfg, "RESULTS_DIR", tmp_path)
    oos = {
        "train_rows": 100,
        "n_eval": 20,
        "overall_top8_coverage": 0.81,
        "z_vs_uniform": 1.12,
        "verdict": "NO_EDGE",
        "positions": {
            p: {
                "top8_coverage": 0.8,
                "mean_rank": 4.2,
                "mean_log_score": -2.1,
                "delta_nll_vs_uniform": -0.2,
            }
            for p in _POSITIONS
        },
    }

    path = mod._write_report(_manifest(), oos, "2026351", 2026349, _feats(3), _POSITIONS)
    text = path.read_text(encoding="utf-8")
    assert "样本外 20 期" in text
    assert "0.8100" in text and "NO_EDGE" in text
    assert "| wan | 0.8000 |" in text


def test_main_happy_path_wires_all_stages(monkeypatch, tmp_path):
    """六段串联锁：采集→特征→训练→预测→报告全通时必须 rc=0，
    产物齐全、期号=最新期+1、清单每段 SUCCESS（跳过的段不伪造）。"""
    mod = _load_script()
    import src.core.config as cfg
    import src.core.data.collector as collector_mod

    results = tmp_path / "results"
    logs = tmp_path / "logs"
    monkeypatch.setattr(cfg, "LOGS_DIR", logs)
    monkeypatch.setattr(cfg, "RESULTS_DIR", results)
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    monkeypatch.setattr(mod, "build_features", lambda df: (df, list(_POSITIONS), {"ridealong_dropped": 0}))

    df = pd.DataFrame({"period": [2026348, 2026349], **{p: [1, 2] for p in _POSITIONS}})

    class _Collector:
        def update_data(self):
            return df

    monkeypatch.setattr(collector_mod, "PL5DataCollector", _Collector)

    saved = {}

    class _Predictor:
        def fit(self, *_a, **_k):
            return self

        def save_models(self, training_samples=0):
            saved["training_samples"] = training_samples

        def predict(self, _row, _recent, top_k=8, period=None):
            return {
                p: {"top_k": list(range(8)), "probabilities": [0.1] * 8}
                for p in _POSITIONS
            }

    monkeypatch.setitem(
        sys.modules,
        "src.core.models.enhanced_predictor",
        SimpleNamespace(EnhancedPL5Predictor=lambda *a, **k: _Predictor()),
    )
    monkeypatch.setattr(sys, "argv", ["run_daily_core.py", "--skip-oos", "--skip-email"])

    assert mod.main() == 0

    pred = json.loads((results / "prediction_2026350.json").read_text(encoding="utf-8"))
    assert pred["period"] == "2026350" and pred["based_on_period"] == "2026349"
    assert set(pred["predictions"]) == set(_POSITIONS)
    assert saved["training_samples"] == 2

    manifest = json.loads(next(results.glob("daily_run_*.json")).read_text(encoding="utf-8"))
    assert set(manifest["stages"]) == {"fetch", "features", "train", "predict", "report"}
    assert all(v["status"] == "SUCCESS" for v in manifest["stages"].values())
    assert manifest["stages"]["report"]["email_status"] == "skipped"
    assert "total_elapsed_sec" in manifest
    assert (results / "daily_report_2026350.md").exists()

    # 【2026-12-30 回归锁】报告「运行时间」右端不得为空：原实现先写报告后置
    # finished_at，交付报告里结束时间恒为空（2026-12-29 夜跑实测缺陷）。
    report_text = (results / "daily_report_2026350.md").read_text(encoding="utf-8")
    time_lines = [ln for ln in report_text.splitlines() if ln.startswith("- 运行时间：")]
    assert time_lines, "报告缺少运行时间行"
    right = time_lines[0].split("→", 1)[1].strip()
    assert right, "报告结束时间为空（finished_at 必须在写报告前定格）"
    assert right == manifest["finished_at"], "报告结束时间必须与清单 finished_at 一致"
