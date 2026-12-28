"""OC Decision Core —— 可观测的决策 artifact 生产者（纯影子，L1/L2 层）。

定位（决策菜单 §4 方案 A+ / §3.6 越狱三层边界）
------------------------------------------------
本模块是「可观测中心」的可决策面，把 OC 已聚合的多源证据聚合成结构化
``OcDecision`` artifact，供人工巡检与下游候选池消费。

**硬边界（不论配置如何都成立，代码级保证）**：
  1. **绝不写** ``logs/direction_cards/`` 台账的 ``gate_verdict``
     （guidance_bridge:196 铁律：保留原 BELOW_GATE 裁决，绝不伪造 EDGE_DETECTED）；
  2. **绝不改** ``DEFAULT_MODEL_WEIGHTS`` / ``applied_strategy_weights.json`` / 任何 pkl；
  3. **绝不触碰** ``OC_APPLY_ENABLED``（2026-11-07 客户令后该开关 env 驱动默认开，
     但「决策层代码不得改写该开关」的边界不变；写回仍须双门证据且只追加审计台账）；
  4. 本模块的所有写盘仅限：
     - ``logs/oc_decisions/<date>.jsonl``（每日 artifact 台账，append）
     - ``models/observability_center_decisions.json``（latest 汇总，原子写）
  5. 对预测指标（Top-8 命中率等）**零引用** —— genome/假设评分只用元层健康度
     （§3.7.6：空转率/闸门健康/协调时延/降级率/被否决提案战绩）。

分层（§3.6.3）：
  L1 自由学习层（越狱，无 i.i.d. 约束）→ 本模块的假设池 + 证据聚合
  L2 决策 artifact 层（非劣效判据 + 组序贯）→ 本模块的 OcDecision + admission 对照
  L3 生产输出层（不越狱）→ **不在本模块**，由候选池 + 人工拍板 + 既有闸门承担

纯 stdlib + 惰性 import（重依赖仅在函数内导入，保证 import 本模块零副作用）。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

# ---------------------------------------------------------------------------
# 路径常量（_PATH 后缀命名契约：tests/conftest.py 哨兵反射依赖此后缀重定向，
# 漏登记会让全量 pytest 真实写生产 logs/oc_decisions/）
# ---------------------------------------------------------------------------
_TZ = timezone(timedelta(hours=8))

# oc_decision.py -> observability(0)/core(1)/src(2)/PL5(3)
_REPO_ROOT = Path(__file__).resolve().parents[3]
OC_DECISION_LEDGER_DIR_PATH = _REPO_ROOT / "logs" / "oc_decisions"
OC_DECISION_LATEST_PATH = _REPO_ROOT / "models" / "observability_center_decisions.json"

SCHEMA_VERSION = "oc.decision/1.0"

# 首批观测对象：4 条「在跑」通道（决策菜单 §5 批次 A1，非空转的方向逻辑）
_OBSERVED_CHANNELS = ("regret", "experience_replay", "orientation_head", "signal_gate")

# 假设状态机（越狱假设池）
HYP_OBSERVING = "observing"
HYP_TESTING = "testing"
HYP_VALIDATED = "validated"
HYP_REJECTED = "rejected"
HYP_PARKED = "parked"

# claim_type（自标注；superiority 仍走既有死门并诚实报告，non_inferiority 走非劣效门）
CLAIM_SUPERIORITY = "superiority"
CLAIM_NON_INFERIORITY = "non_inferiority"


def _iso_now() -> str:
    return datetime.now(_TZ).isoformat()


def _today_str() -> str:
    return datetime.now(_TZ).strftime("%Y%m%d")


# ---------------------------------------------------------------------------
# 证据聚合（只读各子系统 state 文件）
# ---------------------------------------------------------------------------
def collect_channel_evidence(repo_root: Optional[Path] = None) -> dict[str, Any]:
    """聚合 4 条「在跑」通道的只读证据摘要。

    任何文件缺失/损坏都只记录 ``present=False`` + 简短 error，绝不外抛
    （fail-open：证据聚合失败不得阻断 OC 构建）。
    """
    root = Path(repo_root) if repo_root else _REPO_ROOT
    logs = root / "logs"
    models = root / "models"
    out: dict[str, Any] = {}

    # ① regret（REAL + regret_apply=true，权重已偏离默认 —— §3.5 核心发现）
    try:
        p = logs / "regret_weights.json"
        if p.exists():
            d = json.loads(p.read_text(encoding="utf-8"))
            w = d.get("weights") or {}
            out["regret"] = {
                "present": True,
                "updated_at": d.get("updated_at"),
                "n_models": len(w),
                "weights": {k: round(float(v), 6) for k, v in w.items() if v is not None},
                "dw_linf": d.get("dw_linf"),
                "decision_skipped": d.get("decision_skipped"),
                "note": "REAL 生效中：predictor :2263 self.weights = rw",
            }
        else:
            out["regret"] = {"present": False, "note": "regret_weights.json 缺失"}
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        out["regret"] = {"present": False, "error": f"{type(exc).__name__}: {exc}"[:200]}

    # ② experience_replay（REAL 无条件通道）
    try:
        p = logs / "experience_replay_policy.json"
        if p.exists():
            d = json.loads(p.read_text(encoding="utf-8"))
            out["experience_replay"] = {
                "present": True,
                "updated_at": d.get("updated_at"),
                "n_decisions": len(d.get("decisions") or []),
                "note": "REAL 无条件：enhanced_predictor.py:2330+ 第 4 步",
            }
        else:
            out["experience_replay"] = {"present": False, "note": "experience_replay_policy.json 缺失"}
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        out["experience_replay"] = {"present": False, "error": f"{type(exc).__name__}: {exc}"[:200]}

    # ③ orientation_head（影子：enabled=true + apply_weight=0.0）
    try:
        p = logs / "shadow" / "orientation_head"
        files = sorted(p.glob("orientation_head_*.jsonl")) if p.exists() else []
        n_lines = 0
        for f in files[-7:]:  # 近 7 个文件
            try:
                n_lines += sum(1 for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip())
            except Exception:
                continue
        out["orientation_head"] = {
            "present": bool(files),
            "n_files": len(files),
            "n_records_recent": n_lines,
            "note": "SHADOW：apply_weight=0.0 双熔断，不改预测",
        }
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        out["orientation_head"] = {"present": False, "error": f"{type(exc).__name__}: {exc}"[:200]}

    # ④ signal_gate sweep（enabled=true，裁决恒 BELOW_GATE）
    try:
        p = models / "signal_gate_state.json"
        if p.exists():
            d = json.loads(p.read_text(encoding="utf-8"))
            out["signal_gate"] = {
                "present": True,
                "updated_at": d.get("updated_at"),
                "verdict": d.get("verdict"),
                "fdr_edge": d.get("fdr_edge"),
                "perm_passed": d.get("perm_passed"),
                "note": "sweep 在跑；predictor :3284-3315 双条件锐化（当前不触发）",
            }
        else:
            out["signal_gate"] = {"present": False, "note": "signal_gate_state.json 缺失"}
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        out["signal_gate"] = {"present": False, "error": f"{type(exc).__name__}: {exc}"[:200]}

    return {"schema_version": SCHEMA_VERSION, "collected_at": _iso_now(), "channels": out}


# ---------------------------------------------------------------------------
# 方向卡候选（只读台账，绝不写回）
# ---------------------------------------------------------------------------
def collect_direction_card_candidates(
    repo_root: Optional[Path] = None, date: Optional[str] = None
) -> list[dict[str, Any]]:
    """读取当日方向卡台账（只读）。

    ⚠️ ``logs/direction_cards/<date>.jsonl`` 是**多行 JSON 数组**（非标准 jsonl），
    必须整体 ``json.load``；逐行 ``json.loads`` 会大量报错（2026-10-19 实测）。
    本函数绝不写回该台账（硬边界 1）。
    """
    root = Path(repo_root) if repo_root else _REPO_ROOT
    day = date or _today_str()
    p = root / "logs" / "direction_cards" / f"{day}.jsonl"
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        card = entry.get("card") if isinstance(entry.get("card"), dict) else entry
        out.append(
            {
                "ts": entry.get("ts"),
                "status": entry.get("status"),
                "card_id": card.get("card_id"),
                "knob": card.get("knob"),
                "strength": card.get("strength"),
                "gate_verdict": card.get("gate_verdict"),
                "applied": card.get("applied"),
                "direction": card.get("direction"),
            }
        )
    return out


# ---------------------------------------------------------------------------
# OcDecision artifact
# ---------------------------------------------------------------------------
def collect_prediction_evidence(repo_root: Optional[Path] = None) -> dict[str, Any]:
    """【2026-12-28】聚合预测事实源证据（归档 + 校准 active），供决策消费。

    与 ``collect_channel_evidence`` 严格分离：**不进入** channels（那 4 条是元层
    通道，genome 评分禁用预测指标）；本证据只用于「是否承认无技能 / 是否回退
    校准分布」这类决策，不做基因评分。

    Returns:
        ``{"schema_version", "present", "coverage", "nll", "skill", "source"}``；
        文件缺失/损坏一律 ``present=False``（fail-open，不抛错）。
    """
    root = Path(repo_root or _REPO_ROOT)
    out: dict[str, Any] = {
        "schema_version": "oc.prediction_evidence/1.0",
        "present": False,
        "source": None,
        "skill": None,
        "coverage": None,
        "nll": None,
        "note": "",
    }
    active = root / "models" / "calibration" / "active.json"
    try:
        if active.exists():
            data = json.loads(active.read_text(encoding="utf-8"))
            metrics = data.get("metrics") or {}
            out.update(
                {
                    "present": True,
                    "source": "models/calibration/active.json",
                    "skill": data.get("skill"),
                    "coverage": metrics.get("top8_calibrated"),
                    "nll": metrics.get("nll_calibrated"),
                    "delta_nll_vs_uniform": metrics.get("delta_nll_vs_uniform"),
                    "n_observations": data.get("n_observations"),
                    "note": (
                        "NO_SKILL ⇒ 生产已回退校准后的收缩分布"
                        if data.get("skill") == "NO_SKILL"
                        else "校准层 active 参数已就绪"
                    ),
                }
            )
            return out
    except (OSError, ValueError, UnicodeDecodeError) as e:
        out["note"] = f"active 读取失败: {e}"

    # 无 active 参数时，至少给出归档覆盖（只读、轻量）
    arch = root / "data" / "archive" / "prediction_archive.json"
    try:
        if arch.exists():
            data = json.loads(arch.read_text(encoding="utf-8"))
            hits = total = 0
            for rec in data.values():
                if not isinstance(rec, dict) or not rec.get("reconciled"):
                    continue
                for h in (rec.get("hits") or {}).values():
                    if isinstance(h, dict):
                        hits += int(h.get("top8") or 0)
                        total += 1
            out.update(
                {
                    "present": total > 0,
                    "source": "data/archive/prediction_archive.json",
                    "coverage": round(hits / total, 6) if total else None,
                    "n_observations": total,
                    "note": "无校准 active 参数；覆盖来自归档对账",
                }
            )
    except (OSError, ValueError, UnicodeDecodeError) as e:
        out["note"] = f"归档读取失败: {e}"
    return out


def build_oc_decision(
    *,
    decision_id: str,
    knob: Optional[str],
    direction: Optional[dict],
    channel_evidence: dict[str, Any],
    card_candidate: Optional[dict] = None,
    suggested_strength: str = "L0_OBSERVE",
    suggested_verdict: str = "BELOW_GATE",
    admission: Optional[dict] = None,
    self_supervision_hint: Optional[str] = None,
    rollback_token: Optional[str] = None,
    rationale: str = "",
    prediction_evidence: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """构造一条 OcDecision artifact。

    ``suggested_strength`` / ``suggested_verdict`` **仅为 OC 侧建议**，不是门裁决；
    最终 ``gate_verdict`` 只能由 ``guidance_bridge.run_admission_for_cards`` 的
    signal_gate 产出（硬边界 1：OC 绝不伪造 EDGE_DETECTED）。
    """
    channels = channel_evidence.get("channels", {}) if isinstance(channel_evidence, dict) else {}
    supporting = [k for k, v in channels.items() if isinstance(v, dict) and v.get("present")]
    contradicting = [k for k, v in channels.items() if isinstance(v, dict) and not v.get("present")]
    n_sources = len(supporting)
    confidence = round(min(0.99, 0.2 + 0.15 * n_sources), 4) if n_sources else 0.0
    decision = {
        "schema_version": SCHEMA_VERSION,
        "decision_id": decision_id,
        "created_at": _iso_now(),
        "knob": knob,
        "direction": direction,
        "card_candidate": card_candidate,
        "oc_evidence": {
            "n_sources": n_sources,
            "sources_supporting": supporting,
            "sources_contradicting": contradicting,
            "channel_summary": {
                k: {
                    "present": v.get("present"),
                    "note": v.get("note", ""),
                    "verdict": v.get("verdict"),
                    "updated_at": v.get("updated_at"),
                }
                for k, v in channels.items()
                if isinstance(v, dict)
            },
        },
        "suggested_strength": suggested_strength,
        "suggested_verdict": suggested_verdict,
        "admission": admission,
        "confidence": confidence,
        "self_supervision_hint": self_supervision_hint,
        "rollback_token": rollback_token,
        "rationale": rationale,
    }
    if prediction_evidence is not None:
        # 单独命名空间（不进 oc_evidence.channels）：避免污染元层 genome 评分
        decision["prediction_evidence"] = prediction_evidence
    return decision


# ---------------------------------------------------------------------------
# admission 离线对照（A2：只读卡片对象，不写回生产台账）
# ---------------------------------------------------------------------------
def run_admission_offline(
    cards: list[Any],
    paired_diffs_provider: Any = None,
    seed: int = 12345,
) -> list[dict[str, Any]]:
    """对候选卡离线跑 ``guidance_bridge.run_admission_for_cards`` 取真实裁决。

    - 只读卡片对象（裁决结果写回**内存中的卡片副本语义**，由调用方决定是否采用）；
    - **绝不**把结果写回 ``logs/direction_cards/``（硬边界 1）；
    - 任何失败（evaluator 缺失/回测异常）降级为 ``{"admission": "unavailable", ...}``，
     绝不外抛（fail-open）。
    """
    if not cards:
        return []
    try:
        from src.core.self_learn_guidance import guidance_bridge as _gb
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        return [{"admission": "unavailable", "error": f"import failed: {exc}"[:200]}]
    try:
        judged = _gb.run_admission_for_cards(
            cards,
            evaluator=None,
            df_raw=None,
            feature_cols=None,
            paired_diffs_provider=paired_diffs_provider,
            seed=seed,
        )
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        return [{"admission": "unavailable", "error": f"{type(exc).__name__}: {exc}"[:200]}]

    out: list[dict[str, Any]] = []
    for card in judged:
        gv = card.get("gate_verdict") if isinstance(card, dict) else getattr(card, "gate_verdict", None)
        ev = card.get("evidence") if isinstance(card, dict) else getattr(card, "evidence", None)
        out.append(
            {
                "admission": "completed",
                "card_id": (
                    card.get("card_id") if isinstance(card, dict) else getattr(card, "card_id", None)
                ),
                "gate_verdict": gv,
                "evidence_keys": sorted(ev.keys()) if isinstance(ev, dict) else None,
            }
        )
    return out


# ---------------------------------------------------------------------------
# 假设池（A3 越狱层：开放假设空间 + claim_type 自标注）
# ---------------------------------------------------------------------------
class HypothesisPool:
    """开放假设池：L1 越狱层的假设登记与状态流转。

    纪律：
      - 每条假设**自标注 claim_type**：``superiority``（仍走既有死门，诚实报告）
        或 ``non_inferiority``（治理类主张，走非劣效门）；
      - **禁止**把预测指标（Top-8 命中率等）作为假设的验证依据 —— 评分只用
        元层健康度（§3.7.6）；
      - 本类只管理内存 + 落盘 ``logs/oc_decisions/hypotheses.json``（原子写），
        不写任何生产台账。
    """

    def __init__(self, repo_root: Optional[Path] = None):
        root = Path(repo_root) if repo_root else _REPO_ROOT
        self.ledger_dir = root / "logs" / "oc_decisions"
        self.pool_path = self.ledger_dir / "hypotheses.json"
        self._items: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        try:
            if self.pool_path.exists():
                data = json.loads(self.pool_path.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    self._items = [d for d in data if isinstance(d, dict)]
        except Exception:
            self._items = []

    def add(
        self,
        *,
        hypothesis_id: str,
        statement: str,
        claim_type: str = CLAIM_NON_INFERIORITY,
        meta_evidence: Optional[dict] = None,
        status: str = HYP_OBSERVING,
    ) -> dict[str, Any]:
        if claim_type not in (CLAIM_SUPERIORITY, CLAIM_NON_INFERIORITY):
            raise ValueError(f"claim_type 非法: {claim_type}")
        # 【2026-10-19 深审修复】重复 id 幂等：已存在则更新语句/证据并追加历史，
        # 绝不产生第二条同 id 记录（实测 add 两次 dup 会产生 2 条的缺陷已修）。
        for existing in self._items:
            if existing.get("hypothesis_id") == hypothesis_id:
                existing["statement"] = statement
                existing["claim_type"] = claim_type
                if meta_evidence:
                    existing["meta_evidence"] = {**existing.get("meta_evidence", {}), **meta_evidence}
                existing.setdefault("history", []).append(
                    {"ts": _iso_now(), "event": "updated", "status": existing.get("status")}
                )
                return existing
        item = {
            "schema_version": SCHEMA_VERSION,
            "hypothesis_id": hypothesis_id,
            "statement": statement,
            "claim_type": claim_type,
            "meta_evidence": meta_evidence or {},
            "status": status,
            "created_at": _iso_now(),
            "history": [{"ts": _iso_now(), "event": "created", "status": status}],
        }
        self._items.append(item)
        return item

    def adjudicate(
        self,
        hypothesis_id: str,
        paired_diffs: list[float],
        margin: float = 0.0,
        alpha: Optional[float] = None,
        seed: int = 12345,
    ) -> dict[str, Any]:
        """按假设的 claim_type 路由到对应门做**离线裁决**（A3 验收项的落地）。

        - ``non_inferiority`` → ``noninferiority_gate.adjudicate_non_inferiority``（治理类，数理可达）；
        - ``superiority`` → ``noninferiority_gate.adjudicate_claim``（优效类，仍走既有死门并诚实报告）；
        - backtest dict 结构与 ``admission_gate.adjudicate`` 一致
          （``paired_diffs`` / ``n_perm`` / ``seed`` / ``n`` / ``margin`` / ``alpha``）；
        - 结果只写回**内存中的假设对象**（history 追加），**不写任何生产台账**；
        - 任何失败降级为 ``{"routed": False, "error": ...}``，绝不外抛（fail-open）。
        """
        target = None
        for it in self._items:
            if it.get("hypothesis_id") == hypothesis_id:
                target = it
                break
        if target is None:
            return {"routed": False, "error": f"hypothesis_id 不存在: {hypothesis_id}"}
        try:
            from src.core.self_learn_guidance import noninferiority_gate as _nig
            from src.core.self_learn_guidance.constants import N_PERM_RUN

            paired = [float(x) for x in (paired_diffs or [])]
            backtest: dict[str, Any] = {
                "paired_diffs": paired,
                "n_perm": N_PERM_RUN,
                "seed": seed,
                "n": len(paired),
                "margin": margin,
            }
            if alpha is not None:
                backtest["alpha"] = alpha
            if target.get("claim_type") == CLAIM_NON_INFERIORITY:
                verdict, evidence = _nig.adjudicate_non_inferiority(backtest)
            else:
                backtest["claim_type"] = CLAIM_SUPERIORITY
                verdict, evidence = _nig.adjudicate_claim(backtest)
            target["adjudication"] = {
                "routed": True,
                "verdict": verdict,
                "evidence_keys": sorted(evidence.keys()) if isinstance(evidence, dict) else None,
                "at": _iso_now(),
            }
            target.setdefault("history", []).append(
                {"ts": _iso_now(), "event": "adjudicated", "verdict": verdict}
            )
            return target["adjudication"]
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            return {"routed": False, "error": f"{type(exc).__name__}: {exc}"[:200]}

    def transition(self, hypothesis_id: str, status: str, note: str = "") -> bool:
        valid = {HYP_OBSERVING, HYP_TESTING, HYP_VALIDATED, HYP_REJECTED, HYP_PARKED}
        if status not in valid:
            raise ValueError(f"status 非法: {status}")
        for it in self._items:
            if it.get("hypothesis_id") == hypothesis_id:
                it["status"] = status
                it["history"].append(
                    {"ts": _iso_now(), "event": "transition", "status": status, "note": note}
                )
                return True
        return False

    def list(self, status: Optional[str] = None) -> list[dict[str, Any]]:
        if status is None:
            return list(self._items)
        return [i for i in self._items if i.get("status") == status]

    def flush(self) -> Optional[Path]:
        """原子写落盘（tmp+fsync+os.replace 范式，复用 atomic_io）。"""
        try:
            from src.core.utils.atomic_io import atomic_write_json

            self.ledger_dir.mkdir(parents=True, exist_ok=True)
            payload = {
                "schema_version": SCHEMA_VERSION,
                "flushed_at": _iso_now(),
                "count": len(self._items),
                "hypotheses": self._items,
            }
            atomic_write_json(self.pool_path, payload, indent=2)
            return self.pool_path
        except Exception:
            return None  # fail-open：写盘失败不阻断（调用方可见返回 None）


# ---------------------------------------------------------------------------
# artifact 落盘 + 总线广播
# ---------------------------------------------------------------------------
def write_decision_artifacts(
    decisions: list[dict[str, Any]],
    repo_root: Optional[Path] = None,
    date: Optional[str] = None,
) -> dict[str, Any]:
    """落盘每日 artifact 台账（append）+ latest 汇总（原子写）。"""
    root = Path(repo_root) if repo_root else _REPO_ROOT
    day = date or _today_str()
    ledger = root / "logs" / "oc_decisions" / f"{day}.jsonl"
    latest = root / "models" / "observability_center_decisions.json"
    result: dict[str, Any] = {"ledger_written": 0, "latest_written": False, "ledger_path": str(ledger)}
    if not decisions:
        return result
    try:
        ledger.parent.mkdir(parents=True, exist_ok=True)
        with ledger.open("a", encoding="utf-8") as fh:
            for d in decisions:
                fh.write(json.dumps(d, ensure_ascii=False, default=str) + "\n")
        result["ledger_written"] = len(decisions)
    except Exception:
        result["ledger_error"] = "append failed"
    try:
        from src.core.utils.atomic_io import atomic_write_json

        atomic_write_json(
            latest,
            {
                "schema_version": SCHEMA_VERSION,
                "built_at": _iso_now(),
                "date": day,
                "count": len(decisions),
                "decisions": decisions,
            },
            indent=2,
        )
        result["latest_written"] = True
    except Exception:
        result["latest_error"] = "atomic write failed"
    return result


def emit_decisions_to_bus(bus: Any, decisions: list[dict[str, Any]]) -> int:
    """把 OcDecision 广播到 oc_bus（kind 为自由字符串，无白名单校验）。"""
    n = 0
    for d in decisions:
        try:
            bus.emit(
                source="oc_decision",
                kind="decision_card",
                payload={
                    "decision_id": d.get("decision_id"),
                    "knob": d.get("knob"),
                    "suggested_verdict": d.get("suggested_verdict"),
                    "confidence": d.get("confidence"),
                    "admission": (d.get("admission") or {}).get("admission")
                    if isinstance(d.get("admission"), dict)
                    else None,
                },
            )
            n += 1
        except Exception:
            continue  # fail-open：单条广播失败不影响其余
    return n
