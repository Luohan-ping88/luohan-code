"""【2026-10-06 事故回归锁】R8 遗漏池 ride-along 列不得污染特征契约。

事故链（v20261006_002113 实证）：
  R8 上线 → 深度训练保存版本时把 15 个契约外遗漏池列登记进 feature_cols(171→186)
  → 增量训练契约锁在锁定期内找不到这些列(R8 追加点位于锁之后)
  → 永远判定"契约列缺失" → fallback RFE → 列名大换血
  → _ensure_feature_consistency 缺失 89 列(48%) → 增量训练/预测链全灭。

锁点（单一真源 engineer.purge_ridealong_from_contract）：
  A. 版本登记（auto_scheduler_v8 保存版本前净化）
  B. 契约锁判定（engineer 契约锁分支防御净化）
本测试锁"识别与净化"本身；两处调用点的行为由调用方语义保证。
"""

import json
from pathlib import Path

import pytest

from src.core.features.engineer import (
    OMISSION_POOL_SUFFIXES,
    POSITIONS,
    is_omission_ridealong_col,
    purge_ridealong_from_contract,
)

# 事故现场版本文件（固定证据，不依赖运行时状态；若被清理则跳过）
_INCIDENT_VERSION = (
    Path("models/feature_versions/v20261006_002113_f671e9b0.json")
)
# 【2026-10-06 数据层根除后】生产版本文件已净化回 171（latest.json 指向它，
# 不得恢复 186）。原始 186 证据保留在 .bak_186_* 备份中，锁牙齿继续用它。
_INCIDENT_BACKUP_GLOB = "models/feature_versions/v20261006_002113_f671e9b0.json.bak_186_*"


def test_ridealong_recognition_is_complete():
    """5 位置 × 3 口径 = 15 列必须全部被识别（结构性推导，禁硬编码清单）。"""
    expected = [
        f"{pos}_omission_{suffix}" for pos in POSITIONS for suffix in OMISSION_POOL_SUFFIXES
    ]
    assert len(expected) == 15
    for col in expected:
        assert is_omission_ridealong_col(col), f"{col} 应被识别为 ride-along 列"


def test_ridealong_no_false_positives():
    """契约列(swb_/gv_/cyc_ 等)与近形名(omission_foo/mean200)不得误判。"""
    not_ridealong = [
        "wan_swb_break_10",
        "wan_gv_swing_high_5",
        "cyc_phase_wan",
        "wan_entropy_20",
        # 口径不符：遗漏池只有 cur/mean100/max100 三口径
        "wan_omission_foo",
        "wan_omission_mean200",
        "wan_omission_cur_extra",
        # 无位置前缀
        "omission_cur",
    ]
    for col in not_ridealong:
        assert not is_omission_ridealong_col(col), f"{col} 不应被误判为 ride-along 列"


def test_purge_makes_a_difference_and_is_idempotent():
    """teeth：含 ride-along 的清单净化必有变化；纯净清单净化必须无变化（防空转）。"""
    dirty = [
        "wan_swb_break_10",
        "wan_omission_cur",
        "qian_omission_mean100",
        "wan_entropy_20",
    ]
    purged, removed = purge_ridealong_from_contract(dirty)
    assert purged == ["wan_swb_break_10", "wan_entropy_20"]
    assert removed == ["wan_omission_cur", "qian_omission_mean100"]

    clean = ["wan_swb_break_10", "wan_entropy_20"]
    purged2, removed2 = purge_ridealong_from_contract(clean)
    assert purged2 == clean and removed2 == []

    # 幂等：净化结果再净化不再变化
    purged3, removed3 = purge_ridealong_from_contract(purged)
    assert purged3 == purged and removed3 == []


def _incident_evidence_file() -> Path | None:
    """优先取原始 186 备份（牙齿不变）；无备份则退回生产文件；都无则 None。"""
    backups = sorted(Path.cwd().glob(_INCIDENT_BACKUP_GLOB))
    if backups:
        return backups[-1]
    if _INCIDENT_VERSION.exists() and len(
        json.loads(_INCIDENT_VERSION.read_text(encoding="utf-8"))["feature_cols"]
    ) == 186:
        return _INCIDENT_VERSION
    return None


@pytest.mark.parametrize(
    "version_file",
    [_incident_evidence_file()],
    ids=["v20261006_002113_incident"],
)
def test_incident_version_purges_to_contract_171(version_file):
    """事故版本净化后必须回到契约 171 列、剔除恰 15 列。

    若文件不存在(已被清理)则跳过——锁的是历史证据的净化口径，
    不是运行时状态；当前 latest 版本由修复后的登记路径保证纯净。
    数据层根除后(2026-10-06)：生产事故文件已净化为 171，断言前提改用
    .bak_186_* 原始备份；若连备份也被清理则跳过。
    """
    if version_file is None:
        pytest.skip("事故原始 186 备份文件已清理")
    if not version_file.exists():
        pytest.skip(f"事故现场文件已清理: {version_file}")
    data = json.loads(version_file.read_text(encoding="utf-8"))
    cols = data["feature_cols"]
    assert len(cols) == 186, "事故版本应为 186 列(171 契约 + 15 ride-along)"

    purged, removed = purge_ridealong_from_contract(cols)
    assert len(removed) == 15
    assert all(is_omission_ridealong_col(c) for c in removed)
    assert len(purged) == 171, "净化后应恰为契约 171 列"
    # 净化后清单中不得再含任何 ride-along 列（自洽）
    assert not any(is_omission_ridealong_col(c) for c in purged)
