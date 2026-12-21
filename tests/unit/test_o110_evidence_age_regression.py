"""O-110 回归锁（2026-10-27）：死区空操作不得饿死证据时效。

根因回顾（生产实证 2026-10-26 23:24:37，全轮 2317 次拒绝消费）：
  `update_from_archive` 在 O-35 决策死区（dw_linf < decision_floor）里**跳过写盘**，
  于是 `logs/regret_weights.json` 的 `updated_at` 永不刷新；EvidenceGuard 以
  `updated_at` 为首选时间戳（`evidence_guard._extract`），48h 后判 stale ⇒
  `enhanced_predictor._is_evidence_fresh("logs/regret_weights.json", 48)` 恒 False
  ⇒ regret 权重**整轮不应用**，静默回落 DEFAULT。
  一次「合法的空操作写」累积成「整条学习链静默退出」。

修复（A）：死区分支仍落盘 —— weights 保持 cur（逐位不变，决策层等价），
          `updated_at` 刷新为最近评估时间，meta/rates/n_records 照常更新。
修复（B）：`_apply_dynamic_weights_if_enabled` 第 3 段把 A/B 护栏前移到新鲜度之前，
          消除「本来就不会被应用」的 state 每轮 2317 条误导性 WARNING（零行为变化）。

隔离：STATE_PATH 全部指向 tmp，archive 只读，零生产写入。
"""
import json
import pathlib
import tempfile
from datetime import datetime, timedelta

import pytest

from src.core.evidence_guard import EvidenceGuard
from src.core.models import online_regret_weights as rw
from src.core.utils.time_utils import now_utc8

ROOT = pathlib.Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "data/archive/prediction_archive.json"
APPLIED_REL = "logs/applied_strategy_weights.json"


@pytest.fixture(autouse=True)
def _isolate_applied_strategy_weights(tmp_path, monkeypatch):
    """干净克隆没有生产 logs/；把 treatment 证据重定向到 tmp，保证裁决确定。"""
    from src.core.models.enhanced_predictor import EnhancedPL5Predictor

    p = tmp_path / "applied_strategy_weights.json"
    p.write_text(
        json.dumps(
            {
                "weights": {
                    "stacking": 0.28,
                    "hmm": 0.08,
                    "copula": 0.08,
                    "bsts": 0.14,
                    "mamba": 0.16,
                    "itransformer": 0.26,
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        EnhancedPL5Predictor, "_applied_strategy_weights_path", lambda self: p
    )


@pytest.fixture()
def tmp_state(monkeypatch):
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="pl5_o110_test_"))
    path = tmp / "regret_weights.json"
    monkeypatch.setattr(rw, "STATE_PATH", path)
    return path


def _converge_to_deadzone(budget: int = 80) -> dict:
    """反复对同一 archive 迭代直到乘性更新收敛进死区（与 O-35 既有测试同法）。"""
    for _ in range(budget):
        r = rw.update_from_archive(ARCHIVE)
        if r.get("skipped") is True:
            return r
    raise AssertionError(f"{budget} 次迭代内未进入死区")


def test_deadzone_refreshes_updated_at_and_keeps_weights(tmp_state):
    """死区轮：权重逐位不变，但 updated_at 必须刷新，证据必须恢复 fresh。"""
    _converge_to_deadzone()

    # 复刻生产条件：权重保持，但 updated_at 已陈旧 5 天
    st = json.loads(tmp_state.read_text(encoding="utf-8"))
    st["updated_at"] = (now_utc8() - timedelta(days=5)).isoformat(timespec="seconds")
    tmp_state.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    weights_before = dict(st["weights"])

    guard = EvidenceGuard(max_lag_hours=48)
    before = guard.check("regret", tmp_state, max_lag_hours=48)
    assert before.fresh is False and before.reason.startswith("stale:"), (
        f"前置条件不成立（应判陈旧）：{before.reason}"
    )

    r = rw.update_from_archive(ARCHIVE)
    assert r.get("skipped") is True, "cur≈固定点，本轮应落在死区"
    assert r["meta"]["decision_skipped"] is True
    assert r["meta"]["deadzone_touch"] is True, "死区轮须显式标记为「只刷时间戳」"

    after_payload = json.loads(tmp_state.read_text(encoding="utf-8"))
    assert after_payload["weights"] == weights_before, "死区不得改权重（保证决策层等价）"
    ts = datetime.fromisoformat(after_payload["updated_at"])
    assert (now_utc8() - ts).total_seconds() < 120, "死区必须刷新 updated_at"

    after = guard.check("regret", tmp_state, max_lag_hours=48)
    assert after.fresh is True, f"修复后证据必须恢复新鲜，实际 reason={after.reason}"


def test_deadzone_does_not_shrink_below_floor_semantics(tmp_state):
    """死区轮不得被误当成「正常更新」——skipped/reason 语义必须保持。"""
    _converge_to_deadzone()
    r = rw.update_from_archive(ARCHIVE)
    assert r["ok"] is True
    assert r["skipped"] is True
    assert r["reason"] == "decision_deadzone"
    assert r["meta"]["dw_linf"] < rw.DECISION_FLOOR_DEFAULT
    assert abs(sum(r["weights"].values()) - 1.0) < 1e-6


def _predictor_stub():
    """仅装配方法所需属性，绕开 __init__ 的模型加载（零 I/O）。"""
    from src.core.models.enhanced_predictor import EnhancedPL5Predictor

    p = EnhancedPL5Predictor.__new__(EnhancedPL5Predictor)
    p._enhancement_cfg = {"regret_apply": False, "regime_apply": False}
    p.weights = {
        "stacking": 0.28,
        "hmm": 0.08,
        "copula": 0.08,
        "bsts": 0.14,
        "mamba": 0.16,
        "itransformer": 0.26,
    }
    return p


def _patch_probe(monkeypatch, ab_active: bool, fresh: bool) -> list[str]:
    from src.core.models.enhanced_predictor import EnhancedPL5Predictor

    probed: list[str] = []

    def _fake_fresh(rel_path, max_age_hours=48.0):
        probed.append(rel_path)
        return fresh

    monkeypatch.setattr(EnhancedPL5Predictor, "_is_evidence_fresh", staticmethod(_fake_fresh))
    monkeypatch.setattr(EnhancedPL5Predictor, "_phase2_ab_active", lambda self: ab_active)
    return probed


def test_ab_inactive_does_not_probe_applied_strategy_freshness(monkeypatch):
    """A/B 未激活 ⇒ 无论新鲜与否都不会应用 ⇒ 不得再探测（否则每轮 2317 条误导 WARNING）。"""
    p = _predictor_stub()
    before = dict(p.weights)
    probed = _patch_probe(monkeypatch, ab_active=False, fresh=False)

    p._apply_dynamic_weights_if_enabled()

    assert APPLIED_REL not in probed, "O-110(B) 回归：A/B 未激活时仍在探测该证据新鲜度"
    assert p.weights == before, "A/B 未激活时不得改动权重"


def test_ab_active_still_probes_applied_strategy_freshness(monkeypatch):
    """反向护栏：A/B 激活时必须照旧探测新鲜度（防止「删掉检查」式过修）。"""
    p = _predictor_stub()
    probed = _patch_probe(monkeypatch, ab_active=True, fresh=False)

    p._apply_dynamic_weights_if_enabled()

    assert APPLIED_REL in probed, "A/B 激活时新鲜度检查不得被跳过"
