"""学习产物写回通道——客户 2026-10-20 Q2-C 要求；2026-11-07 客户令「打通剩余两条断链」正式启用；
2026-11-08 客户令「一切按照智能决策为主，无需经过客户拍板」晋升终局自动化。

背景
----
Q2 要求"驱动写回"：让自学习依据 OC 观测到的学习产物演变，决定是否调整权重/超参。
这是唯一会**改生产预测**的通道，门禁纪律：

- 写回点唯一：`oc_control._write_back_actuator`（全仓唯一，禁止另起通道）
- 双门：`signal_gate`(FDR + 置换) + `admission_gate.adjudicate`(配对置换)
- 预注册：执行器必须先在 `constants.SEA_REGISTRY` 注册，否则 `landable` 恒 False

**四重门（2026-11-07 全部开启，各留熔断开关）**：
1. 执行器白名单 `LEARNING_WRITEBACK_ACTUATORS` = 全部 4 个候选产物；
2. `SEA_REGISTRY` 已预注册 4 候选（SEA=0.02，与既有执行器同阈）；
3. 环境开关 `OC_LEARNING_WRITEBACK`：**默认开**，设 `0`/`false`/`no`/`off` 一键熔断（D5）；
4. `OC_APPLY_ENABLED`（oc_control，ADR-05）：默认开，`OC_APPLY_ENABLED=0` 熔断。

**晋升终局自动化（2026-11-08 客户令）**——决策链全程无人工环节：
  · `propose()` 把"想写回什么、依据是什么（含 proposed 建议值）"记录成台账（可审计、可回放）；
  · `evaluate_and_execute()`（每期 sweep 自动调用）对 4 候选产物跑**实时双门**
    （`apply_promotion`）；
  · 双门 EDGE ⇒ 自动生效：晋升台账 + **生产产物落盘**（证据 `proposed` 原子合并进
    models/*.json，.ocbak 备份可回退）。**生产落盘必须由实时门驱动，不接受转述的门
    结果**——`propose()` 的证据转述路径（`double_gate.passed=True`）只写晋升台账，
    不触发生产落盘；
  · 双门未过（i.i.d. 稳态 = BELOW_GATE/PENDING）⇒ 零生产变更，诚实留痕。

台账：`logs/oc_decisions/learning_writeback_ledger.jsonl`（只追加，存全量证据）
晋升台账：`logs/oc_promotion_ledger.jsonl`（只追加，含 payload/production_applied）

⛔ 本模块不得直接读写 `models/*.json`——生产落盘唯一经 oc_control._write_back_actuator。
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from src.core.observability import oc_control

# 与 learning_artifact_observatory.A_CLASS 对应（可写回的产物键）
CANDIDATE_ARTIFACTS = (
    "strategy_combo_weights",
    "best_hyperparams",
    "best_feature_config",
    "weight_set_recommendation",
)

# ── 第 1 道门：执行器白名单 ──
# 【2026-11-07 客户令「打通剩余两条断链」】白名单启用全部 4 个候选产物。
# 预注册（SEA_REGISTRY）已同步补齐；熔断开关见模块 docstring（D5 可回退）。
LEARNING_WRITEBACK_ACTUATORS: frozenset[str] = frozenset(CANDIDATE_ARTIFACTS)

LEDGER_REL = Path("logs") / "oc_decisions" / "learning_writeback_ledger.jsonl"
_ENV_SWITCH = "OC_LEARNING_WRITEBACK"


def _sea_registry() -> dict[str, float]:
    """读 SEA_REGISTRY；导入失败按空处理（fail-closed）。"""
    try:
        from src.core.self_learn_guidance.constants import SEA_REGISTRY

        return dict(SEA_REGISTRY or {})
    except Exception:  # 边界统一捕获：读不到就当作未注册
        return {}


def _apply_enabled() -> bool:
    try:
        from src.core.observability.oc_control import OC_APPLY_ENABLED  # type: ignore

        return bool(OC_APPLY_ENABLED)
    except Exception:
        return False


def landable(artifact: str) -> tuple[bool, str]:
    """能否真正写回。返回 (bool, 原因)。原因必须具体，不静默。

    四重门：白名单 → SEA 预注册 → 通道开关（默认开，=0 熔断）→ OC_APPLY_ENABLED。
    """
    if artifact not in CANDIDATE_ARTIFACTS:
        return False, f"UNKNOWN_ARTIFACT({artifact})"
    if artifact not in LEARNING_WRITEBACK_ACTUATORS:
        return False, f"BLOCKED_NOT_REGISTERED({artifact} 不在 LEARNING_WRITEBACK_ACTUATORS)"
    if artifact not in _sea_registry():
        return False, f"SEA_NOT_REGISTERED({artifact} 未在 constants.SEA_REGISTRY 预注册)"
    if str(os.environ.get(_ENV_SWITCH, "1")).strip().lower() in ("0", "false", "no", "off"):
        return False, f"ENV_KILLED({_ENV_SWITCH}=0)"
    if not _apply_enabled():
        return False, "OC_APPLY_DISABLED"
    return True, "LANDABLE"


def _dual_gate_verdict(evidence: dict) -> tuple[bool, str]:
    """证据包是否显式携带**已通过**的双门结果。

    纪律（模块 docstring「仍走双门」）：写回前必须有 signal_gate + admission_gate
    的 EDGE 结论。观测层 `convergence_verdict`（STABLE/DRIFTING/OBSERVING）只判
    过程稳定性，**不等于**双门 EDGE —— 缺双门证据 ⇒ 诚实返回 DUAL_GATE_PENDING。
    """
    dg = evidence.get("double_gate") if isinstance(evidence, dict) else None
    if not isinstance(dg, dict):
        return False, "DUAL_GATE_PENDING(证据未携带双门结果)"
    if dg.get("passed") is not True:
        return False, f"DUAL_GATE_NOT_PASSED({dg.get('verdict') or dg.get('blocked_by') or '未通过'})"
    return True, "DUAL_GATE_PASSED"


def propose(
    artifact: str,
    evidence: dict[str, Any],
    repo_root: Path | str | None = None,
) -> dict:
    """提议一次写回。**无论是否可落地都记台账**，并返回结构化结论。

    Args:
        artifact: 产物键（见 CANDIDATE_ARTIFACTS）
        evidence: 证据包，至少含 `current`、`proposed`、`quality_snapshot`、
                  `convergence_verdict`（由 learning_artifact_observatory 产出）；
                  如需真正写回，还须携带 `double_gate: {"passed": True, ...}`。
        repo_root: 仓库根（缺省按本文件位置推算）
    """
    root = Path(repo_root) if repo_root else Path(__file__).resolve().parents[3]
    ok, reason = landable(artifact)
    dg_ok, dg_reason = _dual_gate_verdict(evidence)
    do_write = ok and dg_ok

    rec: dict[str, Any] = {
        "schema": "oc.learning_writeback/1.0",
        "ts": datetime.now().isoformat(timespec="seconds"),
        "artifact": artifact,
        "landable": ok,
        "reason": reason,
        "dual_gate": dg_reason,
        "evidence_keys": sorted(evidence.keys()) if isinstance(evidence, dict) else [],
        # 全量证据入台账（2026-11-08）：实时双门评估时经 latest_proposal_evidence
        # 取回 proposed/effect_data，供「EDGE ⇒ 自动落盘」消费（可审计、可回放）。
        "evidence": evidence if isinstance(evidence, dict) else {},
        "applied": False,
        "production_applied": False,
        "writeback_at": None,
        "shadow_note": (
            "提案台账语义：证据转述路径只写晋升台账不落生产（生产落盘须实时双门）；"
            "实时门经 evaluate_and_execute 自动评估，EDGE 即自动生效（2026-11-08 客户令）"
        ),
    }

    if do_write:
        # 唯一写回点：oc_control._write_back_actuator（本模块不自行落盘）
        try:
            wb = oc_control._write_back_actuator(artifact, evidence, root)
            rec["applied"] = bool(wb.get("written")) if isinstance(wb, dict) else False
            rec["writeback_at"] = datetime.now().isoformat(timespec="seconds")
            rec["writeback_result"] = wb if isinstance(wb, dict) else str(wb)
        except Exception as exc:  # 写回失败必须可感知，不得静默
            rec["writeback_error"] = f"{type(exc).__name__}:{exc}"

    path = root / LEDGER_REL
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    except OSError as exc:
        rec["ledger_error"] = str(exc)

    return rec


def latest_proposal_evidence(repo_root: Path | str, artifact: str) -> dict | None:
    """读提案台账，返回该产物**最近一条**提案的完整证据包（无则 None）。

    台账只追加 ⇒ 最后一行即最新；损坏行跳过（fail-closed 不抛）。
    证据包含 `current`/`proposed`/`effect_data`/`convergence_verdict` 等全量字段
    （由 propose() 于 2026-11-08 起落全量），供实时双门评估后自动落盘消费。
    """
    path = Path(repo_root) / LEDGER_REL
    if not path.exists():
        return None
    best: dict | None = None
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue  # 损坏行跳过
                if not isinstance(row, dict):
                    continue
                if row.get("artifact") == artifact and isinstance(row.get("evidence"), dict):
                    best = row
    except OSError:
        return None
    return (best or {}).get("evidence") or None


def evaluate_and_execute(
    artifact: str,
    repo_root: Path | str,
    *,
    apply_enabled: bool,
    effect_data: dict | None = None,
    provider=None,
    anti_conservative: bool = False,
    gate_health=None,
    bus=None,
    builder=None,
) -> dict:
    """写回通道单产物「**实时双门评估 + EDGE 自动落盘**」一站式（2026-11-08 客户令）。

    决策链（全程无人工环节）：
      1. `landable()` 四重门（白名单/SEA/通道开关/OC_APPLY）；
      2. 取最新提案证据（`latest_proposal_evidence`，含 proposed/effect_data）；
      3. `apply_promotion` 跑**实时**双门（provider 提供效果数据时为真实效果对照）；
      4. EDGE ⇒ 自动生效：晋升台账 + 生产产物落盘（proposed 原子合并 + .ocbak 备份）。

    ``provider`` 为 OC effect provider（file=轻量/prod=重型）；为 None 时用
    ``effect_data`` 入参。返回结构化结论供 sweep 汇总打印，任何内部异常都不外抛。
    """
    root = Path(repo_root)
    try:
        ok, reason = landable(artifact)
        if not ok:
            return {"artifact": artifact, "evaluated": False, "reason": reason}
        evidence = latest_proposal_evidence(root, artifact) or {}
        eff = dict(effect_data or {})
        if provider is not None:
            try:
                pairs = provider.pairs(artifact)
                # 只取廉价档（paired_diffs）；重型 paired_diffs_full 留给显式 prod 巡检
                diffs = provider.paired_diffs(artifact)
                if pairs or diffs:
                    eff = {"pairs": pairs, "paired_diffs": diffs}
            except Exception as _pe:  # provider 异常 → 空效果数据，门诚实判 PENDING
                eff = eff or {}
        res = oc_control.apply_promotion(
            actuator=artifact,
            effect_data=eff,
            repo_root=root,
            apply_enabled=apply_enabled,
            anti_conservative=anti_conservative,
            gate_health=gate_health,
            bus=bus,
            builder=builder,
            promotion_payload=evidence or None,
        )
        wb = (res.get("detail") or {}).get("write_back") or {}
        return {
            "artifact": artifact,
            "evaluated": True,
            "had_proposal": bool(evidence),
            "double_gate_passed": bool(res.get("double_gate_passed")),
            "applied": bool(res.get("applied")),
            "production_applied": wb.get("production_applied"),
            "production_path": wb.get("production_path"),
            "blocked_by": res.get("blocked_by"),
            "result": res,
        }
    except Exception as exc:  # 通道评估异常不得影响 sweep 主流程
        return {"artifact": artifact, "evaluated": False, "error": f"{type(exc).__name__}:{exc}"}


def status() -> dict:
    """当前写回通道状态（供 OC 采集/复检展示）。"""
    reg = _sea_registry()
    return {
        "schema": "oc.learning_writeback_status/1.0",
        "enabled_actuators": sorted(LEARNING_WRITEBACK_ACTUATORS),
        "candidates": list(CANDIDATE_ARTIFACTS),
        "sea_registered_candidates": [a for a in CANDIDATE_ARTIFACTS if a in reg],
        "env_switch": str(os.environ.get(_ENV_SWITCH, "1")),
        "apply_enabled": _apply_enabled(),
        "landable_any": any(landable(a)[0] for a in CANDIDATE_ARTIFACTS),
        "note": (
            "2026-11-08 客户令「智能决策为主」：四重门(白名单/SEA/通道开关/OC_APPLY)全开；"
            "实时双门 EDGE 即自动生效（含生产产物落盘，proposed 驱动、.ocbak 可回退），"
            "无人工确认环节；证据转述路径(propose)仍只写台账。"
            "2026-12-28 起 best_feature_config 属契约类产物：双门通过只排队 "
            "models/pending_promotions/，需人工确认后走特征版本晋升"
        ),
    }
