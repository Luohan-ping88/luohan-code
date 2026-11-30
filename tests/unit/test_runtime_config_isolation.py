"""配置/运行态分离回归（2026-11-30）。

断言：
1. 调度器运行态写入只落 ``data/runtime/``，Git 跟踪的 ``config/scheduler_config_v8.json`` 字节不变；
2. 启动读取看到「模板 + 运行态覆盖」合并后的有效值（last_completed_period 等）。
"""

from __future__ import annotations

from pathlib import Path

from src.core import runtime_config


def _tracked_scheduler_config() -> Path:
    return Path(__file__).resolve().parents[2] / "config" / "scheduler_config_v8.json"


def test_save_overrides_never_touches_tracked_config(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime_config, "DEFAULT_RUNTIME_DIR", tmp_path / "runtime")
    tracked = _tracked_scheduler_config()
    before = tracked.read_bytes()

    runtime_config.save_scheduler_overrides({"last_completed_period": "2026-11-29"})

    override_path = tmp_path / "runtime" / runtime_config.SCHEDULER_OVERRIDES_FILENAME
    assert override_path.exists()
    assert tracked.read_bytes() == before, "运行态写入回写了 Git 跟踪的 config/ 模板"


def test_load_merges_template_with_runtime_overrides(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime_config, "DEFAULT_RUNTIME_DIR", tmp_path / "runtime")
    runtime_config.save_scheduler_overrides(
        {"last_completed_period": "2026-11-29", "prediction_enhancements": {"regret_apply": False}}
    )

    merged = runtime_config.merge_scheduler_overrides(
        {
            "last_completed_period": None,
            "prediction_enhancements": {"regret_apply": True, "regime_apply": True},
            "enabled": True,
        }
    )

    assert merged["last_completed_period"] == "2026-11-29"
    assert merged["prediction_enhancements"] == {"regret_apply": False, "regime_apply": True}
    assert merged["enabled"] is True
