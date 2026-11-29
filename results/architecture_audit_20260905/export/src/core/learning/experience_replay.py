# -*- coding: utf-8 -*-
"""
经验回放库 (Experience Replay Store)
=====================================

设计哲学（对应 PL5 客户诉求）
----------------------------
排列五预测系统的根本进化思路转变：

  * 旧范式 —— 代码里 *先验* 定义「这是噪声」「0.80 是上限」「FDR 不通过→永久噪声」，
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
import math
import threading
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional
from src.core.constants import MIN_DEPLOYMENTS, DEFAULT_TOP_K
import logging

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


def _now_iso() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def _append(path: Path, record: Dict[str, Any]) -> bool:
    """append-only 写，异常安全。返回是否成功。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return True
    except Exception:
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
    feature_config: Dict[str, Any],
    model_versions: Dict[str, Any],
    metrics_in_sample: Dict[str, Any],
    metrics_oos: Optional[Dict[str, Any]] = None,
    structural_break: Optional[Dict[str, Any]] = None,
    extra: Optional[Dict[str, Any]] = None,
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
    used_features: Dict[str, Any],
    per_strategy_topk: Dict[str, Any],
    actual_outcome: Optional[List[int]] = None,
    hit_results: Optional[Dict[str, Any]] = None,
    contract_used: Optional[Dict[str, Any]] = None,
    feature_groups: Optional[List[str]] = None,
    per_model_topk: Optional[Dict[str, Any]] = None,
    extra: Optional[Dict[str, Any]] = None,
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
    ok = _append(_PREDICTION_FILE, rec)
    if run_logger:
        run_logger.info(f"[replay] record_prediction period={target_period} ok={ok}")
    return ok


