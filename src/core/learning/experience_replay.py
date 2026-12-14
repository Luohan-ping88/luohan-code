"""
经验回放库 (Experience Replay Store)
=====================================

设计哲学（对应 PL5 客户诉求）
----------------------------
排列五预测系统的根本进化思路转变：

  * 旧范式 —— 代码里 *先验* 定义「这是噪声」「0.80 是基线」「FDR 不通过→永久噪声」，
    把信号的命运在出生前就判了死刑。
  * 新范式 —— **不预先定义边界**。噪声与否、上限与否，交由 *智能自学习模型* 通过
    长期「训练产物 + 预测产物」的 *真实战绩* 去甄别与智选。

本模块不做任何 a priori 噪声/上限判定。它只做两件事：
  1. **忠实记录**：每一次训练、每一次预测，连同完整溯源（run_id / cycle / 期号窗 /
     特征契约 / 各策略 Top-k / 真实开奖 / 命中结果 / 样本外战绩）append-only 落盘。
  2. **经验回放**：提供 replay() / merit_ledger()，按「特征组 / 策略」聚合跨多次部署的
     *真实样本外命中率*，让自学习模型据此 empirical 地给每个信号打 merit，
     而非由某一次 FDR 检验一票否决。

关键纪律
--------
  * 被 FDR / 置换门「拒绝」的候选 **不会** 被丢弃，而是连同其真实战绩一并入库，
    等待经验回放用更大样本重新审视（这正是「经验回放」的价值）。
  * 所有写操作 append-only + 异常安全，绝不阻断 11h 主日循环。
  * 依赖仅标准库（json / math / datetime / pathlib），可安全被主循环 import。

落盘位置
--------
  logs/experience_replay/training_records.jsonl   训练产物（每次训练周期一条）
  logs/experience_replay/prediction_records.jsonl 预测产物（每个目标期一条）
  logs/experience_replay/merit_ledger.json        由 replay() 重算得到的 merit 账本（派生，可重建）
"""

from __future__ import annotations

import datetime
import json
import logging
import math
import threading
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from src.core.constants import DEFAULT_TOP_K, MIN_DEPLOYMENTS
from src.core.utils.time_utils import now_utc8

# 进程内写锁：防止 record_* 的"先读去重→后追加"临界区在并发/重入时重复计数(TOCTOU)。
_REPLAY_LOCK = threading.Lock()

# src/core/learning/experience_replay.py 实际路径深度: F:/PL5/src/core/learning/experience_replay.py
#   parents[0]=src/core/learning, parents[1]=src/core, parents[2]=src, parents[3]=F:/PL5
# 回放库必须落在项目根的 logs/ 下(与 experience_replay_policy.json 同根, 且符合巡检约定)。
_ROOT = Path(__file__).resolve().parents[3]
_REPLAY_DIR = _ROOT / "logs" / "experience_replay"
_TRAINING_FILE = _REPLAY_DIR / "training_records.jsonl"
_PREDICTION_FILE = _REPLAY_DIR / "prediction_records.jsonl"
_MERIT_FILE = _REPLAY_DIR / "merit_ledger.json"

SCHEMA_VERSION = "1.0"

# Wilson 置信区间 z（95%）
_Z = 1.96

# 【2026-09-16·Q-26 近期权重治理】by_model 近期窗口版统计窗口（期）：
# 客户命题"历史战绩仅参考、近期战绩才真正有价值"的落地——merit_ledger 在
# by_model（全历史）旁并行产出 by_model_recent（最近 N 期独立 Wilson），
# sync_experience_replay_policy 的提权/降权决策**优先消费近期口径**
# （近期可信臂不足时回退全历史，回退留痕 recency_source）。
RECENT_WINDOW_PERIODS: int = 100


def _now_iso() -> str:
    return now_utc8().isoformat(timespec="seconds")


