"""2026-12-29 落地改动回归：离线模式 + 手动入口特征契约。

覆盖：
1. ``_offline_mode()`` 环境变量解析；
2. ``PL5_OFFLINE=1`` 时 ``update_data`` 绝不触网，来源标注 ``local_offline``；
3. 无契约快照时 ``main._resolve_contract_feature_cols`` 必须剔除 ``date`` 等非数值列
   （修复前会把 'date' 当特征 → sklearn 报 "could not convert string to float"）。
"""

from __future__ import annotations

import pandas as pd
import pytest

from src.core.data.collector import PL5DataCollectorV8, _offline_mode


@pytest.mark.unit
@pytest.mark.parametrize(
    ("value", "expected"),
    [("1", True), ("true", True), ("YES", True), ("on", True), ("0", False), ("", False)],
)
def test_offline_mode_env_parsing(monkeypatch, value, expected):
    monkeypatch.setenv("PL5_OFFLINE", value)
    assert _offline_mode() is expected


@pytest.mark.unit
def test_update_data_offline_skips_network(monkeypatch, tmp_path):
    """离线模式：不调用 fetch_from_network，来源标注 local_offline。"""
    monkeypatch.setenv("PL5_OFFLINE", "1")

    frame = pd.DataFrame(
        {
            "period": [2026346, 2026347],
            "date": ["2026-12-26", "2026-12-27"],
            "wan": [2, 7],
            "qian": [5, 5],
            "bai": [8, 5],
            "shi": [5, 1],
            "ge": [7, 5],
        }
    )

    collector = PL5DataCollectorV8()

    def _boom(*_a, **_k):
        raise AssertionError("离线模式不得调用网络数据源")

    monkeypatch.setattr(collector, "fetch_from_network", _boom)
    monkeypatch.setattr(collector, "load_local_data", lambda *a, **k: frame.copy())
    monkeypatch.setattr(collector, "processed_data_path", tmp_path / "pl5_processed.csv")
    monkeypatch.setattr(collector.version_manager, "create_backup", lambda *a, **k: None)
    monkeypatch.setattr(collector.version_manager, "save_version", lambda *a, **k: None)
    monkeypatch.setattr(
        "src.core.data.cross_validator.cross_validate_update", lambda _self, df: df
    )

    out = collector.update_data()
    assert out is not None and len(out) == 2
    assert (tmp_path / "pl5_processed.csv").exists()


@pytest.mark.unit
def test_resolve_contract_feature_cols_excludes_date(monkeypatch):
    """无契约快照时，特征列必须排除 date（旧实现把字符串列喂给 sklearn）。"""
    import src.core.config_effective as ce

    # 导入 main 会触发启动快照写 logs/effective_config.json；测试内先置空，避免 O-8 生产写入。
    monkeypatch.setattr(ce, "snapshot_effective_config", lambda *a, **k: None)
    import main as pl5_main

    class _StubVM:
        def load_feature_version(self):
            return {}

    monkeypatch.setattr(
        "src.core.features.feature_version_manager.get_feature_version_manager",
        lambda: _StubVM(),
    )

    df = pd.DataFrame(
        {
            "period": [2026347],
            "date": ["2026-12-27"],
            "full_number": ["75515"],
            "wan": [7],
            "qian": [5],
            "bai": [5],
            "shi": [1],
            "ge": [5],
            "feat_a": [0.1],
        }
    )
    cols = pl5_main._resolve_contract_feature_cols(df, ["wan", "qian", "bai", "shi", "ge"])
    assert "date" not in cols
    assert "feat_a" in cols
    for label in ("period", "full_number", "wan", "qian", "bai", "shi", "ge"):
        assert label not in cols
