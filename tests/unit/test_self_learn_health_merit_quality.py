"""T02 · R3 断污染验收（merit 判别力标志 + 消费端 fail-closed 守卫）。

验收判据（DESIGN §5 T02）：
  ① 25 个 fg 组 ``discriminative`` 全部 ``false`` → 断言 ``dim=feature_group``
     生成的调权建议条数 **= 0**；
  ② ``credible`` / ``proxy`` / ``oos_hit_rate`` 原字段值**逐位不变**；
  ③ 体检脚本对 m′=104 / n_perm=2000 判定 ``reachable=false``（0.0520 ≥ 0.05）
     —— 见 test_self_learn_gate_reachability_audit.py；
  ④ ``block_reasons[]`` 覆盖 ≥3 类 —— 同上。
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.core.learning import experience_replay as er  # noqa: E402
from src.core.self_learn_health import merit_quality as mq  # noqa: E402

_REAL_MERIT = Path(__file__).resolve().parents[2] / "logs" / "experience_replay" / "merit_ledger.json"

# 复刻生产实测形态：25 组、25/25 proxy=true、24/25 credible=true、
# oos_hit_rate 仅 5 个不同取值（20 组并列 0.9356）
_RATES = [0.9356] * 20 + [0.8787, 0.8787, 0.6033, 0.8048, 0.8923]


def _build_ledger(n_groups: int = 25, credible_from: int = 1) -> dict:
    by_fg = {}
    for i in range(n_groups):
        by_fg[f"fg:grp{i:02d}"] = {
            "deployments": 12 if i >= credible_from else 1,
            "hits": 12 if i >= credible_from else 1,
            "oos_hit_rate": _RATES[i % len(_RATES)],
            "wilson_lower": 0.7575,
            "wilson_upper": 1.0,
            "credible": bool(i >= credible_from),
            "proxy": True,
        }
    return {"schema_version": "1.0", "by_feature_group": by_fg, "by_strategy": {}, "by_model": {}}


# ---------------------------------------------------------------------------
# ① 判别力判定
# ---------------------------------------------------------------------------


def test_assess_marks_production_like_ledger_as_non_discriminative() -> None:
    """实测形态：distinct=5 但 proxy_ratio=1.0 → discriminative=False。"""
    ledger = _build_ledger()
    report = mq.assess(ledger, dim="feature_group")
    assert report.n_groups == 25
    assert report.distinct_rate_values == 5
    assert report.proxy_ratio == 1.0
    assert report.credible_count == 24
    assert report.discriminative is False, "零判别力账本不得判为有判别力"
    assert report.consumable is False
    assert report.status == "INFO_INSUFFICIENT"


def test_all_groups_discriminative_false() -> None:
    """① 25 个 fg 组 discriminative 全部 false（逐组：proxy=True）。"""
    ledger = _build_ledger()
    report = mq.assess(ledger, dim="feature_group")
    assert len(report.by_group) == 25
    for name, verdict in report.by_group.items():
        assert verdict["discriminative"] is False, f"{name} 不应判为有判别力"
        assert verdict["consumable"] is False
        assert verdict["reason"] == "proxy_evidence_only"


def test_annotate_only_adds_field_never_mutates_existing_values() -> None:
    """② 只加不改：credible / proxy / oos_hit_rate 原值**逐位不变**。"""
    ledger = _build_ledger()
    before = copy.deepcopy(ledger["by_feature_group"])
    report = mq.assess(ledger, dim="feature_group")
    mq.annotate_table(ledger["by_feature_group"], report)
    after = ledger["by_feature_group"]
    assert set(after.keys()) == set(before.keys())
    for name, entry in after.items():
        for field in ("deployments", "hits", "oos_hit_rate", "wilson_lower", "wilson_upper", "credible", "proxy"):
            assert entry[field] == before[name][field], f"{name}.{field} 被改写"
            assert type(entry[field]) is type(before[name][field]), f"{name}.{field} 类型被改写"
        # 新增字段且仅为 bool
        assert "discriminative" in entry
        assert entry["discriminative"] is False
    # 逐位级：JSON 序列化后除新增键外完全一致
    stripped_after = {k: {kk: vv for kk, vv in v.items() if kk != "discriminative"} for k, v in after.items()}
    assert json.dumps(stripped_after, sort_keys=True) == json.dumps(before, sort_keys=True)


def test_discriminative_true_only_when_non_proxy_and_distinct_enough() -> None:
    """正例：非代理组 + distinct>=3 → discriminative=True（守卫不会误杀）。"""
    table = {
        f"fg:g{i}": {
            "deployments": 12,
            "hits": 11,
            "oos_hit_rate": 0.80 + 0.01 * i,
            "wilson_lower": 0.70,
            "wilson_upper": 0.95,
            "credible": True,
            "proxy": False,
        }
        for i in range(5)
    }
    report = mq.assess({"by_feature_group": table}, dim="feature_group")
    assert report.distinct_rate_values == 5
    assert report.proxy_ratio == 0.0
    assert report.discriminative is True
    assert report.status == "OK"
    for verdict in report.by_group.values():
        assert verdict["discriminative"] is True
        assert verdict["consumable"] is True


def test_fail_closed_on_missing_or_bad_input() -> None:
    """fail-closed：任何异常/缺数 → discriminative=False、值字段 None（不补零）。"""
    for bad in (None, 0, "x", [], {}, {"by_feature_group": None}, {"by_feature_group": {}}):
        report = mq.assess(bad, dim="feature_group")
        assert report.discriminative is False
        assert report.consumable is False
        assert report.missing_reasons
    empty = mq.assess({"by_feature_group": {}}, dim="feature_group")
    assert empty.status == "INFO_INSUFFICIENT"
    assert empty.distinct_rate_values == 0


def test_real_production_merit_ledger_is_non_discriminative() -> None:
    """①（真数据）生产 merit_ledger 25 组全部 discriminative=False 且原值不变。"""
    if not _REAL_MERIT.exists():
        pytest.skip("生产 merit 账本缺失")
    ledger = json.loads(_REAL_MERIT.read_text(encoding="utf-8"))
    by_fg = ledger.get("by_feature_group") or {}
    if not by_fg:
        pytest.skip("生产 merit 账本 by_feature_group 为空")
    before = copy.deepcopy(by_fg)
    report = mq.assess(ledger, dim="feature_group")
    mq.annotate_table(by_fg, report)
    assert all(v.get("discriminative") is False for v in by_fg.values())
    for name, entry in by_fg.items():
        for field in ("credible", "proxy", "oos_hit_rate"):
            assert entry[field] == before[name][field], f"{name}.{field} 被改写"


# ---------------------------------------------------------------------------
# ② experience_replay 侧标注
# ---------------------------------------------------------------------------


def test_replay_summarize_annotates_discriminative(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """experience_replay.merit_ledger() 为 by_feature_group 逐条追加 discriminative。

    合成 12 期预测 + 对账（位置键型命中 → 无同名策略 → 全部走 proxy 代理），
    复刻生产 25/25 proxy=true 形态。只读，不写生产台账（_read_jsonl 已被替换）。
    """
    n_periods = 12
    groups = [f"fg:grp{i:02d}" for i in range(25)]
    records: list[dict] = []
    for i in range(n_periods):
        records.append({"kind": "prediction", "target_period": 2026000 + i, "feature_groups": groups})
        records.append(
            {
                "kind": "prediction_outcome",
                "target_period": 2026000 + i,
                # 位置键型：组内策略名不匹配 → by_feature_group 走 proxy 代理
                "hit_results": {pos: {"top8": [0, 1, 2, 3, 4, 5, 6, 7]} for pos in ("wan", "qian", "bai", "shi", "ge")},
                "actual_outcome": [0, 1, 2, 3, 4],
            }
        )
    monkeypatch.setattr(er, "_read_jsonl", lambda _path: iter(records))
    # 双重保险：_MERIT_FILE 以 _FILE 结尾，不在 conftest 的 _PATH/_DIR 反射规则内，
    # 必须显式把写路径指向 tmp，否则会覆写生产 logs/experience_replay/merit_ledger.json。
    monkeypatch.setattr(er, "_MERIT_FILE", tmp_path / "merit_ledger.json")
    ledger = er.merit_ledger(min_deployments=3)
    by_fg = ledger.get("by_feature_group") or {}
    if not by_fg:
        pytest.skip("合成记录未产出 by_feature_group（回放口径差异）")
    assert len(by_fg) == 25
    for name, entry in by_fg.items():
        assert "discriminative" in entry, f"{name} 缺少 discriminative 标注"
        assert entry["discriminative"] is False, f"{name} 代理证据不得判为有判别力"
        # 既有字段原语义仍在（只加不改）
        assert "credible" in entry and "proxy" in entry and "oos_hit_rate" in entry


def test_merit_ledger_has_reader_attribute() -> None:
    """守卫前提：experience_replay 暴露 _read_jsonl（供上面用例 monkeypatch）。"""
    assert hasattr(er, "_read_jsonl"), "回放读取入口名变更，需同步测试"


# ---------------------------------------------------------------------------
# ③ 消费端守卫：dim=feature_group 调权建议条数 = 0
# ---------------------------------------------------------------------------


class _StubEngine:
    """最小 SelfLearningSystem 替身（本方法只用到这两个属性方法）。"""

    def _load_group_ablation(self) -> dict:
        return {}

    def _ablation_conflict(self, *_args, **_kwargs) -> bool:
        return False


def test_feature_group_suggestions_suppressed(monkeypatch: pytest.MonkeyPatch) -> None:
    """①（核心）25 组全部零判别力 → dim=feature_group 调权建议条数 = 0。"""
    from src.core.self_learning import SelfLearningSystem

    ledger = _build_ledger()
    # 标注 discriminative（生产路径由 experience_replay 完成）
    report = mq.assess(ledger, dim="feature_group")
    mq.annotate_table(ledger["by_feature_group"], report)

    monkeypatch.setattr(er, "merit_ledger", lambda **_kw: ledger)
    monkeypatch.setattr(er, "sync_experience_replay_policy", lambda *a, **k: {})
    out = SelfLearningSystem._generate_experience_replay_suggestions(_StubEngine())
    fg_sugs = [
        s for s in out if (getattr(s, "source_metrics", {}) or {}).get("dim") == "feature_group"
    ]
    assert len(fg_sugs) == 0, f"feature_group 维度仍产出 {len(fg_sugs)} 条调权建议（守卫失效）"


def test_missing_discriminative_field_is_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """缺 discriminative 字段（旧账本）→ fail-closed 跳过，绝不按"可信"放行。"""
    from src.core.self_learning import SelfLearningSystem

    ledger = _build_ledger()  # 不标注 → 字段缺失
    monkeypatch.setattr(er, "merit_ledger", lambda **_kw: ledger)
    monkeypatch.setattr(er, "sync_experience_replay_policy", lambda *a, **k: {})
    out = SelfLearningSystem._generate_experience_replay_suggestions(_StubEngine())
    fg_sugs = [
        s for s in out if (getattr(s, "source_metrics", {}) or {}).get("dim") == "feature_group"
    ]
    assert len(fg_sugs) == 0


def test_other_dims_not_affected_by_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """守卫只作用于 feature_group：by_model 维度行为不变（不误杀）。"""
    from src.core.self_learning import SelfLearningSystem

    center, lo, hi = er._wilson(200, 200)  # n=200 全命中 → lo 高
    ledger = _build_ledger()
    ledger["by_model"] = {
        "stacking": {
            "deployments": 200,
            "hits": 200,
            "oos_hit_rate": round(center, 4),
            "wilson_lower": round(lo, 4),
            "wilson_upper": round(hi, 4),
            "credible": True,
            "proxy": False,
        }
    }
    report = mq.assess(ledger, dim="feature_group")
    mq.annotate_table(ledger["by_feature_group"], report)
    monkeypatch.setattr(er, "merit_ledger", lambda **_kw: ledger)
    monkeypatch.setattr(er, "sync_experience_replay_policy", lambda *a, **k: {})
    out = SelfLearningSystem._generate_experience_replay_suggestions(_StubEngine())
    dims = {(getattr(s, "source_metrics", {}) or {}).get("dim") for s in out}
    assert "feature_group" not in dims
    assert "model" in dims, "by_model 维度被误杀（守卫作用域越界）"