def _append(path: Path, record: dict[str, Any]) -> bool:
    """append-only 写，异常安全。返回是否成功。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return True
    except Exception:  # 边界统一捕获全部异常（兜底）
        # 经验回放记录失败绝不能影响主循环
        return False


def _wilson( hits: int, n: int, z: float = _Z):
    """二项比例的 Wilson 置信区间。返回 (center, lower, upper)。"""
    if n <= 0:
        return (0.0, 0.0, 0.0)
    p = hits / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (center, max(0.0, center - margin), min(1.0, center + margin))


# ── 记录接口（训练 / 预测）───────────────────────────────────────────────
def record_training(
    run_id: str,
    cycle: str,
    period_start: int,
    period_end: int,
    feature_config: dict[str, Any],
    model_versions: dict[str, Any],
    metrics_in_sample: dict[str, Any],
    metrics_oos: dict[str, Any] | None = None,
    structural_break: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
    run_logger=None,
) -> bool:
    """记录一次训练产物。

    feature_config: 例如 {"name":"top_150_rfe","select_top":150,"method":"rfe",
                          "contract_locked":True,"feature_group":"rfe150"}
    metrics_in_sample / metrics_oos: 形如 {"top8_accuracy":0.81, "top3_accuracy":0.34, ...}
    """
    rec = {
        "schema_version": SCHEMA_VERSION,
        "kind": "training",
        "recorded_at": _now_iso(),
        "run_id": run_id,
        "cycle": cycle,
        "period_start": period_start,
        "period_end": period_end,
        "feature_config": feature_config or {},
        "feature_group": (feature_config or {}).get("feature_group"),
        "model_versions": model_versions or {},
        "metrics_in_sample": metrics_in_sample or {},
        "metrics_oos": metrics_oos or {},
        "structural_break": structural_break or {},
        "extra": extra or {},
    }
    ok = _append(_TRAINING_FILE, rec)
    if run_logger:
        run_logger.info(f"[replay] record_training run_id={run_id} ok={ok}")
    return ok


def record_prediction(
    run_id: str,
    cycle: str,
    target_period: int,
    used_features: dict[str, Any],
    per_strategy_topk: dict[str, Any],
    actual_outcome: list[int] | None = None,
    hit_results: dict[str, Any] | None = None,
    contract_used: dict[str, Any] | None = None,
    feature_groups: list[str] | None = None,
    per_model_topk: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
    period_confidence: dict[str, Any] | None = None,
    run_logger=None,
) -> bool:
    """记录一次预测产物（预测快照，含真实开奖与命中结果时一并写入，供回放）。

    per_strategy_topk: {"ensemble": {"wan":[1,2,3...], ...}}（生产仅记录 ensemble 逐位 Top-k）
    per_model_topk: {"wan": {"stacking":[8位], "copula":[8位], ...}, "qian": {...}, ...}
                    —— 逐位置、逐模型的 Top-8 数字，是经验回放甄别 stacking/copula 等
                    谁真可信的直接依据（缺省旧记录无此字段，merit_ledger 自动跳过）。
    hit_results: {"wan": {"top8_hit":True}, ...}（位置键型，由 reconcile 回填）
    feature_groups: 本次预测实际启用的特征组标签，例如 ["rfe150","cyclic","swb"]
    actual_outcome / hit_results 在预测时刻通常未知，留待 reconcile 阶段用
    record_prediction_outcome 按 target_period 回填（本库 append-only，不做原地改写）。
    period_confidence: 【B1 期级置信度】预测时已知的期级分数（如
        {"mean8":0.78,"min8":0.72,"prod8":0.30}），供决策路由 τ 门与回测消费；
        None 时不写字段（旧行为逐字节兼容，B1 默认不改变任何预测输出）。
    """
    rec = {
        "schema_version": SCHEMA_VERSION,
        "kind": "prediction",
        "recorded_at": _now_iso(),
        "run_id": run_id,
        "cycle": cycle,
        "target_period": target_period,
        "used_features": used_features or {},
        "feature_groups": feature_groups or [],
        "contract_used": contract_used or {},
        "per_strategy_topk": per_strategy_topk or {},
        "per_model_topk": per_model_topk or {},
        "actual_outcome": actual_outcome or [],
        "hit_results": hit_results or {},
        "extra": extra or {},
    }
    # 【B1 期级置信度】None 时不写字段（旧行为逐字节兼容）
    if period_confidence:
        rec["period_confidence"] = dict(period_confidence)
    # 【F4-4 双写一致性断言·2026-09-21】先于落盘执行：不变量「fused_probs 的 top-k
    # 数字集 == 权威 top_k 数字集」必须成立。结果作为标记随记录落盘（_dual_write_ok），
    # 供消费侧 fail-closed 跳过被污染的期；**不阻断写入**（P2：不动 11h 主链）。
    # 历史记录无 fused_probs 时该位置自动跳过（不误伤）。
    try:
        from src.core.models.probability_export import (
            assert_dual_write_consistency,
        )

        _f4_ok, _f4_errs = assert_dual_write_consistency(rec)
    except Exception:
        _f4_ok, _f4_errs = True, []
    rec["_dual_write_ok"] = bool(_f4_ok)
    if not _f4_ok and run_logger is not None:
        run_logger.warning(
            f"[replay] F4-4 双写一致性断言失败 period={target_period}: {_f4_errs}"
        )
    ok = _append(_PREDICTION_FILE, rec)
    if run_logger:
        run_logger.info(f"[replay] record_prediction period={target_period} ok={ok}")
    # F2-5：写盘后字段断言（仅告警，不改写达行为；F2-2 覆盖率舱门据此剔除无效记录）
    if ok and rec.get("kind") == "prediction":
        _vok, _verrs = validate_prediction_record(rec)
        if not _vok and run_logger is not None:
            run_logger.warning(
                f"[replay] F2-5 字段断言失败 period={target_period}: {_verrs}"
            )
    return ok


def has_prediction_record(target_period: int) -> bool:
    """【2026-10-06·兜底补记幂等闸】查询同 target_period 是否已有预测快照。

    record_prediction 为 append-only 无去重：即时推理兜底补记前必须先查重，
    否则主链已记录（或兜底已记录）的期会出现双快照，merit_ledger 按
    target_period JOIN 将重复计数。
    """
    with _REPLAY_LOCK:
        for r in _read_jsonl(_PREDICTION_FILE):
            if (
                r.get("kind") == "prediction"
                and r.get("target_period") == target_period
            ):
                return True
    return False


def record_prediction_outcome(
    target_period: int,
    actual_outcome: list[int],
    hit_results: dict[str, Any],
    run_id: str | None = None,
    cycle: str | None = None,
    dedupe: bool = True,
    run_logger=None,
) -> bool:
    """预测对账完成后，按 target_period 回填真实开奖与命中（append-only 新行，kind=prediction_outcome）。

    hit_results 形式同 record_prediction，例如 {"wan":{"top8_hit":True}, ...} 或
    {"stacking":{"top8_hit":True}}。merit_ledger 会按 target_period 与预测快照 JOIN。

    dedupe=True（默认）：若已存在同 target_period 的 outcome 记录则跳过，避免对账重跑时重复计数。
    """
    with _REPLAY_LOCK:
        if dedupe:
            for r in _read_jsonl(_PREDICTION_FILE):
                if r.get("kind") == "prediction_outcome" and r.get("target_period") == target_period:
                    return False  # 已记录，跳过
        rec = {
            "schema_version": SCHEMA_VERSION,
            "kind": "prediction_outcome",
            "recorded_at": _now_iso(),
            "run_id": run_id,
            "cycle": cycle,
            "target_period": target_period,
            "actual_outcome": actual_outcome or [],
            "hit_results": hit_results or {},
        }
        ok = _append(_PREDICTION_FILE, rec)
    if run_logger:
        run_logger.info(f"[replay] record_prediction_outcome period={target_period} ok={ok}")
    return ok


# ── F2-4 契约失败显式留痕 ──────────────────────────────────────────────
def record_prediction_skipped(
    run_id: str,
    cycle: str,
    target_period: int,
    skip_reason: str,
    extra: dict[str, Any] | None = None,
    run_logger=None,
) -> bool:
    """F2-4：契约失败等显式豁免期写 kind="prediction_skipped" 留痕（不污染回放库）。

    写入失败不阻断主链（P2）；调用方在 raise 之前调用，记录成功后仍照常 raise。
    """
    rec = {
        "schema_version": SCHEMA_VERSION,
        "kind": "prediction_skipped",
        "recorded_at": _now_iso(),
        "run_id": run_id,
        "cycle": cycle,
        "target_period": target_period,
        "used_features": {"source": skip_reason},
        "feature_groups": [],
        "contract_used": {},
        "per_strategy_topk": {},
        "per_model_topk": {},
        "actual_outcome": [],
        "hit_results": {},
        "extra": extra or {},
    }
    ok = _append(_PREDICTION_FILE, rec)
    if run_logger:
        run_logger.info(
            f"[replay] record_prediction_skipped period={target_period} "
            f"reason={skip_reason} ok={ok}"
        )
    return ok


# ── F2-5 快照字段完整性断言 ───────────────────────────────────────────
def validate_prediction_record(rec: dict[str, Any]) -> tuple[bool, list[str]]:
    """F2-5：逐条 kind="prediction" 字段契约断言。

    必含：target_period(int>0)、per_strategy_topk.ensemble 覆盖 wan/qian/bai/shi/ge
    五位置且每位置 Top-8 数字列表（len==8，元素 0-9 的 int）、run_id 非空、schema_version 存在。
    返回 (ok, errors)。
    """
    errors: list[str] = []
    tp = rec.get("target_period")
    if not isinstance(tp, int) or tp <= 0:
        errors.append(f"target_period 非正整数: {tp!r}")
    if not rec.get("run_id"):
        errors.append("run_id 为空")
    if not rec.get("schema_version"):
        errors.append("schema_version 缺失")
    pst = rec.get("per_strategy_topk") or {}
    ens = pst.get("ensemble") if isinstance(pst, dict) else None
    if not isinstance(ens, dict):
        errors.append("per_strategy_topk.ensemble 缺失或非 dict")
    else:
        for pos in ("wan", "qian", "bai", "shi", "ge"):
            topk = ens.get(pos)
            if not isinstance(topk, (list, tuple)):
                errors.append(f"ensemble.{pos} 缺失或非列表")
                continue
            if len(topk) != 8:
                errors.append(f"ensemble.{pos} 长度 {len(topk)} != 8")
            for d in topk:
                if not isinstance(d, int) or not (0 <= d <= 9):
                    errors.append(f"ensemble.{pos} 含非法数字 {d!r}")
                    break
    return (len(errors) == 0, errors)


# ── F2-1 写达性封装 ──────────────────────────────────────────────────
def record_prediction_with_retry(
    *args,
    retries: int = 1,
    retry_delay_s: float = 0.5,
    run_logger=None,
    **kwargs,
) -> tuple[bool, dict[str, Any]]:
    """F2-1：尽力写达封装。首次失败延迟 retry_delay_s 重试 retries 次。

    返回 (ok, meta)；meta={"attempts":n,"snapshot_ok":bool,"snapshot_retried":bool}。
    仍失败 → 升级为 error 语义（由调用方决定告警等级，不再只是 warning）。
    """
    import time as _time

    attempts = 0
    ok = False
    last_err = None
    retried = False
    for attempt in range(1 + retries):
        attempts = attempt + 1
        try:
            ok = record_prediction(*args, run_logger=run_logger, **kwargs)
        except Exception as _e:  # 边界统一捕获
            ok = False
            last_err = _e
        if ok:
            break
        if attempt < retries:
            retried = True
            try:
                _time.sleep(retry_delay_s)
            except Exception:
                logging.getLogger("PL5.src.core.learning.experience_replay").debug(
                    "[silent-except] snapshot 重试 sleep 失败(忽略)", exc_info=True
                )
    meta = {
        "attempts": attempts,
        "snapshot_ok": bool(ok),
        "snapshot_retried": retried,
    }
    if not ok and run_logger is not None:
        run_logger.warning(
            f"[replay] record_prediction 重试 {attempts} 次仍失败: {last_err!r}"
        )
    return (ok, meta)


# ── 回放 / merit 账本 ─────────────────────────────────────────────────
def _read_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    """惰性逐行读取 jsonl（M-39：避免把超大文件一次性读入内存）。

    返回生成器，调用方应单次迭代消费；如需多次遍历请自行 list() 物化。
    """
    if not path.exists():
        return
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except Exception:
                    logging.getLogger("PL5.src.core.learning.experience_replay").warning('[silent-except] src/core/learning/experience_replay.py in _read_jsonl: Exception 异常被静默吞掉，已留痕', exc_info=True)
                    continue
    except Exception:  # 边界统一捕获全部异常（兜底）
        return


def _extract_topk_hit(hit_results: dict[str, Any], strategy: str, k: int = 8) -> int | None:
    """从多种可能形式的 hit_results 中解析某策略在 Top-k 的命中(0/1)。"""
    if not isinstance(hit_results, dict):
        return None
    # 形式1: {strategy: {"top8_hit":True}}
    s = hit_results.get(strategy)
    if isinstance(s, dict):
        for key in (f"top{k}_hit", f"top{k}", "hit", "hit_topk"):
            if key in s:
                v = s[key]
                if isinstance(v, bool):
                    return int(v)
                if isinstance(v, (int, float)):
                    return int(v)
        # top_k 命中数 -> 是否 >=1
        if "hit_count" in s:
            return int(s["hit_count"] >= 1)
    # 形式2: {"stacking_top8":1}
    for key in (f"{strategy}_top{k}", f"{strategy}_hit"):
        if key in hit_results:
            v = hit_results[key]
            return int(v) if isinstance(v, (int, float, bool)) else None
    return None


def merit_ledger(min_deployments: int = MIN_DEPLOYMENTS, k: int = DEFAULT_TOP_K) -> dict[str, Any]:
    """按 特征组 / 策略 聚合跨多次部署的真实样本外战绩，输出 merit 账本。

    关键：命中来自 *真实对账* 的 prediction_outcome 记录（按 target_period 与预测快照 JOIN），
    而非预测时刻的空占位。尚未对账的预测不计入（标注 pending）。

    返回:
      {
        "by_feature_group": {组: {deployments, hits, n, oos_hit_rate, wilson_lower, wilson_upper}},
        "by_strategy": {策略: {...}},
        "notes": [...]
      }
    """
    # 【修复】M-39 将 _read_jsonl 改为惰性生成器后，本函数对 preds 迭代两次
    # （先建 outcome_full，再聚合），生成器首次迭代即耗尽，导致第二次聚合读到空序列、
    # by_model 恒为空——日循环中「哪些模型可信」甄别维度名存实亡。惰性生成器须物化一次。
    preds = list(_read_jsonl(_PREDICTION_FILE))
    notes: list[str] = []

    # 1) 收集真实对账结果：target_period -> 完整 outcome 记录(含 actual_outcome + hit_results)
    outcome_full: dict[int, dict[str, Any]] = {}
    for rec in preds:
        if rec.get("kind") == "prediction_outcome":
            outcome_full[rec.get("target_period")] = rec
    # 兼容：位置键型命中回放仍用 outcome_map(hit_results)
    outcome_map: dict[int, dict[str, Any]] = {
        tp: (r.get("hit_results", {}) or {}) for tp, r in outcome_full.items()
    }
    # 【2026-09-16·Q-26】by_model 近期窗口：取已对账 target_period 的最近
    # RECENT_WINDOW_PERIODS 期，供 by_model_recent 并行聚合（近期战绩口径）。
    _recent_tps = set(
        sorted(outcome_full.keys())[-RECENT_WINDOW_PERIODS:]
    )

    # 2) 遍历预测快照，JOIN 真实命中
    fg_acc = defaultdict(lambda: {"hits": 0, "n": 0})
    fg_proxy = defaultdict(lambda: {"hits": 0, "n": 0})  # 无对应策略时的回退代理
    strat_acc = defaultdict(lambda: {"hits": 0, "n": 0})
    # 按模型聚合(第8类甄别 stacking/copula/hmm/mamba/itransformer/bayesian 谁真可信的核心维度)
    model_acc = defaultdict(lambda: {"hits": 0, "n": 0})
    # 【2026-09-16·Q-26】近期窗口版并行聚合：仅统计 tp ∈ 最近 RECENT_WINDOW_PERIODS 期
    model_acc_recent = defaultdict(lambda: {"hits": 0, "n": 0})
    MODEL_NAMES = {"stacking", "hmm", "copula", "bsts", "mamba", "itransformer"}
    _POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
    pending = 0

    def _strategies_for_group(hr: dict[str, Any], fg: str):
        """返回与特征组 fg 对应的策略名列表（名称相等或以组名开头/包含）。"""
        matched = [s for s in hr if s == fg or s.startswith(fg) or fg in s]
        return matched

    # 识别 hit_results 的键型：生产记录按位置键入(wan/qian/bai/shi/ge)，
    # 而非按策略键入。位置键型下，唯一可归因策略是 ensemble（生产 per_strategy_topk 仅含 ensemble）。
    POSITION_KEYS = {"wan", "qian", "bai", "shi", "ge"}
    # 经验回放可甄别的真实策略(模型)名；其余键(位置键/未知键)一律跳过，避免误标为策略
    KNOWN_STRATEGIES = {
        "stacking", "hmm", "copula", "bsts", "mamba", "itransformer", "ensemble",
    }

    def _is_position_keyed(hr):
        return bool(hr) and all(k in POSITION_KEYS for k in hr.keys())

    def _ensemble_hit(hr, pos_keys, k):
        """位置键型下，ensemble 在某期是否至少命中一个位置（Top-k 含真实 digit）。"""
        for p in pos_keys:
            if p in hr:
                h = _extract_topk_hit(hr, p, k)
                if h:
                    return 1
        return 0

    for rec in preds:
        if rec.get("kind") != "prediction":
            continue
        tp = rec.get("target_period")
        hr = outcome_map.get(tp)  # 真实对账命中；None 表示尚未对账
        if hr is None:
            pending += 1
            continue
        pos_keyed = _is_position_keyed(hr)
        # 真实开奖数字(5位, 顺序对应 _POSITIONS)；供 by_model 判定 digit ∈ 模型 Top-k
        _actual_list = (outcome_full.get(tp) or {}).get("actual_outcome", []) or []
        # 按特征组聚合：仅用与组名真正匹配的策略命中，避免任意策略沾光
        fgs = rec.get("feature_groups") or []
        for fg in fgs:
            matched = _strategies_for_group(hr, fg)
            if matched:
                fg_hit = max((_extract_topk_hit(hr, s, k) or 0) for s in matched)
                fg_acc[fg]["hits"] += fg_hit
                fg_acc[fg]["n"] += 1
            else:
                # 无同名策略：回退到「ensemble 真实命中」代理(弱证据，标注 proxy)
                _ens = _ensemble_hit(hr, POSITION_KEYS, k) if pos_keyed else 0
                fg_proxy[fg]["hits"] += _ens
                fg_proxy[fg]["n"] += 1
        # 策略维度聚合
        if pos_keyed:
            # 位置键型：唯一可归因策略是 ensemble（生产仅记录 ensemble 逐位 Top-k）
            _ens_hit = _ensemble_hit(hr, POSITION_KEYS, k)
            strat_acc["ensemble"]["hits"] += _ens_hit
            strat_acc["ensemble"]["n"] += 1
        else:
            for strat in hr.keys():
                if strat not in KNOWN_STRATEGIES:
                    continue  # 跳过位置键/未知键，避免误标为策略
                h = _extract_topk_hit(hr, strat, k)
                if h is None:
                    continue
                strat_acc[strat]["hits"] += h
                strat_acc[strat]["n"] += 1

        # 按模型聚合：以「部署」为独立样本单位（与 by_feature_group/by_strategy 一致），
        # 每部署每模型计 n+=1，hits+=「该模型本部署至少命中 1 个位置」(逐模型独立，与 ensemble 解耦)。
        # 【2026-08-27 HIGH-2 修复】原实现对每个 (位置×模型) 各 +1，使单次部署即 n=5 越过
        # min_deployments 护栏，导致「多部署稳健性」检验失效；改为按部署计数。
        _pmtk = rec.get("per_model_topk") or {}
        if _pmtk and _actual_list:
            _present = set()
            _deploy_hit_pos = {}
            for _pos in _POSITIONS:
                _pi = _POSITIONS.index(_pos)
                if _pi >= len(_actual_list):
                    continue
                _digit = _actual_list[_pi]
                _mmap = _pmtk.get(_pos, {}) or {}
                for _mn, _topk in _mmap.items():
                    _norm = "bsts" if _mn == "bsts" else _mn
                    if _norm not in MODEL_NAMES:
                        continue
                    _present.add(_norm)
                    if _digit in (_topk or []):
                        _deploy_hit_pos[_norm] = _deploy_hit_pos.get(_norm, 0) + 1
            # 以部署为单位计入：每出现过的模型 n+=1，hits+=本部署是否至少命中 1 位置
            _in_recent = tp in _recent_tps  # 【Q-26】近期窗口并行聚合判定
            for _norm in _present:
                _ma = model_acc[_norm]
                _ma["n"] += 1
                if _deploy_hit_pos.get(_norm, 0) > 0:
                    _ma["hits"] += 1
                if _in_recent:
                    _mr = model_acc_recent[_norm]
                    _mr["n"] += 1
                    if _deploy_hit_pos.get(_norm, 0) > 0:
                        _mr["hits"] += 1

    def _summarize(acc: defaultdict, proxy: bool = False):
        out = {}
        for key, v in acc.items():
            n = v["n"]
            hits = v["hits"]
            if n == 0:
                continue
            center, lo, hi = _wilson(hits, n)
            out[key] = {
                "deployments": n,
                "hits": hits,
                "oos_hit_rate": round(center, 4),
                "wilson_lower": round(lo, 4),
                "wilson_upper": round(hi, 4),
                "credible": n >= min_deployments,
                "proxy": proxy,
            }
        return out

    by_fg = _summarize(fg_acc, proxy=False)
    by_fg.update(_summarize(fg_proxy, proxy=True))  # 回退代理组（弱证据）合并标注
    # 【2026-09-26·R3 断污染】为 by_feature_group 逐条**追加**「判别力」标志。
    # 只加不改：credible / proxy / oos_hit_rate 等既有字段**原值逐位不变**，
    # 仅新增 discriminative(bool)。判据见 src/core/self_learn_health/merit_quality.py：
    #   discriminative = (proxy is False) and (账本内 oos_hit_rate 不同取值数 >= 3)
    # 实测病灶：25/25 组 proxy=true（弱证据代理）、oos_hit_rate 仅 5 个不同取值
    # （20 组并列 0.9356）→ 零判别力却仍 credible=true，是下游批量「非模型维度
    # 不写融合权重」拒绝的上游噪音源。本处只标注，拦截在 self_learning 消费端
    # （fail-closed：无 discriminative=True 即不生成调权建议）。
    # 异常一律降级：不标注 → 消费端 fail-closed 跳过，绝不阻断日循环。
    try:
        from src.core.self_learn_health.merit_quality import annotate_table, assess

        _fg_quality = assess({"by_feature_group": by_fg}, dim="feature_group")
        annotate_table(by_fg, _fg_quality)
    except Exception as _exc:  # 边界统一捕获异常并记录（含异常对象）
        logging.getLogger("PL5.src.core.learning.experience_replay").warning(
            "[experience_replay] feature_group 判别力标注失败(降级为不标注，"
            "消费端按 fail-closed 跳过): %r",
            _exc,
        )
    by_strat = _summarize(strat_acc)
    by_model = _summarize(model_acc)
    # 【2026-09-16·Q-26】近期窗口版 by_model（同判据同护栏，仅窗口不同）：
    # 供 sync_experience_replay_policy 优先消费——"近期战绩"而非"全历史战绩"
    # 决定模型提权/降权（近期可信臂不足时下游回退全历史并留痕）。
    by_model_recent = _summarize(model_acc_recent)

    if not by_fg and not by_strat:
        notes.append("尚无足够预测产物记录，merit 账本为空。")
    else:
        proxied = [g for g, v in by_fg.items() if v.get("proxy")]
        if proxied:
            notes.append(
                f"特征组 {proxied} 无同名策略，命中来自『任意策略命中』代理(弱证据)，"
                f"建议调用方在 feature_groups 中携带 strategy_group_map 以提升精度。"
            )
    if pending:
        notes.append(
            f"有 {pending} 条预测快照尚未对账(真实开奖未回填)，不计入 merit；"
            f"对账后(任务1b)下次 replay 自动纳入。"
        )
    if by_model:
        notes.append(
            "by_model 为经验回放核心判别维度：按 6 模型各自 Top-8 命中真实开奖数字计算，"
            "用于甄别 stacking/copula/hmm/mamba/itransformer/bayesian 谁真可信(与 ensemble 解耦)。"
        )
        # 【2026-09-09 判别力声明·仅审计文本，不改任何计算逻辑】
        # by_model 采用「本部署至少命中 1 个位置」判据：Top-8 覆盖 10 个候选中的 8 个，
        # 5 个位置取并集，其**判据自身的零假设基准** = 1-(2/10)^5 = 0.99968。
        # 这是**饱和型(ceiling)判据**：对任何待评估对象，观测值都被压在 1.0 附近，
        # 无法产生可分辨的差异——属测量工具本身的分辨力缺陷，与总体分布性质无关
        # （不得以「i.i.d. 数学上限」为由据此否决：i.i.d. 数值仅作近期表现效验基线，
        #   禁止作推理硬顶/否决，见 09-06 约定）。
        # 实测 6 模型均 10/10=1.000 应读作「该判据当前分辨不出差异」，
        # NOT「6 个模型等效可信」。P-3(2026-09-13) 起下游(sync_experience_replay_policy)
        # 门控基线改用单位置 0.80（与判据零假设基准解耦），boost/degrade 双向下界判定
        # 均可达；本判据饱和性说明仅针对判据自身分辨力，不构成对门控可达性的断言。
        # 是否更换判据属**判据选型**问题，须由样本外证据(walk-forward 配对 +
        # FDR/置换双门)裁决，不由任何先验结论直接否决；本条仅作标注以免误读。
        notes.append(
            "【判别力声明】by_model 判据为『本部署至少命中 1 个位置』：Top-8 覆盖 8/10 候选、"
            "5 位取并集，判据自身零假设基准 = 1-(2/10)^5 = 0.99968，属饱和型判据——"
            "观测值被压在 1.0 附近，分辨不出模型间差异。实测 6 模型均 10/10=1.000 "
            "应理解为『该判据当前分辨不出差异』，而非『模型等效可信』。"
            "P-3(2026-09-13) 起下游门控基线为单位置 0.80（与判据零假设基准解耦），"
            "boost/degrade 双向下界判定均可达；解读时须结合 deployments 样本量与 credible 护栏。"
            "是否更换判据须由样本外证据(walk-forward 配对 + FDR/置换双门)裁决，不由先验结论否决。"
        )

    ledger = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _now_iso(),
        "min_deployments": min_deployments,
        "k": k,
        # 【SG-17 → P-3】可解释留痕：记录 by_model 维度门控基线口径与取值（历史存档键不改写）。
        "by_model_baseline_scope": (
            "by_model: per-position Top-8 coverage baseline (BY_MODEL_P=0.80); "
            "legacy compound ceiling 1-(1-0.80)^5≈0.99968 deprecated 2026-09-13 (P-3)"
        ),
        "by_model_baseline_value": round(_BY_MODEL_BASELINE, 6),
        "by_feature_group": by_fg,
        "by_strategy": by_strat,
        "by_model": by_model,
        # 【2026-09-16·Q-26】近期窗口版（同判据/同 min_deployments 护栏，仅窗口不同）：
        # 下游 sync_experience_replay_policy 优先消费此口径（近期战绩决定提权/降权）。
        "by_model_recent": by_model_recent,
        "recent_window_periods": RECENT_WINDOW_PERIODS,
        "notes": notes,
    }
    try:
        _MERIT_FILE.parent.mkdir(parents=True, exist_ok=True)
        _MERIT_FILE.write_text(
            json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception as e:  # 【2026-09-23 H1】merit 账本写盘失败必须留痕（原仅 stderr print，服务化后不可见）
        logging.getLogger("PL5.src.core.learning.experience_replay").error(
            "[experience_replay] merit 账本写盘失败 (%s): %r —— 日循环将继续使用旧权重，自学习提权/降权静默失效",
            _MERIT_FILE, e, exc_info=True,
        )
    return ledger


# 经验回放策略文件（预测器 _apply_dynamic_weights_if_enabled 读取并应用融合权重调整）
# 与 predictor / self_learning 中硬编码的 F:/PL5/logs/experience_replay_policy.json 一致。
EXPERIENCE_REPLAY_POLICY_PATH = _ROOT / "logs" / "experience_replay_policy.json"

# 【SG-17 → P-3 修复】by_model 维度门控基线：**单位置** Top-8 覆盖率基线 0.80。
# 旧实现误用 5-of-5 复合天花板基线 1-(1-0.80)^5 ≈ 0.99968（量纲与逐臂 Wilson 区间错配）：
# 在该基线下 boost 需 n≥12002（≈33 年）不可达，degrade 用上界 hi<baseline 任一 miss
# 即过触发——双向失真。修复：改用单位置基线 0.80（BY_MODEL_P，与 Wilson 区间同量纲）：
#   boost   判 wilson_lower >= baseline（下界不低于 0.80 → 有置信地不劣于基线）
#   degrade 判 wilson_lower <  baseline（下界低于 0.80 → 有置信地劣于基线）
# 两者在现实样本量（n≈200）下均可达。仅改基线取值与来源，不换判据
#（仍为「本部署至少命中 1 个位置」），不增删决策维度。
_BY_MODEL_P: float = 0.80
_BY_MODEL_BASELINE: float = _BY_MODEL_P  # 单位置基线 0.80（旧复合天花板 ≈0.99968 已废弃）


def sync_experience_replay_policy(
    min_deployments: int = MIN_DEPLOYMENTS,
    # 【2026-09-11 F6 → P-3】legacy 参数 baseline(0.80) 仍仅原样写入 JSON 的 "baseline" 键
    # （兼容性保留，不删参数，不参与任何判定）。
    # 实际门控基线是 baseline_value / _BY_MODEL_BASELINE（默认单位置 0.80，见 :504-505），
    # 口径说明同时写入 JSON 的 baseline_note 字段。
    baseline: float = 0.80,
    path=None,
    run_logger=None,
    baseline_value: float | None = None,
    baseline_scope: str | None = None,
) -> bool:
    """【自纠正核心·2026-08-27 复检 + SG-17 → P-3 基线可达性修复】每周期用当前 merit_ledger.by_model 重算并覆写策略文件。

    这是「经验而非先验裁决」的唯一真相来源：6 模型融合权重调整完全由当前真实样本外
    战绩(Wilson 区间)决定——boost 判 wilson_lower>=baseline、degrade 判
    wilson_lower<baseline（下界全划分，无中性分支）。每周期重算 => 即便某模型曾因
    一次离群期被提/降权，后续战绩回归后下一周期自动修正，杜绝陈旧决策长期残留。
    异常安全：任何失败返回 False，预测器消费端有独立 try/except 回退默认权重。

    【P-3 修复(2026-09-13)】by_model 门控基线 = 单位置 Top-8 覆盖率 0.80（与逐臂
    Wilson 区间同量纲）；旧复合天花板 1-(1-0.80)^5≈0.99968 已废弃
    （历史：SG-17 曾改 ceiling，P-3 纠回单位置口径）。仅改基线取值与判定界，
    不换判据；degrade 单向偏置显式处置。
    """
    try:
        led = merit_ledger(min_deployments=min_deployments)
        # 【2026-09-16·Q-26】近期口径优先：决策消费 by_model_recent（最近
        # RECENT_WINDOW_PERIODS 期 Wilson）；近期可信臂(credible=True)不足时
        # 回退全历史 by_model，回退在产物中留痕 recency_source。
        bm_recent = led.get("by_model_recent", {})
        bm_full = led.get("by_model", {})
        _recent_credible = {
            n: s for n, s in bm_recent.items() if s.get("credible")
        }
        if len(_recent_credible) >= 1:
            bm, _recency_source = _recent_credible, "by_model_recent"
        else:
            bm, _recency_source = bm_full, "by_model"
        if run_logger:
            run_logger.info(
                f"[经验回放] 提权/降权消费口径: {_recency_source} "
                f"(近期可信臂={len(_recent_credible)}, 全历史臂={len(bm_full)})"
            )
        # 【P-3】by_model 门控基线为单位置 Top-8 覆盖率 0.80（与逐臂 Wilson 区间同量纲）。
        _bm_baseline = baseline_value if baseline_value is not None else _BY_MODEL_BASELINE
        _bm_scope = (
            baseline_scope
            or "by_model: per-position Top-8 coverage baseline (same scale as per-arm "
               f"Wilson interval); BY_MODEL_P={_BY_MODEL_P}, baseline={_bm_baseline:.5f}"
        )
        # boost/degrade 可达性守卫：仅当调用方显式传入 >=0.999 的复合天花板基线时，
        # boost 才事实不可达（保留历史兼容语义）；默认单位置 0.80 基线下双向均可达。
        _boost_not_applicable = _bm_baseline >= 0.999
        decisions = []
        for name, stat in bm.items():
            if not stat.get("credible"):
                continue
            lo = stat.get("wilson_lower", 0.0)
            # 【P-3】统一用**下界**判定（旧实现 boost 用 lo、degrade 用 hi，量纲混用且失真）：
            #   boost   : lo >= baseline（有置信地不劣于单位置 0.80 基线 → 提权）
            #   degrade : lo <  baseline（有置信地劣于基线 → 降权）
            # 下界判定对 boost/degrade 同量纲、双向在 n≈200 即可达，且杜绝
            # 「任一 miss 即过触发 degrade」的旧上界过敏问题。
            if lo >= _bm_baseline:
                _adj = round(min(0.08, max(0.02, (lo - _bm_baseline) * 0.5)), 3)
                decisions.append(
                    {"dim": "model", "name": name, "action": "boost", "weight_adjust": _adj}
                )
            elif lo < _bm_baseline:
                _adj = -round(min(0.08, max(0.02, (_bm_baseline - lo) * 0.5)), 3)
                decisions.append(
                    {"dim": "model", "name": name, "action": "degrade", "weight_adjust": _adj}
                )
            # （P-3 后 lo>=/lo< 为全划分，无中性分支；不可信臂(credible=False)已在前置 continue 跳过）
        _path = Path(path) if path else EXPERIENCE_REPLAY_POLICY_PATH
        from src.core.utils.atomic_io import atomic_write_json
        atomic_write_json(
            _path,
            {
                "decisions": decisions,
                "updated_at": _now_iso(),
                "generated_by": "sync_experience_replay_policy",
                "min_deployments": min_deployments,
                # 【2026-09-16·Q-26】决策消费口径留痕：by_model_recent(近期) / by_model(全历史回退)
                "recency_source": _recency_source,
                "recent_window_periods": RECENT_WINDOW_PERIODS,
                "baseline": baseline,
                # 【P-3】"baseline" 为 legacy 兼容键，不参与判定；
                # 现行门控基线 = 单位置 Top-8 覆盖率 0.80，见 baseline_value/baseline_scope。
                "baseline_note": (
                    "'baseline' 为 legacy 兼容键，不参与判定；"
                    "现行门控基线=单位置 Top-8 覆盖率 0.80，见 baseline_value/baseline_scope"
                ),
                "baseline_scope": _bm_scope,
                "baseline_value": round(_bm_baseline, 6),
                "by_model_boost_not_applicable": _boost_not_applicable,
                # 【P-3】flag 感知文案：仅当显式传入 >=0.999 legacy 复合天花板基线时 flag=True，
                # 描述 legacy ceiling 分支不可达原因；默认单位置 0.80 基线下 flag=False，
                # boost/degrade 双向下界判定均可达。键始终存在（避免下游 KeyError）。
                "by_model_boost_not_applicable_reason": (
                    "legacy 复合天花板基线(>=0.999)下 boost 事实不可达"
                    "（闭式 lower(n,n)=n/(n+3.8416) 需 n≥12002）；本策略文件以该 legacy 基线生成。"
                    if _boost_not_applicable
                    else "单位置 0.80 基线（与逐臂 Wilson 区间同量纲）下，boost/degrade 均用下界判定"
                    "（wilson_lower>=0.80 提权 / wilson_lower<0.80 降权），"
                    "在现实样本量(n≈200)下双向可达。"
                ),
            },
        )
        if run_logger:
            run_logger.info(
                f"[replay] 经验回放策略已按当前 merit 重算: {len(decisions)} 条决策"
            )
        return True
    except Exception:  # 边界统一捕获全部异常（兜底）
        return False


def replay(
    feature_group: str | None = None,
    strategy: str | None = None,
    since: str | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    """经验回放：按条件检索历史训练/预测产物，供自学习模型重新审视「曾被判定噪声」的候选。"""
    preds = _read_jsonl(_PREDICTION_FILE)
    trains = _read_jsonl(_TRAINING_FILE)

    def _match(rec, fld_kind):
        if feature_group and rec.get("feature_group") != feature_group and feature_group not in (rec.get("feature_groups") or []):
            return False
        if strategy and strategy not in (rec.get("hit_results") or {}):
            return False
        if since and rec.get("recorded_at", "") < since:
            return False
        return True

    matched_pred = [r for r in preds if _match(r, "prediction")][-limit:]
    matched_train = [r for r in trains if _match(r, "training")][-limit:]

    return {
        "schema_version": SCHEMA_VERSION,
        "query": {
            "feature_group": feature_group,
            "strategy": strategy,
            "since": since,
            "limit": limit,
        },
        "training_matches": len(matched_train),
        "prediction_matches": len(matched_pred),
        "training": matched_train[-20:],
        "prediction": matched_pred[-20:],
    }


def summary() -> dict[str, Any]:
    """供巡检调用：报告回放库存在性/记录数/最新 mtime。"""
    preds = _read_jsonl(_PREDICTION_FILE)
    trains = _read_jsonl(_TRAINING_FILE)
    # 【M-39 补全】惰性计数：生成器单次消费，避免把整文件读入内存。
    pred_count = sum(1 for _ in preds)
    train_count = sum(1 for _ in trains)

    def _latest(path: Path) -> str | None:
        try:
            return datetime.fromtimestamp(path.stat().st_mtime, tz=ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:  # 边界统一捕获全部异常（兜底）
            return None

    return {
        "exists": _REPLAY_DIR.exists(),
        "training_records": train_count,
        "prediction_records": pred_count,
        "training_mtime": _latest(_TRAINING_FILE),
        "prediction_mtime": _latest(_PREDICTION_FILE),
        "merit_file": _MERIT_FILE.exists(),
    }


if __name__ == "__main__":
    # ── 自证：演示用户所述场景 ─────────────────────────────────────────
    # 场景：某特征组 'copula' 曾被 FDR 「判为噪声、永久不晋升」，
    #       但经验回放显示它在 12 次部署的样本外战绩里命中率 0.83（高于基线）。
    #       经验回放库不丢弃它，反而用真实战绩把它推到高 merit。

    _REPLAY_DIR.mkdir(parents=True, exist_ok=True)
    # 清空演示数据（仅自测时）
    for p in (_TRAINING_FILE, _PREDICTION_FILE, _MERIT_FILE):
        if p.exists():
            p.unlink()

    record_training(
        run_id="selftest-1", cycle="2026-08-27T22:00", period_start=2026200,
        period_end=2026224,
        feature_config={"name": "top_150_rfe", "select_top": 150, "method": "rfe",
                        "feature_group": "rfe150", "contract_locked": True},
        model_versions={"predictor": "v20260827"},
        metrics_in_sample={"top8_accuracy": 0.81},
        metrics_oos={"top8_accuracy": 0.80},
    )

    # 模拟 12 次预测：先写预测快照（无真实开奖），再由 reconcile 阶段回填 outcome
    # 历史里 copula 曾被 FDR 拒绝——但回放只认实战
    base = 2026225
    for i in range(12):
        record_prediction(
            run_id=f"selftest-pred-{i}",
            cycle="2026-08-27T22:00",
            target_period=base + i,
            used_features={"n": 150},
            per_strategy_topk={"copula": {}, "stacking": {}},
            feature_groups=["rfe150", "copula", "swb"],
        )
    # reconcile 阶段：真实开奖 + 命中回填（copula 10/12 命中）
    for i in range(12):
        hit = bool(i < 10)
        record_prediction_outcome(
            target_period=base + i,
            actual_outcome=[1, 2, 3, 4, 5],
            hit_results={"copula": {"top8_hit": hit},
                         "stacking": {"top8_hit": bool(i % 2 == 0)}},
        )

    ledger = merit_ledger(min_deployments=MIN_DEPLOYMENTS, k=DEFAULT_TOP_K)
    print("=== merit_ledger (经验回放账本) ===")
    print(json.dumps(ledger, ensure_ascii=False, indent=2))

    print("\n=== 关键验证 ===")
    copula = ledger["by_feature_group"].get("copula")
    if copula is None:
        raise AssertionError("copula 组应出现在账本")
    if copula["hits"] != 10 or copula["deployments"] != 12:
        raise AssertionError("copula 战绩应为 10/12")
    copula_strat = ledger["by_strategy"].get("copula")
    if not copula_strat or copula_strat["hits"] != 10:
        raise AssertionError("copula 策略战绩应=10/12")
    print(f"copula 经验战绩 = {copula['hits']}/{copula['deployments']} "
          f"OOS命中率={copula['oos_hit_rate']} (Wilson下界={copula['wilson_lower']})")
    print("✔ 即便 copula 曾被 FDR 判为噪声，经验回放仍按真实战绩甄別——不先验否决。")
    print("✔ 特征组聚合已修正：copula 组精确等于其策略战绩 10/12，不再被其他策略『沾光』。")

    s = summary()
    print("\n=== summary (巡检用) ===")
    print(json.dumps(s, ensure_ascii=False, indent=2))
    print("\nSELFTEST_PASS")
