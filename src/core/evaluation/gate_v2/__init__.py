"""门控 v2：按主张类型分级验收 + 三值判定 + 证据累积（默认影子双写，不接管决策）。

## 一句话

旧门控只有一把尺子（「样本外 ΔNLL 显著为负」）和一个二元结论（ACCEPT / HOLD）。
本包把它拆成 **5 类主张 × 2 条轨道 × 3 种判定**，并让"证据不足"成为可以跨轮累积的
一等状态，而不是变相的否决。

## 入口

```python
from src.core.evaluation.gate_v2 import ClaimSpec, ClaimType, Track, evaluate, merge_decision

claim = ClaimSpec(claim_id="c1", claim_type=ClaimType.PREDICTION, track=Track.LAND,
                  mme=0.005, reproducible=True, rollback_ready=True)
decision = evaluate(claim, {"n": 2400, "delta_sum": -14.0})
merge = merge_decision(claim, decision, {"regression_passed": True})
```

## 兼容与回滚

* 生产链路只允许经 ``gate_v2.shadow`` 这一座**只记录不决策**的桥接（默认 ``shadow`` 模式），
  裁决权仍在旧门控；``PL5_GATE_V2`` 默认未设置 ⇒ ``legacy.enabled()`` 为 False。
* ``legacy.adapt_proper_scoring`` 只做只读翻译，供看板/审计对照使用。
* 完全回滚：删除 ``src/core/evaluation/gate_v2/`` 目录、``config/gate_v2_shadow.json``
  与对应测试，并把 ``auto_scheduler_v8`` 的两处 ``_emit_gate_v2_shadow`` 调用去掉即可。

## 子模块

| 模块 | 作用 |
|---|---|
| ``taxonomy`` | 主张类型、轨道、三态、阈值表、``Decision`` |
| ``evalue`` | e 过程（模型 e 值 / betting 混合 / RME）、e-BH、流级 α 分配 |
| ``power`` | MDE、功效、所需样本量、可解释效应换算 |
| ``evidence`` | 证据累加器与 append-only 台账 |
| ``claims/*`` | 五类主张各自的判据 |
| ``router`` | 分派与轨道合并规则 |
| ``legacy`` | 旧判定 → 新三态的只读适配 |
| ``shadow`` | 影子双写：同一输入同时记录旧裁决与新裁决（不改变任何输出） |
"""

from __future__ import annotations

from .claims import decision as decision_claims
from .claims import engineering as engineering_claims
from .claims import prediction as prediction_claims
from .claims import structural as structural_claims
from .claims import theory as theory_claims
from .evidence import EvidenceAccumulator, Ledger
from .legacy import adapt_proper_scoring, adapt_regime, enabled
from .router import evaluate, merge_decision
from .taxonomy import (
    ClaimSpec,
    ClaimType,
    Decision,
    ReasonCode,
    Thresholds,
    Track,
    Verdict,
)

__version__ = "2.0.0-proto"

__all__ = [
    "ClaimSpec",
    "ClaimType",
    "Decision",
    "EvidenceAccumulator",
    "Ledger",
    "ReasonCode",
    "Thresholds",
    "Track",
    "Verdict",
    "adapt_proper_scoring",
    "adapt_regime",
    "decision_claims",
    "enabled",
    "engineering_claims",
    "evaluate",
    "merge_decision",
    "prediction_claims",
    "structural_claims",
    "theory_claims",
]
