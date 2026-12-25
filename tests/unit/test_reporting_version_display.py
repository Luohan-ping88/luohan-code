"""邮件版本展示口径：必须跟随当前代码，而不是 training_info.json 的历史值。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import SYSTEM_VERSION  # noqa: E402
from src.app.tasks.reporting import normalize_version_fields  # noqa: E402
from src.core.utils.version_display import normalize_version_fields as _norm_core  # noqa: E402


def test_system_version_derives_from_package_version():
    assert SYSTEM_VERSION == "V10.4"


def test_stale_training_info_is_upgraded_and_keeps_original():
    out = normalize_version_fields(
        {"model_version": "V10.3", "training_time": 12, "feature_count": 7}
    )
    assert out["model_version"] == SYSTEM_VERSION
    assert out["model_version_recorded"] == "V10.3"
    # 其余训练元数据不得被改写
    assert out["training_time"] == 12 and out["feature_count"] == 7


def test_missing_training_info_defaults_to_system_version():
    out = normalize_version_fields(None)
    assert out["model_version"] == SYSTEM_VERSION
    assert "model_version_recorded" not in out


def test_current_version_is_not_duplicated_as_recorded():
    out = normalize_version_fields({"model_version": SYSTEM_VERSION})
    assert out["model_version"] == SYSTEM_VERSION
    assert out["model_version_recorded"] == SYSTEM_VERSION


def test_core_and_reporting_share_one_implementation():
    # 邮件主链（analyze_and_send）与报告链必须同口径，避免两条路走出版本分歧
    payload = {"model_version": "V10.3"}
    assert _norm_core(payload) == normalize_version_fields(payload)
