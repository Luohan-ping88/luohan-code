"""src/core/self_learn_health/merit_quality.py

【R3·断污染】merit_ledger 判别力（discriminative）评估与消费端守卫。

病灶（PRD §0 / DESIGN §1.2 R3，实测）：
  ``logs/experience_replay/merit_ledger.json`` 的 ``by_feature_group``
  **25/25 组 ``proxy: true``**（命中来自"任意策略命中"的弱证据代理）、
  **24/25 组 ``credible: true``**，但 ``oos_hit_rate`` 只有 **5 个不同取值**
  （20 组并列 0.9356）→ **零判别力**却仍被判可信，污染经
  ``self_learning.py`` 经验回放建议通道直接生成调权建议，是"非模型维度不写
  融合权重"批量拒绝的上游噪音源。

判据（设计 §3.3，闭式、可证伪）：
  ``discriminative = (distinct(oos_hit_rate) >= 3) and (proxy_ratio < 0.5)``
  ``consumable    = credible and discriminative``（逐组；不满足 → 消费端跳过）

纪律：
  * **只加不改**：本模块只**新增** ``discriminative`` 字段，
    ``credible`` / ``proxy`` / ``oos_hit_rate`` 原值**逐位不变**（零变更铁律）。
  * **fail-closed**：任何异常/缺数 → ``status=INFO_INSUFFICIENT``、
    ``discriminative=False``、值字段 ``None``（缺数不补零）。
  * **纯函数优先**：:func:`assess` / :func:`assess_group` 不做任何 IO；
    落盘由 :func:`write_report` 显式触发（append-only）。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

_LOGGER = logging.getLogger("PL5.src.core.self_learn_health.merit_quality")

LOG_PREFIX = "[self-learn-health]"

# ---------------------------------------------------------------------------
# 判据常量（集中定义，禁止散点硬编码）
# ---------------------------------------------------------------------------
#: 组内 ``oos_hit_rate`` 不同取值数下限（<3 视为并列退化、无判别力）
MIN_DISTINCT_RATE_VALUES: int = 3
#: 代理组占比上限（>=0.5 视为以弱证据代理为主、不可消费）
MAX_PROXY_RATIO: float = 0.5
#: 参与判别的最小组数（组数不足时不可能满足 distinct>=3）
MIN_GROUPS: int = 3

#: 台账维度键
DIM_FEATURE_GROUP: str = "feature_group"
LEDGER_KEY_BY_DIM: dict[str, str] = {
    DIM_FEATURE_GROUP: "by_feature_group",
    "strategy": "by_strategy",
    "model": "by_model",
}


@dataclass
class MeritQualityReport:
    """账本级判别力评估报告（fail-closed；值字段缺数为 ``None``）。

    Attributes:
        dim: 维度名（``feature_group`` / ``strategy`` / ``model``）。
        n_groups: 参与评估的组数（组表缺失时为 ``None``）。
        distinct_rate_values: 组内 ``oos_hit_rate`` 的不同取值数。
        proxy_ratio: ``proxy=True`` 组占比。
        credible_count: ``credible=True`` 组数。
        discriminative: 账本级判别力（``distinct>=3 且 proxy_ratio<0.5``）。
        consumable: 账本级可否消费（账本级 credible 非单一布尔，
            故等价于 ``discriminative``；逐组判据见 :func:`assess_group`）。
        status: ``OK`` / ``INFO_INSUFFICIENT``。
        missing_reasons: 缺数/异常原因（非空即 fail-closed 生效）。
        by_group: 逐组 ``{name: {discriminative, consumable, ...}}``。
    """

    dim: str = DIM_FEATURE_GROUP
    n_groups: int | None = None
    distinct_rate_values: int | None = None
    proxy_ratio: float | None = None
    credible_count: int | None = None
    discriminative: bool = False
    consumable: bool = False
    status: str = "INFO_INSUFFICIENT"
    missing_reasons: dict[str, str] = field(default_factory=dict)
    by_group: dict[str, dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """序列化为可 JSON 落盘的字典。"""
        return {
            "dim": self.dim,
            "n_groups": self.n_groups,
            "distinct_rate_values": self.distinct_rate_values,
            "proxy_ratio": self.proxy_ratio,
            "credible_count": self.credible_count,
            "discriminative": self.discriminative,
            "consumable": self.consumable,
            "status": self.status,
            "missing_reasons": dict(self.missing_reasons),
            "by_group": {k: dict(v) for k, v in self.by_group.items()},
        }


def _table_of(merit_ledger: Any, dim: str) -> dict[str, Any] | None:
    """按维度取出组表（缺失/类型不符返回 ``None``，绝不抛异常）。"""
    if not isinstance(merit_ledger, dict):
        return None
    key = LEDGER_KEY_BY_DIM.get(dim, f"by_{dim}")
    table = merit_ledger.get(key)
    if not isinstance(table, dict):
        return None
    return table


def _rate_values(table: dict[str, Any]) -> list[float]:
    """提取组内全部合法 ``oos_hit_rate``（非数值一律跳过，不补零）。"""
    values: list[float] = []
    for entry in table.values():
        if not isinstance(entry, dict):
            continue
        raw = entry.get("oos_hit_rate")
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            continue
        val = float(raw)
        if val != val:  # NaN
            continue
        values.append(round(val, 10))
    return values


def assess(merit_ledger: Any, dim: str = DIM_FEATURE_GROUP) -> MeritQualityReport:
    """评估 merit 账本某维度的判别力（纯函数，无 IO，绝不抛异常）。

    Args:
        merit_ledger: ``merit_ledger()`` 返回的账本字典（允许 None / 非 dict）。
        dim: 维度名，缺省 ``feature_group``。

    Returns:
        MeritQualityReport：账本级 + 逐组判别力结论。
    """
    report = MeritQualityReport(dim=dim)
    table = _table_of(merit_ledger, dim)
    if table is None:
        report.missing_reasons["table"] = f"missing_or_not_dict:by_{dim}"
        _LOGGER.warning("%s merit 判别力评估跳过(组表缺失): dim=%s", LOG_PREFIX, dim)
        return report
    if not table:
        report.missing_reasons["table"] = "empty_table"
        report.n_groups = 0
        report.distinct_rate_values = 0
        report.proxy_ratio = 0.0
        report.credible_count = 0
        report.status = "INFO_INSUFFICIENT"
        return report

    rates = _rate_values(table)
    distinct = len(set(rates))
    n_groups = len(table)
    proxy_count = sum(
        1 for e in table.values() if isinstance(e, dict) and bool(e.get("proxy")) is True
    )
    credible_count = sum(
        1 for e in table.values() if isinstance(e, dict) and bool(e.get("credible")) is True
    )
    proxy_ratio = proxy_count / n_groups if n_groups else None

    report.n_groups = n_groups
    report.distinct_rate_values = distinct
    report.proxy_ratio = proxy_ratio
    report.credible_count = credible_count

    if distinct < MIN_DISTINCT_RATE_VALUES:
        report.missing_reasons["distinct_rate_values"] = (
            f"degenerate:{distinct}<{MIN_DISTINCT_RATE_VALUES}"
        )
    if proxy_ratio is not None and proxy_ratio >= MAX_PROXY_RATIO:
        report.missing_reasons["proxy_ratio"] = (
            f"proxy_dominated:{proxy_ratio:.4f}>={MAX_PROXY_RATIO}"
        )
    if n_groups < MIN_GROUPS:
        report.missing_reasons["n_groups"] = f"too_few:{n_groups}<{MIN_GROUPS}"

    report.discriminative = bool(
        distinct >= MIN_DISTINCT_RATE_VALUES
        and proxy_ratio is not None
        and proxy_ratio < MAX_PROXY_RATIO
        and n_groups >= MIN_GROUPS
    )
    # 账本级 credible 非单一布尔（各组独立判定），故账本级 consumable 等价 discriminative；
    # 逐组消费判据 consumable = credible and discriminative 见 assess_group()。
    report.consumable = bool(report.discriminative)
    report.status = "OK" if not report.missing_reasons else "INFO_INSUFFICIENT"

    for name, entry in table.items():
        report.by_group[str(name)] = assess_group(entry, report)
    return report


def assess_group(entry: Any, report: MeritQualityReport | None = None) -> dict[str, Any]:
    """逐组判别力判定（纯函数，绝不抛异常）。

    判据：
      ``discriminative = (proxy is False) and (账本 distinct_rate_values >= 3)``
      ``consumable = credible and discriminative``（fail-closed）

    Args:
        entry: 单条组统计（``deployments/hits/oos_hit_rate/credible/proxy``）。
        report: 可选账本级报告（提供 ``distinct_rate_values``）；缺省时按
            ``MIN_DISTINCT_RATE_VALUES`` 保守判定。

    Returns:
        dict：``{discriminative, consumable, reason}``（``reason`` 为 None 表示通过）。
    """
    reason: str | None = None
    if not isinstance(entry, dict):
        return {"discriminative": False, "consumable": False, "reason": "entry_not_a_dict"}

    distinct = report.distinct_rate_values if report is not None else None
    if distinct is None or distinct < MIN_DISTINCT_RATE_VALUES:
        reason = f"degenerate_rate_values:{distinct}"
    elif bool(entry.get("proxy")) is True:
        reason = "proxy_evidence_only"

    discriminative = reason is None
    credible = bool(entry.get("credible")) is True
    return {
        "discriminative": discriminative,
        "consumable": bool(credible and discriminative),
        "reason": reason,
    }


def annotate_table(table: dict[str, Any], report: MeritQualityReport) -> dict[str, Any]:
    """给组表**逐条追加** ``discriminative`` 字段（**只加不改**）。

    ``credible`` / ``proxy`` / ``oos_hit_rate`` 等既有字段**原值逐位不变**；
    仅新增 ``discriminative``（bool）。

    Args:
        table: 原组表（原地追加，非 dict 时原样返回）。
        report: 由 :func:`assess` 产出的账本级报告。

    Returns:
        dict：同一张表（已追加字段）。
    """
    if not isinstance(table, dict):
        return table
    for name, entry in table.items():
        if not isinstance(entry, dict):
            continue
        verdict = report.by_group.get(str(name)) or assess_group(entry, report)
        entry["discriminative"] = bool(verdict.get("discriminative"))
    return table


def annotate_ledger(merit_ledger: dict[str, Any], dim: str = DIM_FEATURE_GROUP) -> MeritQualityReport:
    """就地给账本指定维度的组表追加 ``discriminative`` 字段并返回报告。

    Args:
        merit_ledger: 完整账本字典（原地追加）。
        dim: 维度名，缺省 ``feature_group``。

    Returns:
        MeritQualityReport：本次评估报告。
    """
    report = assess(merit_ledger, dim=dim)
    table = _table_of(merit_ledger, dim)
    if table is not None:
        annotate_table(table, report)
    return report


def write_report(report: MeritQualityReport, period: str | int | None = None) -> bool:
    """把判别力评估结论 append 到 ``logs/self_learn_health/merit_quality.jsonl``。

    Args:
        report: 评估报告。
        period: 可选期号（缺省用 ``"-"``，表示与期号无关的即时体检）。

    Returns:
        bool：落盘是否成功（失败仅告警，绝不阻断主链）。
    """
    from src.core.self_learn_health import paths as _paths  # 局部导入：避免 import 期耦合

    record = report.to_dict()
    record["period"] = str(period) if period is not None else "-"
    return _paths.append_jsonl(_paths.merit_quality_path(), record)


__all__ = [
    "DIM_FEATURE_GROUP",
    "LEDGER_KEY_BY_DIM",
    "LOG_PREFIX",
    "MAX_PROXY_RATIO",
    "MIN_DISTINCT_RATE_VALUES",
    "MIN_GROUPS",
    "MeritQualityReport",
    "annotate_ledger",
    "annotate_table",
    "assess",
    "assess_group",
    "write_report",
]
