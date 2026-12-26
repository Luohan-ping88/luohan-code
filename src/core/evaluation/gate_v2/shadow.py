"""门控 v2 影子双写：同一份输入同时记录「旧门控裁决」与「gate_v2 裁决」，**只记录不决策**。

## 为什么是影子而不是接管

旧门控（``proper_scoring_gate.summarize``）的裁决已经进入生产主链：评估链拿它决定
是否重训，预测链拿它决定用哪套策略。直接让 gate_v2 接管会同时改变两处输出，无法判断
后续现象来自"门控更严"还是"接线写错了"。因此先做 **dual-write**：

* 输入完全相同（同一份 ``proper_scoring`` block：``n`` / ``delta_nll`` / ``p_value`` …）；
* 旧裁决与 gate_v2 裁决、证据、分歧原因写进**独立 JSONL**（默认 ``logs/gate_v2_shadow.jsonl``）；
* 返回值与既有产物**逐位不变**（本模块不修改入参，也不写主链产物）；
* 开关默认 ``shadow``；``off`` 时零写入，``enforce`` 为后续接管预留（当前仍只记录）。

## 配置优先级

``显式参数 > 环境变量 PL5_GATE_V2_SHADOW > config/gate_v2_shadow.json > 默认 shadow``

未知取值一律回落到默认 ``shadow``（宁可多记一条，也不误关证据）。

## 零漂移纪律

1. ``build_shadow_record`` 是纯函数：只读入参，返回新 dict；
2. 写盘只在 ``record_*`` 里发生，且异常一律吞掉并告警——影子记录失败不得影响日循环；
3. 记录里固定写 ``decision_authority="legacy"`` 与 ``applied=false``，防止看板误读成已生效。
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from .router import evaluate
from .taxonomy import ClaimSpec, ClaimType, Thresholds, Track

logger = logging.getLogger("PL5.src.core.evaluation.gate_v2.shadow")

SCHEMA = "gate_v2.shadow.v1"

#: 允许的模式：off（零写入）/ shadow（记录）/ enforce（预留；当前与 shadow 同行为）
MODES = ("off", "shadow", "enforce")
DEFAULT_MODE = "shadow"
ENV_KEY = "PL5_GATE_V2_SHADOW"
ENV_OUT = "PL5_GATE_V2_SHADOW_OUT"

_REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_CONFIG_PATH = _REPO_ROOT / "config" / "gate_v2_shadow.json"
DEFAULT_OUTPUT_PATH = _REPO_ROOT / "logs" / "gate_v2_shadow.jsonl"
DEFAULT_MAX_RECORDS = 200

_APPEND_LOCK = threading.Lock()

#: 影子层可预期的失败类型（I/O、序列化、判定输入非法等）。刻意不用 blind
#: ``except Exception``：真正意外的异常应由调用方边界统一兜底，避免把编程错误
#: 静默吞掉；这两处保证的是「常见故障不污染主链」，不是「永不抛出」。
_RECORD_ERRORS = (
    OSError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    ImportError,
    ArithmeticError,
    RuntimeError,
)

# 旧裁决 → 新裁决的分歧原因（稳定字符串，便于看板聚合）
_DIVERGENCE = {
    ("ACCEPT", "PASS"): ("agree", "旧 ACCEPT 与新 PASS 同向"),
    ("ACCEPT", "INCONCLUSIVE"): ("v2_stricter_alpha", "旧口径已 ACCEPT，新落地轨 α=0.01 尚未跨门槛"),
    ("ACCEPT", "FAIL"): ("v2_conflict", "旧口径 ACCEPT 与新 FAIL 冲突：需人工复核证据"),
    ("HOLD", "INCONCLUSIVE"): ("v2_underpowered_not_hold", "旧 HOLD 混合了欠功效；新口径明确为证据不足"),
    ("HOLD", "FAIL"): ("v2_has_power_to_reject", "旧 HOLD 无否决能力；新口径在足够功效下判 FAIL"),
    ("HOLD", "PASS"): ("v2_more_sensitive", "e 过程比固定样本 t 更早检出"),
    ("INSUFFICIENT", "INCONCLUSIVE"): ("agree_insufficient", "两侧都表示样本不足"),
    ("INSUFFICIENT", "PASS"): ("v2_conflict", "样本不足却被判 PASS：需人工复核"),
    ("INSUFFICIENT", "FAIL"): ("v2_conflict", "样本不足却被判 FAIL：需人工复核"),
}


def normalize_mode(value: Any) -> str:
    """把任意取值归一化为合法模式；未知值回落到默认 shadow。"""
    text = str(value or "").strip().lower()
    if text in MODES:
        return text
    return DEFAULT_MODE


def load_shadow_config(path: Path | str | None = None) -> dict[str, Any]:
    """读取影子配置；缺失/损坏一律返回空 dict（不抛异常）。"""
    target = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def resolve_mode(
    mode: str | None = None,
    *,
    env: dict[str, str] | None = None,
    config: dict[str, Any] | None = None,
) -> str:
    """按「显式参数 > 环境变量 > 配置文件 > 默认 shadow」解析模式。"""
    if mode is not None:
        return normalize_mode(mode)
    if env is None:
        raw_env = os.environ.get(ENV_KEY)
    else:
        raw_env = env.get(ENV_KEY)
    if str(raw_env or "").strip():
        return normalize_mode(raw_env)
    cfg = config if config is not None else load_shadow_config()
    return normalize_mode(cfg.get("mode"))


def resolve_output(
    output: Path | str | None = None,
    *,
    env: dict[str, str] | None = None,
    config: dict[str, Any] | None = None,
) -> Path:
    """落盘路径：``显式参数 > PL5_GATE_V2_SHADOW_OUT > 配置 output > 默认 logs/...``。"""
    if output is not None:
        return Path(output)
    raw_env = (env if env is not None else os.environ).get(ENV_OUT)
    if str(raw_env or "").strip():
        return Path(raw_env)
    cfg = config if config is not None else load_shadow_config()
    raw_cfg = cfg.get("output")
    if str(raw_cfg or "").strip():
        p = Path(str(raw_cfg))
        return p if p.is_absolute() else _REPO_ROOT / p
    return DEFAULT_OUTPUT_PATH


def _legacy_fields(block: dict[str, Any]) -> dict[str, Any]:
    """从旧门控 block 里取裁决与样本量（缺失保持 None，不臆造）。"""
    verdict = str(block.get("verdict") or "INSUFFICIENT").upper()
    try:
        n = int(block.get("n") or 0)
    except (TypeError, ValueError):
        n = 0
    return {"verdict": verdict, "n": n, "raw": dict(block)}


def _evidence_from_legacy(block: dict[str, Any], n: int) -> dict[str, Any]:
    """由旧 block 还原 gate_v2 需要的充分统计量（``n`` + ``ΣΔ``，可选 ``ΣΔ²``）。"""
    evidence: dict[str, Any] = {"n": n}
    delta_sum = block.get("delta_sum")
    if delta_sum is None:
        mean = block.get("delta_nll")
        try:
            delta_sum = float(mean) * n if mean is not None and n > 0 else None
        except (TypeError, ValueError):
            delta_sum = None
    if delta_sum is not None:
        evidence["delta_sum"] = float(delta_sum)
    for key in ("delta_sq_sum", "sigma", "sigma_delta_nll"):
        if block.get(key) is not None:
            evidence[key] = block[key]
    return evidence


def divergence_reason(legacy_verdict: str, v2_verdict: str) -> tuple[str, str]:
    """返回 ``(code, detail)``；同向时 code 为 ``agree`` 系。"""
    key = (str(legacy_verdict).upper(), str(v2_verdict).upper())
    if key in _DIVERGENCE:
        return _DIVERGENCE[key]
    if key[0] == key[1]:
        return "agree", "两侧裁决字符串一致"
    return "unmapped", f"未登记的裁决组合 {key}"


def build_shadow_record(
    legacy_block: dict[str, Any] | None,
    *,
    scope: str,
    claim_id: str | None = None,
    track: str = "land",
    context: dict[str, Any] | None = None,
    thresholds: Thresholds | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """构造一条影子记录（纯函数，不写盘、不改入参）。"""
    block = dict(legacy_block) if isinstance(legacy_block, dict) else {}
    th = thresholds or Thresholds()
    fields = _legacy_fields(block)
    evidence = _evidence_from_legacy(block, fields["n"])
    cid = claim_id or f"{scope}:unknown"

    base_claim = ClaimSpec(
        claim_id=cid,
        claim_type=ClaimType.PREDICTION,
        track=Track(track),
        mme=th.mme_prediction,
    )
    land = evaluate(base_claim, evidence, th).to_dict()
    explore = evaluate(
        ClaimSpec(
            claim_id=cid,
            claim_type=ClaimType.PREDICTION,
            track=Track.EXPLORE,
            mme=th.mme_prediction,
        ),
        evidence,
        th,
    ).to_dict()

    code, detail = divergence_reason(fields["verdict"], land["verdict"])
    return {
        "schema": SCHEMA,
        "ts": (now or datetime.now()).isoformat(timespec="seconds"),
        "scope": str(scope),
        "claim_id": cid,
        "track": land["track"],
        "decision_authority": "legacy",
        "applied": False,
        "legacy": fields,
        "gate_v2": land,
        "gate_v2_explore": explore,
        "evidence": evidence,
        "divergence": {"agree": code.startswith("agree"), "code": code, "detail": detail},
        "context": dict(context or {}),
    }


def _append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, sort_keys=True, default=str)
    with _APPEND_LOCK:
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def record_legacy_decision(
    legacy_block: dict[str, Any] | None,
    *,
    scope: str,
    claim_id: str | None = None,
    track: str = "land",
    context: dict[str, Any] | None = None,
    mode: str | None = None,
    output: Path | str | None = None,
    env: dict[str, str] | None = None,
    config: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """记录一条影子裁决；``off`` 模式返回 ``None``，任何异常都不得冒泡到主链。"""
    try:
        resolved = resolve_mode(mode, env=env, config=config)
        if resolved == "off":
            return None
        record = build_shadow_record(
            legacy_block,
            scope=scope,
            claim_id=claim_id,
            track=track,
            context=context,
            now=now,
        )
        target = resolve_output(output, env=env, config=config)
        _append_jsonl(target, record)
        return record
    except _RECORD_ERRORS as exc:  # 影子记录失败绝不能影响主链（最终兜底在调用方边界）
        logger.warning(f"[gate_v2_shadow] 记录失败(已忽略): {type(exc).__name__}: {exc}")
        return None


def record_evaluation_result(
    evaluation_result: dict[str, Any] | None,
    *,
    scope: str,
    mode: str | None = None,
    output: Path | str | None = None,
    context: dict[str, Any] | None = None,
    max_records: int | None = None,
    env: dict[str, str] | None = None,
    config: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """把一次策略评估结果里每条 ``proper_scoring`` 同时双写一份影子记录。

    只读 ``evaluation_result``：不 pop、不 round、不排序，返回值与入参互不影响。
    """
    rows: list[dict[str, Any]] = []
    try:
        result = evaluation_result if isinstance(evaluation_result, dict) else {}
        resolved = resolve_mode(mode, env=env, config=config)
        if resolved == "off":
            return rows
        cfg = config if config is not None else load_shadow_config()
        limit = int(max_records or cfg.get("max_records_per_run") or DEFAULT_MAX_RECORDS)
        strategies = result.get("strategies") if isinstance(result.get("strategies"), dict) else {}
        base_context = dict(context or {})
        base_context.setdefault("test_window", result.get("test_window"))
        for name, payload in strategies.items():
            if len(rows) >= limit:
                logger.warning(f"[gate_v2_shadow] 达到单次记录上限 {limit}，其余策略跳过")
                break
            overall = (payload or {}).get("overall") if isinstance(payload, dict) else None
            block = (overall or {}).get("proper_scoring") if isinstance(overall, dict) else None
            if not isinstance(block, dict):
                continue
            ctx = dict(base_context)
            ctx["strategy"] = name
            ctx["best_strategy"] = (result.get("best_strategy") or {}).get("name")
            record = record_legacy_decision(
                block,
                scope=scope,
                claim_id=f"{scope}:{name}",
                context=ctx,
                mode=resolved,
                output=output,
                env=env,
                config=cfg,
            )
            if record is not None:
                rows.append(record)
    except _RECORD_ERRORS as exc:  # 同上：批量记录失败不得污染主链
        logger.warning(f"[gate_v2_shadow] 批量记录失败(已忽略): {type(exc).__name__}: {exc}")
    return rows


__all__ = [
    "DEFAULT_MODE",
    "ENV_KEY",
    "ENV_OUT",
    "MODES",
    "SCHEMA",
    "build_shadow_record",
    "divergence_reason",
    "load_shadow_config",
    "normalize_mode",
    "record_evaluation_result",
    "record_legacy_decision",
    "resolve_mode",
    "resolve_output",
]