def record_prediction_outcome(
    target_period: int,
    actual_outcome: List[int],
    hit_results: Dict[str, Any],
    run_id: Optional[str] = None,
    cycle: Optional[str] = None,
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


# ── 回放 / merit 账本 ─────────────────────────────────────────────────
def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    out = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except Exception:
                    logging.getLogger(__name__).warning('[silent-except] src/core/learning/experience_replay.py:L231 in _read_jsonl: Exception 异常被静默吞掉，已留痕', exc_info=True)
                    continue
    except Exception:
        return out
    return out


def _extract_topk_hit(hit_results: Dict[str, Any], strategy: str, k: int = 8) -> Optional[int]:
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


def merit_ledger(min_deployments: int = MIN_DEPLOYMENTS, k: int = DEFAULT_TOP_K) -> Dict[str, Any]:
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
    preds = _read_jsonl(_PREDICTION_FILE)
    notes: List[str] = []

    # 1) 收集真实对账结果：target_period -> 完整 outcome 记录(含 actual_outcome + hit_results)
    outcome_full: Dict[int, Dict[str, Any]] = {}
    for rec in preds:
        if rec.get("kind") == "prediction_outcome":
            outcome_full[rec.get("target_period")] = rec
    # 兼容：位置键型命中回放仍用 outcome_map(hit_results)
    outcome_map: Dict[int, Dict[str, Any]] = {
        tp: (r.get("hit_results", {}) or {}) for tp, r in outcome_full.items()
    }

    # 2) 遍历预测快照，JOIN 真实命中
    fg_acc = defaultdict(lambda: {"hits": 0, "n": 0})
    fg_proxy = defaultdict(lambda: {"hits": 0, "n": 0})  # 无对应策略时的回退代理
    strat_acc = defaultdict(lambda: {"hits": 0, "n": 0})
    # 按模型聚合(第8类甄别 stacking/copula/hmm/mamba/itransformer/bayesian 谁真可信的核心维度)
    model_acc = defaultdict(lambda: {"hits": 0, "n": 0})
    MODEL_NAMES = {"stacking", "hmm", "copula", "bayesian", "mamba", "itransformer"}
    _POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
    pending = 0

    def _strategies_for_group(hr: Dict[str, Any], fg: str):
        """返回与特征组 fg 对应的策略名列表（名称相等或以组名开头/包含）。"""
        matched = [s for s in hr.keys() if s == fg or s.startswith(fg) or fg in s]
        return matched

    # 识别 hit_results 的键型：生产记录按位置键入(wan/qian/bai/shi/ge)，
    # 而非按策略键入。位置键型下，唯一可归因策略是 ensemble（生产 per_strategy_topk 仅含 ensemble）。
    POSITION_KEYS = {"wan", "qian", "bai", "shi", "ge"}
    # 经验回放可甄别的真实策略(模型)名；其余键(位置键/未知键)一律跳过，避免误标为策略
    KNOWN_STRATEGIES = {
        "stacking", "hmm", "copula", "bayesian", "bsts",
        "mamba", "itransformer", "ensemble",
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
                    _norm = "bayesian" if _mn == "bsts" else _mn
                    if _norm not in MODEL_NAMES:
                        continue
                    _present.add(_norm)
                    if _digit in (_topk or []):
                        _deploy_hit_pos[_norm] = _deploy_hit_pos.get(_norm, 0) + 1
            # 以部署为单位计入：每出现过的模型 n+=1，hits+=本部署是否至少命中 1 位置
            for _norm in _present:
                _ma = model_acc[_norm]
                _ma["n"] += 1
                if _deploy_hit_pos.get(_norm, 0) > 0:
                    _ma["hits"] += 1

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
    by_strat = _summarize(strat_acc)
    by_model = _summarize(model_acc)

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

    ledger = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _now_iso(),
        "min_deployments": min_deployments,
        "k": k,
        "by_feature_group": by_fg,
        "by_strategy": by_strat,
        "by_model": by_model,
        "notes": notes,
    }
    try:
        _MERIT_FILE.parent.mkdir(parents=True, exist_ok=True)
        _MERIT_FILE.write_text(
            json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception as e:
        import sys as _sw; print(f"[experience_replay.py:L453] 静默异常已留痕: {e!r}", file=_sw.stderr)
    return ledger


# 经验回放策略文件（预测器 _apply_dynamic_weights_if_enabled 读取并应用融合权重调整）
# 与 predictor / self_learning 中硬编码的 F:/PL5/logs/experience_replay_policy.json 一致。
EXPERIENCE_REPLAY_POLICY_PATH = _ROOT / "logs" / "experience_replay_policy.json"


def sync_experience_replay_policy(
    min_deployments: int = MIN_DEPLOYMENTS,
    baseline: float = 0.80,
    path=None,
    run_logger=None,
) -> bool:
    """【自纠正核心·2026-08-27 复检】每周期用当前 merit_ledger.by_model 重算并覆写策略文件。

    这是「经验而非先验裁决」的唯一真相来源：6 模型融合权重调整完全由当前真实样本外
    战绩(Wilson 区间)决定——超基线提权、低于基线降权、中性(区间跨基线)则不置决策。
    每周期重算 => 即便某模型曾因一次离群期被提权，后续中性化后下一周期自动剔除，
    杜绝陈旧决策长期残留（解决"仅 apply 时修剪"在稳态 i.i.d. 下永不触发的问题）。
    异常安全：任何失败返回 False，预测器消费端有独立 try/except 回退默认权重。
    """
    try:
        led = merit_ledger(min_deployments=min_deployments)
        bm = led.get("by_model", {})
        decisions = []
        for name, stat in bm.items():
            if not stat.get("credible"):
                continue
            lo = stat.get("wilson_lower", 0.0)
            hi = stat.get("wilson_upper", 1.0)
            if lo > baseline:
                _adj = round(min(0.08, max(0.02, (lo - baseline) * 0.5)), 3)
                decisions.append(
                    {"dim": "model", "name": name, "action": "boost", "weight_adjust": _adj}
                )
            elif hi < baseline:
                _adj = -round(min(0.08, max(0.02, (baseline - hi) * 0.5)), 3)
                decisions.append(
                    {"dim": "model", "name": name, "action": "degrade", "weight_adjust": _adj}
                )
            # 中性(区间跨基线): 不置决策，陈旧决策自然被剔除
        _path = Path(path) if path else EXPERIENCE_REPLAY_POLICY_PATH
        _path.parent.mkdir(parents=True, exist_ok=True)
        _path.write_text(
            json.dumps(
                {
                    "decisions": decisions,
                    "updated_at": _now_iso(),
                    "generated_by": "sync_experience_replay_policy",
                    "min_deployments": min_deployments,
                    "baseline": baseline,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        if run_logger:
            run_logger.info(
                f"[replay] 经验回放策略已按当前 merit 重算: {len(decisions)} 条决策"
            )
        return True
    except Exception:
        return False


def replay(
    feature_group: Optional[str] = None,
    strategy: Optional[str] = None,
    since: Optional[str] = None,
    limit: int = 200,
) -> Dict[str, Any]:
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


def summary() -> Dict[str, Any]:
    """供巡检调用：报告回放库存在性/记录数/最新 mtime。"""
    preds = _read_jsonl(_PREDICTION_FILE)
    trains = _read_jsonl(_TRAINING_FILE)

    def _latest(path: Path) -> Optional[str]:
        try:
            return datetime.datetime.fromtimestamp(
                path.stat().st_mtime
            ).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            return None

    return {
        "exists": _REPLAY_DIR.exists(),
        "training_records": len(trains),
        "prediction_records": len(preds),
        "training_mtime": _latest(_TRAINING_FILE),
        "prediction_mtime": _latest(_PREDICTION_FILE),
        "merit_file": _MERIT_FILE.exists(),
    }


if __name__ == "__main__":
    # ── 自证：演示用户所述场景 ─────────────────────────────────────────
    # 场景：某特征组 'copula' 曾被 FDR 「判为噪声、永久不晋升」，
    #       但经验回放显示它在 12 次部署的样本外战绩里命中率 0.83（高于基线）。
    #       经验回放库不丢弃它，反而用真实战绩把它推到高 merit。
    import shutil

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
    assert copula is not None, "copula 组应出现在账本"
    assert copula["hits"] == 10 and copula["deployments"] == 12, "copula 战绩应为 10/12"
    copula_strat = ledger["by_strategy"].get("copula")
    assert copula_strat and copula_strat["hits"] == 10, "copula 策略战绩应=10/12"
    print(f"copula 经验战绩 = {copula['hits']}/{copula['deployments']} "
          f"OOS命中率={copula['oos_hit_rate']} (Wilson下界={copula['wilson_lower']})")
    print("✔ 即便 copula 曾被 FDR 判为噪声，经验回放仍按真实战绩甄別——不先验否决。")
    print("✔ 特征组聚合已修正：copula 组精确等于其策略战绩 10/12，不再被其他策略『沾光』。")

    s = summary()
    print("\n=== summary (巡检用) ===")
    print(json.dumps(s, ensure_ascii=False, indent=2))
    print("\nSELFTEST_PASS")