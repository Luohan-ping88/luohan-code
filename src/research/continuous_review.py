"""
自动化复盘迭代引擎 (Continuous Review Engine)
==============================================

定位
----
把"只读复盘报告"升级为**真正闭环、持续迭代优化**的模块。直接修复 2026-08-16 审计发现的
复盘"三重断链"：

  断链1（仅退化才记录）        → 本引擎**每轮都系统记录**推理过程与数据变化（append-only，不门控）。
  断链2（建议易逝、置信度过滤即丢）→ 本引擎把证据**沉淀进可累积的结构化知识库**（KB + 策略库）。
  断链3（改超参被 tuner 覆盖）  → 本引擎**不碰超参**；把通过 FDR+置换门验证的策略写入可复用策略库，
                                  供选择性预测 / 信号门控层消费，而非去和 best_hyperparams.json 抢。

四大能力（对应用户需求）
------------------------
  ① 系统性记录每次推理与数据变化的过程  → InferenceRecorder
  ② 构建并扩充结构化知识库              → KnowledgeBase
  ③ 追踪数据演化的逻辑轨迹与因果关系    → CausalTracker
  ④ 基于历史复盘提炼可靠、可复用的策略  → StrategyMiner（FDR-BH + 置换零分布双重门控）

设计原则（沿用用户 2026-08-14 定稿的「智能学习正确范式」，并按 2026-08-27 诉求修正）
---------------------------------------------------------------------------
  * 选择性预测 / 逐期信号门控：挖掘的是"可观测的、预测*前*即知的条件 → 该位 top-k 是否更可信"，
    而非去拟合噪声、更不是裸调 LR。
  * FDR + 置换零分布门 = **多重比较校正（防过拟合护栏）**，绝非"先验宣布某信号是噪声"。
    未通过 = **当前样本证据不足**，候选被 park 进经验回放库（logs/experience_replay/）待更大样本 /
    更多部署重新审视，**绝不宣布为永久噪声、绝不丢弃**。0.80 是「长期基线（参考线，非上限）」；
    真信号与否的终极判据是经验回放里跨多次部署的**样本外真实战绩**（Wilson 置信下界是否稳定高于基线）。
  * 未达准入门即不提权：对"声称超越基线"的强主张保持严格；但对"未通过本次检验"的候选保持
    开放，留待经验回放（不据此提权 ≠ 判定为噪声）。
  * 全程防御式：任何异常仅记日志、返回 False，绝不中断 11h 主日循环。
  * 生产模式、无限时：本模块不做任何人为限时；append-only 幂等（按 last_period 增量）。

落盘产物（均在 logs/review_kb/，不触碰主循环任何文件）
-----------------------------------------------------
  inference_log.jsonl   逐期推理事件（append-only）
  data_changelog.jsonl  逐期数据变化事件（append-only）
  knowledge_base.json   结构化知识库（每轮全量重建，源为权威归档）
  causal_links.json     数据演化因果轨迹
  strategy_library.json 经证据门验证的可复用策略库（累积，按规则签名合并）
  ledger.jsonl          每轮运行台账（镜像 research_ledger 风格）
  _state.json           幂等状态（last_inference_period / last_data_rows / last_data_max_period）
  STATUS.json           最近一次运行状态（供监控/自愈读取）
人类可读摘要： results/continuous_review_YYYYMMDD.md
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

from src.core.stats import bh_qvalues
from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.time_utils import now_utc8

# [Tier-3 2026-09-04] 静默吞异常留痕。本模块承载"复盘知识库/策略库/推理记录"的持久化，
# 若干加载分支原本 `except: pass` 会把「文件损坏」伪装成「内容为空」，导致
# 策略库/状态被静默重置而无人察觉。统一留痕到 system.log；设施不可用时退化为 stderr。
try:
    from src.core.utils.logger import get_logger as _get_logger

    # 【O-37 2026-10-25】logger 名必须等于模块路径（命名空间锁），短名会渲染漂移。
    _logger = _get_logger("src.research.continuous_review")
except Exception:  # 留痕设施本身绝不能阻断复盘主流程  # 边界统一捕获全部异常（兜底）


    class _FallbackLogger:
        def warning(self, msg, *a, **k):
            print(f"[WARN][continuous_review] {msg}", file=__import__("sys").stderr)


    _logger = _FallbackLogger()

# ── 路径解析（文件位于 src/research/continuous_review.py → parents[2] = F:/PL5）──
_ROOT = Path(__file__).resolve().parents[2]
_LOGS = _ROOT / "logs"
_KB_DIR = _LOGS / "review_kb"
_KB_DIR.mkdir(parents=True, exist_ok=True)

_ARCHIVE = _ROOT / "data" / "archive" / "prediction_archive.json"
_VERIFIED = _LOGS / "verified_predictions.json"
_PROCESSED = _ROOT / "data" / "processed" / "pl5_processed.csv"

_POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
_BASELINE = 0.80  # i.i.d. 检验基线（Top-8 命中率零信息随机基线，非上限）
# kg_attribution.json 允许的最大滞后：正常节奏为「链末写、次日链首读」≈ 24h，
# 取 36h 留一次调度抖动余量；超过即判写者停更（O-128）。
_KG_FRESH_HOURS = 36.0

logger = None  # 延迟注入，避免强依赖主循环 logger


def _strategy_key(s) -> str:
    """把 strategy 字段归一化为可哈希的字符串 key。

    实测 inference_log.jsonl 中 period 2026221 的 strategy 为 dict
    （feature_strategy_manifest 形态 {"stable:all": "rfe"}），直接作为
    defaultdict 的 key 会抛 unhashable type: 'dict'（2026-08-19 修复）。
    dict → 规范化 JSON 字符串；None/空 → "unknown"；其余原样字符串化。
    """
    if isinstance(s, str):
        return s or "unknown"
    if isinstance(s, dict):
        try:
            return json.dumps(s, sort_keys=True, ensure_ascii=False)
        except Exception:  # 边界统一捕获全部异常（兜底）
            return str(s)
    return s if s is not None else "unknown"


def _is_reconciled(rec: dict) -> bool:
    """该期是否已与开奖事实对账。

    【O-126c·2026-11-01】未对账期的 ``hits`` 不具证据效力 —— 历史实现会把"还没开奖/
    还没回填"兜底写成 ``hits=0``，看起来与"预测全错"完全一样。任何统计消费方
    （KB 聚合 / 因果轨迹 / 策略挖掘 / 超参提案）都必须先过这道门，
    否则 22 期假 0 就能伪造出「命中率 0.7733→0.2、p=0.0」的崩塌。
    """
    return bool((rec or {}).get("reconciled"))


def _log(msg: str, level: str = "info"):
    """日志：优先用主循环 logger，否则降级到 stdout。"""
    global logger
    if logger is not None:
        getattr(logger, level, logger.info)(msg)
    else:
        print(f"[{level.upper()}] {msg}")




# ═══════════════════════════════════════════════════════════════════════════════
#  统计工具（轻量、自包含，镜像科研平台四重门哲学）
# ═══════════════════════════════════════════════════════════════════════════════


def _binom_sf(k: int, n: int, p0: float = _BASELINE) -> float:
    """二项分布右尾 p 值：在零假设(命中率=p0)下，观测到 >= k 次命中的概率。"""
    if n <= 0:
        return 1.0
    k = min(max(int(k), 0), n)
    # 用正态近似（大 n 稳健，避免 scipy 依赖）；n 较小时偏差可忽略（仅用于排序/FDR）
    mean = n * p0
    var = n * p0 * (1 - p0)
    if var <= 0:
        return 0.0 if k > mean else 1.0
    from math import erf, sqrt

    z = (k - 0.5 - mean) / sqrt(var)  # 连续性修正
    return 0.5 * (1.0 - erf(z / sqrt(2.0)))


def _fdr_bh(pvals: list[float], alpha: float = 0.05) -> list[bool]:
    """Benjamini-Hochberg FDR 校正，返回每项的 reject 掩码。

    【审计 M1 2026-10-25】改为 canonical ``bh_qvalues``；与旧 step-up 实现
    在 1000 组随机 p 值上逐位等价。
    """
    q = bh_qvalues([float(x) for x in pvals])
    return [bool(x <= alpha) for x in q]


def _bh_adjusted_p(pvals: list[float]) -> list[float]:
    """Benjamini-Hochberg 校正后的调整 p 值（canonical 实现，单调、封顶 1.0）。"""
    return bh_qvalues([float(x) for x in pvals])


def _perm_delta_p(
    hits: np.ndarray, matched: np.ndarray, n_perm: int = 300, rng: np.random.Generator | None = None
) -> float:
    """第四道门（置换零分布）：在打乱"匹配标签"的零分布下，观测到的
    (匹配子集命中率 − 非匹配子集命中率) 绝对值是否显著。

    返回 p_perm = 零分布中 |Δ| >= |Δ_obs| 的比例。"""
    rng = rng or np.random.default_rng(20260817)
    hits = np.asarray(hits, dtype=float)
    matched = np.asarray(matched, dtype=bool)
    n = len(hits)
    if n == 0 or matched.sum() == 0 or matched.sum() == n:
        return 1.0
    obs = hits[matched].mean() - hits[~matched].mean()
    abs_obs = abs(obs)
    # 打乱 matched 的排列（保持匹配数量不变）
    idx = np.arange(n)
    count = 0
    for _ in range(n_perm):
        perm = rng.permutation(idx)
        m_perm = matched[perm]
        # 等价于对 matched 布尔向量做随机重排
        delta = hits[m_perm].mean() - hits[~m_perm].mean()
        if abs(delta) >= abs_obs:
            count += 1
    return (count + 1) / (n_perm + 1)  # 加一平滑，避免 0


# ═══════════════════════════════════════════════════════════════════════════════
#  ① InferenceRecorder —— 系统记录每次推理与数据变化
# ═══════════════════════════════════════════════════════════════════════════════


class InferenceRecorder:
    """从权威归档(prediction_archive.json / verified_predictions.json)重建逐期推理事件，
    并检测数据变化，append-only 落盘。增量幂等：只记录 last_period 之后的新期。"""

    def __init__(self):
        self._state_path = _KB_DIR / "_state.json"
        self._inference_log = _KB_DIR / "inference_log.jsonl"
        self._data_log = _KB_DIR / "data_changelog.jsonl"

    # ── 幂等状态 ──
    def _load_state(self) -> dict:
        if self._state_path.exists():
            try:
                return json.loads(self._state_path.read_text(encoding="utf-8"))
            except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                # 原为静默 pass：文件损坏会被当成「无状态」→ 幂等进度被重置，复盘会重跑
                _logger.warning(f"复盘状态文件损坏({self._state_path})，按空状态处理(幂等进度将丢失): {_e}")
        return {
            "last_inference_period": "0",
            "last_data_rows": 0,
            "last_data_max_period": "0",
            "runs": 0,
        }

    def _save_state(self, st: dict):
        try:
            atomic_write_json(self._state_path, st, logger=_log)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            _log(f"[recorder] 状态保存失败: {e}", "warning")

    # ── 单期推理记录构建 ──
    @staticmethod
    def _build_inference_record(period: str, rec: dict, verified: dict) -> dict:
        positions_pred = {}
        for p in _POSITIONS:
            pp = (rec.get("predictions") or {}).get(p) or {}
            positions_pred[p] = {
                "top_k": pp.get("top_k"),
                "probabilities": pp.get("probabilities"),
                "uncertainty": pp.get("uncertainty"),
                "weights_used": pp.get("weights_used"),
            }
        # 命中来源优先级：归档 hits > verified > 由 top_k 重算
        # 注意：prediction_archive.json 的 hits 为嵌套结构
        #   {pos: {"top8":0/1, "top5":0/1, "top3":0/1}} 或 {pos: 0/1 浮点}
        raw_hits = rec.get("hits") or {}
        hits = {}
        for p in _POSITIONS:
            hv = raw_hits.get(p)
            if isinstance(hv, dict):
                hits[p] = float(hv.get("top8", 0) or 0)
            elif isinstance(hv, (int, float)):
                hits[p] = float(hv)
            else:
                hits[p] = 0.0
        if not any(hits.values()) and verified:
            hits = {
                p: (
                    1.0
                    if int((verified.get("actual") or {}).get(p, -1))
                    in ((rec.get("predictions") or {}).get(p) or {}).get("top_k", [])
                    else 0.0
                )
                for p in _POSITIONS
            }
        # 派生标签（供策略挖掘用）
        unc = [
            positions_pred[p]["uncertainty"]
            for p in _POSITIONS
            if isinstance(positions_pred[p]["uncertainty"], (int, float))
        ]
        tags = []
        if unc and max(unc) > 0.9:
            tags.append("high_uncertainty")
        if unc and min(unc) < 0.5:
            tags.append("low_uncertainty")
        ti = rec.get("training_info") or {}
        return {
            "period": period,
            "predicted_at": rec.get("predicted_at"),
            "source": rec.get("source"),
            "strategy": rec.get("strategy"),
            "predictions": positions_pred,
            "actual": rec.get("actual"),
            "hits": {
                p: (hits.get(p, 0.0) if isinstance(hits.get(p), (int, float)) else 0.0)
                for p in _POSITIONS
            },
            "model_info": rec.get("model_info"),
            "training_n_samples": ti.get("n_samples") if isinstance(ti, dict) else None,
            "reconciled": rec.get("reconciled"),
            "tags": tags,
        }

    # ── 主入口 ──
    def record_cycle(self) -> dict:
        """把权威归档里「已对账的事实」upsert 进逐期推理日志。

        【O-126b·2026-11-01】原实现是**单向 append-only**（``period <= last_p`` 直接跳过）：
        任何一期只要在**对账之前**被写入（此时 hits 被兜底填 0），对账完成后就永远不会被
        修正 —— 假 0 被永久冻结，并顺着 KB 聚合 / 因果轨迹 / 策略挖掘 / 超参提案 一路污染
        （实测 22/217 期，其中 2026284–2026291 连续 8 期）。

        现改为「以归档为准的 upsert」：
          * 只写 ``reconciled=True`` 的期 —— 未对账期**不落盘**，从源头杜绝"用 0 冒充未命中"；
          * 日志里已有的记录若与归档不一致（典型 = reconciled 由假变真）→ **回补重写**；
          * 归档已对账但日志缺失 → **补齐**（覆盖历史上因跳过策略而漏掉的期）。
        产物仍是同一个 ``inference_log.jsonl``（内容按 period 升序），
        且仅在确有变化时才原子重写，正常轮次等于空操作。
        """
        st = self._load_state()
        new_inf = 0
        backfilled = 0
        new_data = 0
        changed = False
        try:
            if _ARCHIVE.exists():
                archive = json.loads(_ARCHIVE.read_text(encoding="utf-8"))
                verified_map = {}
                if _VERIFIED.exists():
                    for v in json.loads(_VERIFIED.read_text(encoding="utf-8")):
                        verified_map[str(v.get("period"))] = v

                # 既有日志 -> {period: record}（同周期重复行以后者为准）
                existing: dict[str, dict] = {}
                if self._inference_log.exists():
                    for ln in self._inference_log.read_text(encoding="utf-8").splitlines():
                        ln = ln.strip()
                        if not ln:
                            continue
                        try:
                            _r = json.loads(ln)
                        except Exception as _pe:  # 边界统一捕获异常并记录（含异常对象）
                            _log(f"[recorder] 日志行解析失败(跳过): {_pe}", "warning")
                            continue
                        _p = str(_r.get("period") or "")
                        if _p:
                            existing[_p] = _r

                merged = dict(existing)
                for period in sorted(archive.keys(), key=lambda x: int(x)):
                    rec = archive[period] or {}
                    # 未对账 -> 本轮不写；对账后由下一轮本函数回补
                    if not _is_reconciled(rec):
                        continue
                    built = self._build_inference_record(
                        period, rec, verified_map.get(period)
                    )
                    old = merged.get(period)
                    if old is None:
                        merged[period] = built
                        new_inf += 1
                        changed = True
                    elif (not _is_reconciled(old)) or old.get("hits") != built.get("hits"):
                        # 假 0 -> 真事实：回补
                        merged[period] = built
                        backfilled += 1
                        changed = True

                if changed:
                    ordered = [merged[p] for p in sorted(merged.keys(), key=lambda x: int(x))]
                    body = "\n".join(json.dumps(r, ensure_ascii=False) for r in ordered) + "\n"
                    tmp = self._inference_log.with_suffix(".jsonl.tmp")
                    tmp.write_text(body, encoding="utf-8")
                    os.replace(tmp, self._inference_log)  # 原子替换，读者不会读到半截文件
                    _log(
                        f"[recorder] 推理日志已更新: 新增 {new_inf} 期, 回补 {backfilled} 期, "
                        f"共 {len(merged)} 期"
                    )
                if merged:
                    st["last_inference_period"] = str(
                        max(int(p) for p in merged.keys())
                    )

            # 数据变化检测
            new_data = self._detect_data_change(st)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            _log(f"[recorder] 记录异常: {e}", "warning")

        st["runs"] = int(st.get("runs", 0)) + 1
        self._save_state(st)
        return {
            "new_inferences": new_inf,
            "backfilled": backfilled,
            "new_data_events": new_data,
        }

    def _detect_data_change(self, st: dict) -> int:
        """对比当前 processed 数据快照与上次，记录新增开奖期数 / 行数 / 最新期号。"""
        try:
            import pandas as pd

            if not _PROCESSED.exists():
                return 0
            df = pd.read_csv(_PROCESSED, usecols=["period"])
            cur_rows = len(df)
            cur_max = str(int(df["period"].max())) if cur_rows else "0"
            prev_rows = int(st.get("last_data_rows", 0) or 0)
            prev_max = str(st.get("last_data_max_period", "0") or "0")
            if cur_rows == prev_rows and cur_max == prev_max:
                return 0
            added = cur_rows - prev_rows
            event = {
                "ts": now_utc8().isoformat(timespec="seconds"),
                "prev_rows": prev_rows,
                "cur_rows": cur_rows,
                "added_rows": added,
                "prev_max_period": prev_max,
                "cur_max_period": cur_max,
                "note": f"数据变化: +{added} 行, 最新期 {prev_max}→{cur_max}",
            }
            with self._data_log.open("a", encoding="utf-8") as f:
                f.write(json.dumps(event, ensure_ascii=False) + "\n")
            st["last_data_rows"] = cur_rows
            st["last_data_max_period"] = cur_max
            return 1
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            _log(f"[recorder] 数据变化检测异常: {e}", "warning")
            return 0


# ═══════════════════════════════════════════════════════════════════════════════
#  ② KnowledgeBase —— 构建并扩充结构化知识库
# ═══════════════════════════════════════════════════════════════════════════════


class KnowledgeBase:
    """从 inference_log.jsonl 聚合出结构化知识库：策略性能、数据时间线、特征状态。
    每轮全量重建（源为权威归档，append-only 增量由 Recorder 保证）。"""

    def __init__(self):
        self._path = _KB_DIR / "knowledge_base.json"
        self.strategies: dict = {}
        self.data_timeline: list = []
        self.inferences: list = []
        # 【O-126c·2026-11-01】仅"已对账"子集参与一切统计（命中率/因果/挖掘/提案）；
        # self.inferences 保留全量，供审计与 feature_state 取最新权重。
        self.reconciled_inferences: list = []
        self.feature_state: dict = {}

    def load(self):
        # 推理事件
        self.inferences = []
        _bad_inf = 0
        if (_KB_DIR / "inference_log.jsonl").exists():
            for line in (_KB_DIR / "inference_log.jsonl").read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    try:
                        self.inferences.append(json.loads(line))
                    except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                        _bad_inf += 1
                        if _bad_inf == 1:
                            _logger.warning(f"inference_log.jsonl 存在无法解析的行(已跳过): {_e}")
        if _bad_inf:
            _logger.warning(
                f"inference_log.jsonl 共 {_bad_inf} 行解析失败被跳过 —— "
                f"策略挖掘样本量会偏小，若持续增长需检查写入端是否被并发打断"
            )
        # 数据时间线
        self.data_timeline = []
        _bad_tl = 0
        if (_KB_DIR / "data_changelog.jsonl").exists():
            for line in (_KB_DIR / "data_changelog.jsonl").read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    try:
                        self.data_timeline.append(json.loads(line))
                    except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                        _bad_tl += 1
                        if _bad_tl == 1:
                            _logger.warning(f"data_changelog.jsonl 存在无法解析的行(已跳过): {_e}")
        if _bad_tl:
            _logger.warning(f"data_changelog.jsonl 共 {_bad_tl} 行解析失败被跳过 —— 数据演化轨迹会不完整")
        # 【O-126c】统计口径只认已对账期；未对账期的 hits 不具证据效力
        self.reconciled_inferences = [r for r in self.inferences if _is_reconciled(r)]
        return self

    def build(self) -> KnowledgeBase:
        self.load()
        # 策略聚合（【O-126c】只统计已对账期；未对账期的 0 会把命中率系统性拉低）
        strat = defaultdict(lambda: {"n": 0, "hits": defaultdict(int), "periods": []})
        for rec in self.reconciled_inferences:
            s = _strategy_key(rec.get("strategy"))
            d = strat[s]
            d["n"] += 1
            d["periods"].append(int(rec["period"]))
            for p in _POSITIONS:
                if rec.get("hits", {}).get(p, 0.0) >= 0.5:
                    d["hits"][p] += 1
        self.strategies = {}
        for s, d in strat.items():
            pos_hr = {p: round(d["hits"].get(p, 0) / d["n"], 4) for p in _POSITIONS}
            self.strategies[s] = {
                "n_used": d["n"],
                "overall_hit_rate": round(
                    sum(d["hits"].get(p, 0) for p in _POSITIONS) / (d["n"] * 5), 4
                ),
                "per_position_hit_rate": pos_hr,
                "first_period": min(d["periods"]),
                "last_period": max(d["periods"]),
            }
        # 特征状态（最新一期）
        if self.inferences:
            latest = max(self.inferences, key=lambda r: int(r["period"]))
            feat = {}
            for p in _POSITIONS:
                w = (latest.get("predictions") or {}).get(p, {}).get("weights_used") or {}
                if isinstance(w, dict):
                    feat[p] = {
                        k: round(float(v), 4) for k, v in w.items() if isinstance(v, (int, float))
                    }
            self.feature_state = {"period": latest["period"], "weights_used": feat}
        return self

    def save(self):
        payload = {
            "built_at": now_utc8().isoformat(timespec="seconds"),
            "n_inferences": len(self.inferences),
            "n_reconciled": len(self.reconciled_inferences),
            "n_strategies": len(self.strategies),
            "strategies": self.strategies,
            "data_timeline": self.data_timeline[-50:],  # 仅保留最近 50 条事件
            "feature_state": self.feature_state,
        }
        try:
            atomic_write_json(self._path, payload, logger=_log)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            _log(f"[kb] 保存失败: {e}", "warning")


# ═══════════════════════════════════════════════════════════════════════════════
#  ③ CausalTracker —— 追踪数据演化的逻辑轨迹与因果关系
# ═══════════════════════════════════════════════════════════════════════════════


class CausalTracker:
    """把"数据变化事件"与"随后的预测性能变化"关联起来，形成因果轨迹。
    诚实口径：用前后窗口的二项命中率差异 + 正态近似 p 值，不做过度拟合的因果声称。"""

    def __init__(self, kb: KnowledgeBase):
        self.kb = kb

    def track(self, window: int = 15) -> list:
        links = []
        # 【O-126c】因果层只吃已对账期：未对账期的 0 会伪造「性能崩塌」
        recs = sorted(self.kb.reconciled_inferences, key=lambda r: int(r["period"]))
        if len(recs) < 2 * window:
            return links
        # 1) 数据变化事件 → 后续性能漂移
        for ev in self.kb.data_timeline:
            try:
                ev_period = int(ev.get("cur_max_period", "0"))
            except Exception:
                logging.getLogger("PL5.src.research.continuous_review").warning('[silent-except] src/research/continuous_review.py:L540 in track: Exception 异常被静默吞掉，已留痕', exc_info=True)
                continue
            before = [r for r in recs if int(r["period"]) <= ev_period][-window:]
            after = [r for r in recs if int(r["period"]) > ev_period][:window]
            if len(before) < 5 or len(after) < 5:
                continue
            hb = np.mean([sum(r["hits"].get(p, 0) for p in _POSITIONS) / 5 for r in before])
            ha = np.mean([sum(r["hits"].get(p, 0) for p in _POSITIONS) / 5 for r in after])
            delta = round(ha - hb, 4)
            # 二项近似 p：把每期整体命中(5 位)视作 n=5 的二项
            p = self._two_window_p(before, after)
            links.append(
                {
                    "type": "data_change→performance",
                    "event": ev.get("note"),
                    "before_hit_rate": round(hb, 4),
                    "after_hit_rate": round(ha, 4),
                    "delta": delta,
                    "n_before": len(before),
                    "n_after": len(after),
                    "p_value": round(p, 4),
                    "fdr_q": None,
                    "interpretation": "",
                }
            )
        # 2) 策略性能漂移（前半 vs 后半）
        for s, info in self.kb.strategies.items():
            if info["n_used"] < 2 * window:
                continue
            s_recs = [r for r in recs if _strategy_key(r.get("strategy")) == s]
            s_recs.sort(key=lambda r: int(r["period"]))
            half = len(s_recs) // 2
            early = s_recs[:half]
            late = s_recs[half:]
            he = np.mean([sum(r["hits"].get(p, 0) for p in _POSITIONS) / 5 for r in early])
            hl = np.mean([sum(r["hits"].get(p, 0) for p in _POSITIONS) / 5 for r in late])
            p = self._two_window_p(early, late)
            links.append(
                {
                    "type": "strategy_drift",
                    "event": f"策略 {s} 前半→后半 性能",
                    "before_hit_rate": round(he, 4),
                    "after_hit_rate": round(hl, 4),
                    "delta": round(hl - he, 4),
                    "n_before": len(early),
                    "n_after": len(late),
                    "p_value": round(p, 4),
                    "fdr_q": None,
                    "interpretation": "",
                }
            )
        # FDR-BH 多重比较校正：多个 data_change / strategy_drift 同时检验会放大伪显著，
        # 用 BH 把原始 p 校正为 q，再以 q<0.05 判定显著（与项目「FDR+置换双门」dogma 一致）。
        pvals = [float(lk["p_value"]) for lk in links]
        qs = self._bh_fdr(pvals)
        for lk, q in zip(links, qs):
            lk["fdr_q"] = round(float(q), 4)
            kind = "data_change" if "data_change" in str(lk.get("type", "")) else "strategy_drift"
            lk["interpretation"] = self._interp(lk["delta"], q, kind)

        # 落盘
        try:
            atomic_write_json(_KB_DIR / "causal_links.json", links, logger=_log)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            _log(f"[causal] 保存失败: {e}", "warning")
        return links

    @staticmethod
    def _two_window_p(before: list, after: list) -> float:
        """两独立窗口整体命中率(每期5位)差异的双尾近似 p 值。"""
        from math import erf, sqrt

        # 合并为二项：每期命中数 ~ Binom(5, rate)
        kb = np.array([sum(r["hits"].get(p, 0) for p in _POSITIONS) for r in before])
        ka = np.array([sum(r["hits"].get(p, 0) for p in _POSITIONS) for r in after])
        nb, na = len(kb) * 5, len(ka) * 5
        if nb == 0 or na == 0:
            return 1.0
        pb, pa = kb.sum() / nb, ka.sum() / na
        diff = pa - pb
        # 两比例差异标准误
        se = sqrt(pb * (1 - pb) / nb + pa * (1 - pa) / na)
        if se <= 0:
            return 0.0 if abs(diff) > 1e-9 else 1.0
        z = abs(diff) / se
        return 0.5 * (1.0 - erf(z / sqrt(2.0)))

    @staticmethod
    def _bh_fdr(pvals) -> list:
        """Benjamini-Hochberg FDR 校正。返回与输入顺序一致的 q 值（clip 到 [0,1]）。"""
        p = np.asarray([float(x) for x in pvals], dtype=float)
        n = len(p)
        if n == 0:
            return []
        order = np.argsort(p)
        ranked = p[order]
        q = ranked * n / np.arange(1, n + 1)
        # 由大到小取累计最小，保证 q 单调不增
        q = np.minimum.accumulate(q[::-1])[::-1]
        out = np.empty(n)
        out[order] = np.clip(q, 0.0, 1.0)
        return out.tolist()

    @staticmethod
    def _interp(delta: float, q: float, kind: str) -> str:
        """诚实口径解释：以 FDR 校正后 q 值判定显著，且不夸大因果/regime。"""
        if q >= 0.05:
            return "FDR 校正后无统计显著漂移（零假设参照下属正常波动）"
        # q < 0.05：统计上可观测，但单次窗口比较 ≠ 因果/regime 断言
        if kind == "data_change":
            # 数据变化事件本质为训练数据窗口扩张(processed.csv 行数变化)，
            # 并非开奖结果分布变化；命中率差异主要由样本/窗口基准变化驱动。
            direction = "上升" if delta > 0 else "下降"
            return (
                f"FDR 校正后命中率{direction} ({delta})，但数据变化事件为训练数据窗口扩展"
                f"（非开奖结果分布变化），不构成 regime 漂移断言，需样本外验证"
            )
        if delta > 0:
            return f"FDR 校正后显著上升 (+{delta})，疑似可学习结构（待样本外验证）"
        return f"FDR 校正后显著下降 ({delta})，需样本外验证（非即时 regime 断言）"


# ═══════════════════════════════════════════════════════════════════════════════
#  ④ StrategyMiner —— 基于历史复盘提炼可靠、可复用的策略（FDR + 置换双重门控）
# ═══════════════════════════════════════════════════════════════════════════════


class StrategyMiner:
    """从 KB 中挖掘"可观测的、预测*前*即知的条件 → 该位 top-k 是否更可信"的元策略规则。
    每个候选过：二项检验 → FDR-BH 多重比较校正 → 置换零分布第四道门。
    仅全通过的策略写入可复用策略库（累积）。在 基线持平主导下预期大量被拦下——诚实正确。"""

    def __init__(self, kb: KnowledgeBase, cfg: dict | None = None):
        self.kb = kb
        cfg = cfg or {}
        self.n_perm = int(cfg.get("permutation", {}).get("n_perm", 300))
        self.alpha = float(cfg.get("permutation", {}).get("alpha", 0.05))
        self.fdr_alpha = float(cfg.get("fdr_alpha", 0.05))
        self.min_matched = int(cfg.get("min_matched", 20))
        self.min_total = int(cfg.get("min_total_periods", 60))
        self._lib_path = _KB_DIR / "strategy_library.json"

    def _load_library(self) -> dict:
        if self._lib_path.exists():
            try:
                return json.loads(self._lib_path.read_text(encoding="utf-8"))
            except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                # 原为静默 pass：策略库损坏会被当成「空库」→ 沉淀的可复用策略全部丢失
                _logger.warning(f"策略库文件损坏({self._lib_path})，按空库处理(已沉淀策略将丢失): {_e}")
        return {"strategies": {}, "updated_at": None}

    def mine(self) -> dict:
        # 【O-126c】策略挖掘同样只吃已对账期（未对账期的 0 会污染 matched/baseline 两侧）
        recs = self.kb.reconciled_inferences
        if len(recs) < self.min_total:
            return {
                "candidates": 0,
                "validated": 0,
                "note": f"样本不足({len(recs)}<{self.min_total})，跳过挖掘",
                "skipped_by_sample": True,
            }
        # 构造特征矩阵（预测前即可知）
        feats = []  # 每条推理的特征向量
        for r in recs:
            row = {}
            for p in _POSITIONS:
                pr = r.get("predictions", {}).get(p, {})
                row[f"unc_{p}"] = pr.get("uncertainty")
                w = pr.get("weights_used") or {}
                if isinstance(w, dict):
                    for mdl in ("stacking", "hmm", "copula", "bsts", "rl"):
                        row[f"w_{mdl}_{p}"] = w.get(mdl)
            row["_period"] = int(r["period"])
            feats.append(row)
        # 命中向量（按位）
        hit_vecs = {
            p: np.array([r["hits"].get(p, 0.0) for r in recs], dtype=float) for p in _POSITIONS
        }
        # 【M-32】原此处有一行 `np.array([r['period'] for r in recs])`，返回值未被任何变量
        # 接收（死代码），每次调用都白建一个数组。已删除。

        # 候选规则：对每个 (特征, 分位阈值, 方向) 生成一个条件
        candidates = []
        feat_names = [k for k in feats[0].keys() if k != "_period"]
        rng = np.random.default_rng(int(self.n_perm) + 1)
        for fname in feat_names:
            vals = np.array([f.get(fname) for f in feats], dtype=float)
            if np.all(np.isnan(vals)):
                continue
            qs = np.nanquantile(vals, [0.25, 0.5, 0.75])
            # 【M-31】原映射为 [">", ">", "<"]，与分位 [0.25, 0.5, 0.75] 组合后得到
            #   "x > q25"(上 75%) / "x > q50"(上 50%) / "x < q75"(下 75%)
            # ——下侧分位却配了上侧方向，方向重复两次且完全没有"下 25%"规则，
            # 导致低值端的结构性偏离永远不可能被发现。
            # 修正为 ["<", ">", ">"]：下 25% / 上 50% / 上 25%，三个方向互不重复，
            # 同时覆盖低值端与高值端。
            for q, op in zip(qs, ["<", ">", ">"]):
                if np.isnan(q):
                    continue
                if op == ">":
                    matched = vals > q
                    cond_txt = f"{fname} > {q:.3f}"
                else:
                    matched = vals < q
                    cond_txt = f"{fname} < {q:.3f}"
                # 对每个位置检验该条件下命中率是否偏离基线
                for p in _POSITIONS:
                    hv = hit_vecs[p]
                    n_match = int(matched.sum())
                    if n_match < self.min_matched or (len(hv) - n_match) < self.min_matched:
                        continue
                    hits_match = int(hv[matched].sum())
                    n_match_i = int(n_match)
                    hr = hits_match / n_match_i
                    p_binom = _binom_sf(hits_match, n_match_i, _BASELINE)
                    p_perm = _perm_delta_p(hv, matched, self.n_perm, rng)
                    candidates.append(
                        {
                            "feature": fname,
                            "position": p,
                            "op": op,
                            "threshold": round(float(q), 3),
                            "condition": f"IF {cond_txt} THEN 关注位 {p}",
                            "n_matched": n_match_i,
                            "matched_hit_rate": round(hr, 4),
                            "baseline": _BASELINE,
                            "p_binom": round(p_binom, 4),
                            "p_perm": round(p_perm, 4),
                        }
                    )
        if not candidates:
            return {"candidates": 0, "validated": 0, "note": "无候选规则生成"}

        # FDR-BH 校正（按 p_binom）
        pvals = [c["p_binom"] for c in candidates]
        rej = _fdr_bh(pvals, self.fdr_alpha)
        # 【2026-08-17 修复·问题C】真实 Benjamini-Hochberg 调整 p 值（替换原错误近似式）。
        adj_p = _bh_adjusted_p(pvals)
        for c, r, a in zip(candidates, rej, adj_p):
            c["fdr_reject"] = bool(r)
            c["adj_p_binom"] = round(float(a), 4)

        # 第四道门 + FDR 同时通过的才"验证通过"
        validated_now = [
            c
            for c in candidates
            if c["fdr_reject"] and c["p_perm"] < self.alpha and c["matched_hit_rate"] != _BASELINE
        ]
        # 未通过双门的候选：park 进策略库（status=PARKED_FOR_REPLAY），不丢弃、不宣布为噪声，
        # 留待经验回放库（跨更多部署的真实战绩）重新评估。
        # 【M-47】原为 `c not in validated_now`：字典逐个做等值比较，候选量 n 时是 O(n²)。
        # 改为按 signature 建集合做 O(1) 判定（下面的合并逻辑也用同一 signature）。
        _validated_sigs = {
            f"{c['feature']}|{c['op']}|{c['threshold']}|{c['position']}" for c in validated_now
        }
        parked_now = [
            c
            for c in candidates
            if f"{c['feature']}|{c['op']}|{c['threshold']}|{c['position']}"
            not in _validated_sigs
        ]
        # 合并进可累积策略库
        lib = self._load_library()
        merged = lib.get("strategies", {})
        now_iso = now_utc8().isoformat(timespec="seconds")
        for c in validated_now:
            sig = f"{c['feature']}|{c['op']}|{c['threshold']}|{c['position']}"
            prev = merged.get(sig)
            entry = {
                "signature": sig,
                "rule": c["condition"],
                "feature": c["feature"],
                "position": c["position"],
                "operator": c["op"],
                "threshold": c["threshold"],
                "matched_hit_rate": c["matched_hit_rate"],
                "n_matched": c["n_matched"],
                "baseline": _BASELINE,
                "p_binom": c["p_binom"],
                "p_perm": c["p_perm"],
                "adj_p_binom": c.get("adj_p_binom", c["p_binom"]),
                "fdr_reject": c["fdr_reject"],
                "perm_passed": True,
                "status": "VALIDATED",
                "first_seen": prev.get("first_seen", now_iso) if prev else now_iso,
                "last_confirmed": now_iso,
                "confirmations": (prev.get("confirmations", 0) + 1) if prev else 1,
            }
            merged[sig] = entry
        # park 未通过候选（保留证据，供经验回放重新审视；状态标记为待经验复核）
        for c in parked_now:
            sig = f"{c['feature']}|{c['op']}|{c['threshold']}|{c['position']}"
            prev = merged.get(sig)
            if prev and prev.get("status") == "VALIDATED":
                continue  # 曾经验证通过，不因单次未过双门而降级
            merged[sig] = {
                "signature": sig,
                "rule": c["condition"],
                "feature": c["feature"],
                "position": c["position"],
                "operator": c["op"],
                "threshold": c["threshold"],
                "matched_hit_rate": c["matched_hit_rate"],
                "n_matched": c["n_matched"],
                "baseline": _BASELINE,
                "p_binom": c["p_binom"],
                "p_perm": c["p_perm"],
                "adj_p_binom": c.get("adj_p_binom", c["p_binom"]),
                "fdr_reject": c["fdr_reject"],
                "perm_passed": False,
                "status": "PARKED_FOR_REPLAY",
                "first_seen": prev.get("first_seen", now_iso) if prev else now_iso,
                "last_parked": now_iso,
                "park_count": (prev.get("park_count", 0) + 1) if prev else 1,
            }
        lib["strategies"] = merged
        lib["updated_at"] = now_iso
        lib["last_run"] = {
            "candidates": len(candidates),
            "validated_this_run": len(validated_now),
            "parked_this_run": len(parked_now),
            "fdr_alpha": self.fdr_alpha,
            "perm_alpha": self.alpha,
            "n_perm": self.n_perm,
        }
        try:
            atomic_write_json(self._lib_path, lib, logger=_log)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            _log(f"[miner] 策略库保存失败: {e}", "warning")

        return {
            "candidates": len(candidates),
            "validated": len(validated_now),
            "parked_for_replay": len(parked_now),
            "fdr_reject_count": int(sum(rej)),
            "note": (
                "本轮回合挖掘完成；通过 FDR+置换双门的策略已写入可复用策略库，"
                "其余候选 park 进经验回放库待更大样本重新审视（不宣布为噪声）。"
                if validated_now or parked_now
                else "本轮回合无候选生成。"
            ),
            "validated_rules": [c["condition"] for c in validated_now],
        }


# ═══════════════════════════════════════════════════════════════════════════════
#  ⑤ HyperparamProposer —— 复盘产出「超参数 / 学习率」候选提案
#     （对应客户设计：复盘平台产物 = 超参数 + 学习率 + 特征策略逻辑，三者共同输入科研）
# ═══════════════════════════════════════════════════════════════════════════════

_BEST_HP_PATH = _ROOT / "models" / "best_hyperparams.json"
# 提案超参键 → 安全区间（防止越权破坏训练稳定性）
_HP_BOUNDS = {
    "learning_rate": (0.02, 0.30),
    "n_estimators": (80, 220),
    "max_depth": (3, 9),
    "num_leaves": (15, 63),
    "subsample": (0.6, 1.0),
    "colsample_bytree": (0.6, 1.0),
    "min_child_weight": (1, 12),
    "reg_alpha": (0.0, 2.0),
    "reg_lambda": (0.1, 3.0),
}


def _clamp(key: str, val: float) -> float:
    lo, hi = _HP_BOUNDS[key]
    return float(min(max(val, lo), hi))


def _load_baseline_hp() -> dict:
    """读取当前 tuner 经验最优 stacking.base_config 作为提案锚点。"""
    try:
        if _BEST_HP_PATH.exists():
            d = json.loads(_BEST_HP_PATH.read_text(encoding="utf-8"))
            bc = (d.get("best_config", {}) or {}).get("stacking", {}).get("base_config", {})
            return {f"stacking.base_config.{k}": float(v) for k, v in bc.items() if k in _HP_BOUNDS}
    except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
        # 原为静默 pass：锚点损坏会被当成「无历史最优」→ 提案失去参照起点
        _logger.warning(f"调参基线读取失败({_BEST_HP_PATH})，本次提案无锚点参照: {_e}")
    # 兜底默认（与 yaml 默认一致）
    return {
        f"stacking.base_config.{k}": v
        for k, v in {
            "learning_rate": 0.1,
            "n_estimators": 100,
            "max_depth": 4,
            "num_leaves": 31,
            "subsample": 0.8,
            "colsample_bytree": 0.8,
            "min_child_weight": 1,
            "reg_alpha": 0.0,
            "reg_lambda": 1.0,
        }.items()
    }


class HyperparamProposer:
    """基于 KB 信号（因果轨迹显著漂移、近期命中率趋势）提出超参/学习率调整提案。

    纪律：
      * 提案只是「输入科研的假设」，不是配置写入；最终由科研四重门决定能否晋升为锁。
      * 仅在检测到统计显著信号时才产出 lockable 调整提案；否则仅产出 baseline_anchor
        （lockable=False，标记"无 regime 漂移，沿用经验最优"）—— 保证「复盘产出超参/学习率」
        这一平台产物链路始终在线，但绝不伪造参数。
    """

    def __init__(self):
        self._path = _KB_DIR / "review_hyperparam_proposals.json"

    def propose(self, kb: KnowledgeBase, links: list) -> dict:
        baseline = _load_baseline_hp()
        proposals = []

        # — 信号1：因果轨迹中**经 BH 多重比较校正后**显著（fdr_q<0.05）的性能漂移 —
        # 【O-126c·2026-11-01】原用裸 p_value<0.05：单轮会产生 70+ 条链接同时检验，
        # 裸 p 必然批量假阳性。与项目「FDR+置换双门」纪律对齐，只认 fdr_q。
        sig = [
            lk
            for lk in (links or [])
            if lk.get("fdr_q") is not None and float(lk["fdr_q"]) < 0.05
        ]
        degr = [lk for lk in sig if float(lk.get("delta", 0)) < 0]
        impr = [lk for lk in sig if float(lk.get("delta", 0)) > 0]

        if degr:
            # 性能显著下滑 → 抑制过拟合：降学习率、降 subsample、增正则
            proposals.append(
                {
                    "hyperparams": {
                        "stacking.base_config.learning_rate": _clamp(
                            "learning_rate", baseline["stacking.base_config.learning_rate"] * 0.7
                        ),
                        "stacking.base_config.subsample": _clamp(
                            "subsample", baseline["stacking.base_config.subsample"] - 0.1
                        ),
                        "stacking.base_config.reg_lambda": _clamp(
                            "reg_lambda", baseline["stacking.base_config.reg_lambda"] * 1.5
                        ),
                        "stacking.base_config.min_child_weight": _clamp(
                            "min_child_weight",
                            baseline["stacking.base_config.min_child_weight"] + 2,
                        ),
                    },
                    "reason": "因果轨迹显示性能显著下滑(p<0.05)，提议降学习率/增正则以抑制过拟合",
                    "signal_source": f"{len(degr)} 条显著下滑因果链接",
                    "lockable": True,
                    "priority": 1,
                }
            )
        if impr:
            # 性能显著上升 → 小幅增容量捕捉疑似结构
            proposals.append(
                {
                    "hyperparams": {
                        "stacking.base_config.n_estimators": _clamp(
                            "n_estimators", baseline["stacking.base_config.n_estimators"] * 1.2
                        ),
                        "stacking.base_config.max_depth": _clamp(
                            "max_depth", baseline["stacking.base_config.max_depth"] + 1
                        ),
                        "stacking.base_config.num_leaves": _clamp(
                            "num_leaves", baseline["stacking.base_config.num_leaves"] * 1.3
                        ),
                    },
                    "reason": "因果轨迹显示性能显著上升(疑似结构)，提议小幅增容量",
                    "signal_source": f"{len(impr)} 条显著上升因果链接",
                    "lockable": True,
                    "priority": 2,
                }
            )

        # 信号总结
        signal_summary = {
            "n_significant_links": len(sig),
            "n_degradation": len(degr),
            "n_improvement": len(impr),
            "baseline_hp": baseline,
        }
        payload = {
            "generated_at": now_utc8().isoformat(timespec="seconds"),
            "note": (
                "基于 KB 因果轨迹提出超参/学习率调整提案（均为科研四重门复核的假设输入）；"
                "无显著信号时仅保留 baseline_anchor，不伪造参数。"
            ),
            "signal_summary": signal_summary,
            "proposals": proposals,
            "baseline_anchor": {
                "hyperparams": baseline,
                "reason": "当前经验最优（tuner best_hyperparams），无 regime 漂移时沿用",
                "signal_source": "tuner best_hyperparams",
                "lockable": False,
                "priority": 0,
            },
        }
        try:
            atomic_write_json(self._path, payload, logger=_log)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            _log(f"[proposer] 提案保存失败: {e}", "warning")
        return {
            "proposals": len(proposals),
            "baseline_anchor": True,
            "signal_summary": signal_summary,
        }


def consume_kg_attribution(kb: KnowledgeBase) -> dict:
    """【知识图谱致用反推】读取 send_report 产出的 kg_attribution.json，
    把归因/决策审计结论折回复盘知识库，作为下一轮策略挖掘与科研假设的证据源。

    设计：kg_attribution.json 由 send_report(KG 致用) 在每日链末产出，复盘在其之前运行，
    故本步读取的是**上一日**的归因（1 日滞后，符合闭环"致用反推"节奏）。

    【O-128·2026-11-01】新增**新鲜度门**：原实现只要文件存在就当"上一日"消费，
    而写者自 2026-08-20 起已因 ``KeyError(0)`` 连续 26 轮失败（异常被静默吞成
    「反推跳过(非致命)」），文件实际停更在 2026-08-19 —— 报告却仍写
    「消费上一日 kg_attribution: True」。这正是 O-106② 的同类错误：
    **派生状态文件必须先确认写者真在跑**，否则「有文件」≠「有数据」。
    """
    kg_path = _KB_DIR / "kg_attribution.json"
    if not kg_path.exists():
        return {
            "consumed": False,
            "note": "kg_attribution.json 尚不存在（知识图谱致用将于本日链末产出）",
        }
    try:
        kg = json.loads(kg_path.read_text(encoding="utf-8"))
        gen = kg.get("generated_at")
        age_h = None
        if gen:
            try:
                _dt = datetime.fromisoformat(str(gen))
                if _dt.tzinfo is None:
                    _dt = _dt.replace(tzinfo=now_utc8().tzinfo)
                age_h = round((now_utc8() - _dt).total_seconds() / 3600.0, 2)
            except Exception as _pe:  # 边界统一捕获异常并记录（含异常对象）
                _log(f"[复盘→KG致用] generated_at 解析失败: {_pe}", "warning")
                age_h = None
        if age_h is None or age_h > _KG_FRESH_HOURS:
            _log(
                f"[复盘→KG致用] kg_attribution 已过期(age={age_h}h > {_KG_FRESH_HOURS}h, "
                f"generated_at={gen}) -> 不折回 KB；请检查 send_report 的 KG 反推是否报错",
                "warning",
            )
            return {
                "consumed": False,
                "stale": True,
                "generated_at": gen,
                "age_hours": age_h,
                "note": (
                    f"kg_attribution.json 过期或时间戳不可解析"
                    f"（generated_at={gen}, age={age_h}h > 门限 {_KG_FRESH_HOURS}h）"
                    f"，判为**写者未在跑**，不当作「上一日」事实消费"
                ),
            }
        # 折叠出可供策略挖掘消费的精简信号
        attr = kg.get("attribution") or {}
        exp = kg.get("explain") or {}
        insights = {
            "consumed_at": now_utc8().isoformat(timespec="seconds"),
            "generated_at": gen,
            "age_hours": age_h,
            "attribution_keys": list(attr.keys()) if isinstance(attr, dict) else None,
            "explain_keys": list(exp.keys()) if isinstance(exp, dict) else None,
            "has_attribution": bool(attr),
            "has_explain": bool(exp),
        }
        # 写入 KB 供 markdown 报告与下游消费
        if isinstance(kb.feature_state, dict):
            kb.feature_state.setdefault("kg_feedback", insights)
        else:
            kb.feature_state = {"kg_feedback": insights}
        return {"consumed": True, "insights": insights}
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        _log(f"[复盘→KG致用] 消费失败(非致命): {e}", "warning")
        return {"consumed": False, "note": f"异常: {e}"}


# ═══════════════════════════════════════════════════════════════════════════════
#  引擎编排
# ═══════════════════════════════════════════════════════════════════════════════


class ContinuousReviewEngine:
    """日循环任务15b 的引擎入口。"""

    def orchestrate(self, cfg: dict | None = None, run_logger=None) -> dict:
        global logger
        if run_logger is not None:
            logger = run_logger
        cfg = cfg or {}
        t0 = time.time()
        _log("=" * 70)
        _log("【自动化复盘迭代引擎】开始本轮复盘", "info")
        report = {"started_at": now_utc8().isoformat(timespec="seconds"), "steps": {}}

        # ① 记录推理 + 数据变化
        rec = InferenceRecorder()
        rec_summary = rec.record_cycle()
        report["steps"]["record"] = rec_summary
        _log(
            f"[复盘] 新增推理 {rec_summary['new_inferences']} 条, "
            f"回补 {rec_summary.get('backfilled', 0)} 条, "
            f"数据变化 {rec_summary['new_data_events']} 条"
        )

        # ② 知识库
        kb = KnowledgeBase().build()
        kb.save()
        report["steps"]["kb"] = {
            "n_inferences": len(kb.inferences),
            "n_strategies": len(kb.strategies),
        }

        # ③ 因果轨迹
        links = CausalTracker(kb).track()
        # 【O-126c】显著口径统一为 BH 校正后的 q<0.05（裸 p 在 70+ 条同时检验下无证据效力）
        sig_links = [
            lk for lk in links if lk.get("fdr_q") is not None and float(lk["fdr_q"]) < 0.05
        ]
        report["steps"]["causal"] = {"total_links": len(links), "significant": len(sig_links)}

        # ④ 策略挖掘（默认开启，内部 FDR+置换门控）
        mine_cfg = cfg.get("strategy_mining", {})
        if mine_cfg.get("enabled", True):
            mined = StrategyMiner(kb, {**cfg, **mine_cfg}).mine()
        else:
            mined = {"candidates": 0, "validated": 0, "note": "策略挖掘按配置关闭"}
        report["steps"]["mine"] = mined

        # ⑤ 超参/学习率提案（复盘产物之一，作为科研假设输入）
        propose_cfg = cfg.get("hyperparam_proposal", {})
        if propose_cfg.get("enabled", True):
            proposed = HyperparamProposer().propose(kb, links)
        else:
            proposed = {
                "proposals": 0,
                "baseline_anchor": True,
                "note": "超参提案按配置关闭",
                "signal_summary": {},
            }
        report["steps"]["propose"] = proposed

        # 【知识图谱致用反推】消费上一日 kg_attribution，折回 KB（闭环证据源）
        kg_fb = consume_kg_attribution(kb)
        # 【B 修复·持久化时机】consume_kg_attribution 已写入 kb.feature_state["kg_feedback"]，
        # 必须在继续后续步骤前立即落盘——否则该反馈仅驻内存，下次全量重建 KB 时丢失。
        # 原子写 + fsync 保证进程崩溃/重启后 knowledge_base.json 含最新反馈。
        try:
            kb.save()
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            _log(f"[复盘] KG 反馈落盘失败(非致命): {_e}", "warning")
        report["steps"]["kg_feedback"] = kg_fb

        # ⑦ 滚动窗口短期变化监测（默认开启；窗口长度可配置，默认 10 期）
        #    复用 data/processed/pl5_processed.csv；产物 logs/review_kb/rolling_window.json。
        #    纯监测/观测层：仅产出变化指标+预警信号，绝不改写超参/权重/策略。
        rw_cfg = cfg.get("rolling_window", {})
        rolling = {"ok": False, "note": "按配置关闭"}
        if rw_cfg.get("enabled", True):
            try:
                from src.research.rolling_window_monitor import (
                    RollingWindowMonitor,
                    WindowConfig,
                )

                rw = RollingWindowMonitor(cfg=WindowConfig.from_dict(rw_cfg)).run(run_logger=logger)
                lw = rw.get("latest_window", {}) or {}
                rolling = {
                    "ok": bool(rw.get("ok", False)),
                    "window_len": lw.get("n"),
                    "end_period": lw.get("end_period"),
                    "total_warnings": lw.get("total_warnings"),
                    "composite_alert": lw.get("composite_alert"),
                    "signals": lw.get("signals", []),
                    "alert_windows": (rw.get("summary", {}) or {}).get("alert_windows"),
                    "total_windows": (rw.get("summary", {}) or {}).get("total_windows"),
                    "note": "监测产物 rolling_window.json 已落盘",
                }
                _log(
                    f"[滚动窗口] 窗口 {rw_cfg.get('window_len', 10)} 期监测完成, "
                    f"预警信号 {len(lw.get('signals', []))} 条",
                    "info",
                )
            except Exception as _rwe:  # 边界统一捕获异常并记录（含异常对象）
                _log(f"[滚动窗口] 监测跳过(非致命): {_rwe}", "warning")
                rolling = {"ok": False, "note": f"异常跳过: {_rwe}"}
        report["steps"]["rolling_window"] = rolling

        # 先完成报告时间戳，再写台账/状态/摘要（避免引用未赋值的 finished_at）
        report["elapsed_sec"] = round(time.time() - t0, 1)
        report["finished_at"] = now_utc8().isoformat(timespec="seconds")

        # 台账 + 状态 + 人类摘要
        self._write_ledger(report)
        self._write_status(report, elapsed=report["elapsed_sec"])
        self._write_markdown(report, kb, links, mined, proposed, kg_fb, rolling)
        _log(
            f"[复盘] 完成: 用时 {report['elapsed_sec']}s, 验证策略 {mined.get('validated', 0)} 条, "
            f"超参提案 {proposed.get('proposals', 0)} 条",
            "info",
        )

        # 【平台总线·复盘→科研】把复盘三类产物（特征策略 + 超参/学习率 + 知识图谱致用）
        # 全部导出为科研候选假设（纯证据链路，LIVE）。下游 task_research_sweep 消费
        # review_hypotheses.json，经四重门独立复核后晋升为训练锁/清单。
        try:
            from src.research.review_to_research_bridge import export_review_hypotheses

            exp = export_review_hypotheses(run_logger=logger)
            _log(f"[复盘→科研] {exp.get('note')}", "info")
            report["steps"]["review_to_research"] = exp
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            _log(f"[复盘→科研] 导出跳过(非致命): {_e}", "warning")

        return report

    def _write_ledger(self, report: dict):
        try:

            ledger = _KB_DIR / "ledger.jsonl"
            with ledger.open("a", encoding="utf-8") as f:
                f.write(
                    json.dumps(
                        {
                            "ts": report["finished_at"],
                            "new_inferences": report["steps"]["record"]["new_inferences"],
                            "new_data_events": report["steps"]["record"]["new_data_events"],
                            "kb_inferences": report["steps"]["kb"]["n_inferences"],
                            "causal_significant": report["steps"]["causal"]["significant"],
                            "strategy_candidates": report["steps"]["mine"].get("candidates", 0),
                            "strategy_validated": report["steps"]["mine"].get("validated", 0),
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            _log(f"[复盘] 台账写入失败: {e}", "warning")

    def _write_status(self, report: dict, elapsed: float):
        try:
            atomic_write_json(
                _KB_DIR / "STATUS.json",
                {
                    "last_run": report["finished_at"],
                    "elapsed_sec": round(elapsed, 1),
                    "new_inferences": report["steps"]["record"]["new_inferences"],
                    "new_data_events": report["steps"]["record"]["new_data_events"],
                    "kb_inferences": report["steps"]["kb"]["n_inferences"],
                    "causal_significant": report["steps"]["causal"]["significant"],
                    "strategy_validated": report["steps"]["mine"].get("validated", 0),
                    "ok": True,
                },
                logger=_log,
            )
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            _log(f"[复盘] STATUS 写入失败: {e}", "warning")

    def _write_markdown(
        self,
        report: dict,
        kb: KnowledgeBase,
        links: list,
        mined: dict,
        proposed: dict | None = None,
        kg_fb: dict | None = None,
        rolling: dict | None = None,
    ):
        try:
            today = now_utc8().strftime("%Y%m%d")
            out = _ROOT / "results" / f"continuous_review_{today}.md"
            rec = report["steps"]["record"]
            proposed = proposed or {}
            kg_fb = kg_fb or {}
            rolling = rolling or {}
            lines = [
                f"# 自动化复盘迭代报告 {today}\n",
                f"- 运行时间: {report['finished_at']}（用时 {report['elapsed_sec']}s）\n",
                "## ① 逐期推理与数据变化记录\n",
                f"- 本轮新增推理事件: **{rec['new_inferences']}** 条",
                f"- 本轮数据变化事件: **{rec['new_data_events']}** 条",
                f"- 知识库累计推理: {report['steps']['kb']['n_inferences']} 期, "
                f"策略数: {report['steps']['kb']['n_strategies']}\n",
                "## ② 策略性能概览（知识库）\n",
            ]
            for s, info in sorted(kb.strategies.items(), key=lambda kv: -kv[1]["overall_hit_rate"]):
                lines.append(
                    f"- 策略 `{s}`: 使用 {info['n_used']} 期, 整体命中率 "
                    f"**{info['overall_hit_rate']}**, 逐位 {info['per_position_hit_rate']}"
                )
            lines += [
                "\n## ③ 数据演化因果轨迹\n",
                f"- 因果链接总数: {report['steps']['causal']['total_links']}, "
                f"统计显著(p<0.05): **{report['steps']['causal']['significant']}**\n",
            ]
            for lk in links[:12]:
                lines.append(
                    f"  - [{lk['type']}] {lk['event']}: {lk['before_hit_rate']} → "
                    f"{lk['after_hit_rate']} (Δ={lk['delta']}, p={lk['p_value']}) — {lk['interpretation']}"
                )
            lines += [
                "\n## ④ 可复用策略挖掘（FDR-BH + 置换零分布双门控）\n",
                f"- 候选规则: {mined.get('candidates', 0)}, "
                f"本轮回合验证通过: **{mined.get('validated', 0)}**",
                f"- {mined.get('note', '')}\n",
            ]
            if mined.get("validated_rules"):
                for r in mined["validated_rules"]:
                    lines.append(f"  - ✅ {r}")
            lines += [
                "\n## ⑤ 复盘产出：超参数 / 学习率 提案（输入科研的假设）\n",
                f"- 本轮回合调整提案: **{proposed.get('proposals', 0)}** 条"
                f"（baseline_anchor 始终保留，lockable=False）",
                f"- 信号概要: {proposed.get('signal_summary', {})}",
                "\n## ⑥ 知识图谱致用反推\n",
                f"- 消费 kg_attribution: {kg_fb.get('consumed', False)}"
                f"（generated_at={kg_fb.get('generated_at') or 'NA'}, "
                f"age={kg_fb.get('age_hours')}h"
                + ("，**判过期/写者停更，未折回 KB**" if kg_fb.get("stale") else "")
                + f"） — {kg_fb.get('note', '') or kg_fb.get('insights', '')}\n",
            ]
            lines += [
                f"\n## ⑦ 滚动窗口短期变化监测（窗口 {rolling.get('window_len', 10)} 期）\n",
            ]
            if rolling.get("ok"):
                lw = report["steps"]["rolling_window"]
                lines.append(
                    f"- 最新窗口末期间: **{lw.get('end_period')}**, "
                    f"窗口长度 {lw.get('window_len')} 期"
                )
                lines.append(
                    f"- 本窗口预警信号: **{lw.get('total_warnings')}** 条, "
                    f"综合预警: {'是 ⚠️' if lw.get('composite_alert') else '否'}"
                )
                if lw.get("signals"):
                    for s in lw["signals"]:
                        lines.append(f"  - ⚠️ {s}")
                else:
                    lines.append("  - 无显著短期变化（基线持平主导，监测无异常）")
                lines.append(
                    f"- 历史滑动窗口 {lw.get('total_windows')} 个, "
                    f"触发综合预警 {lw.get('alert_windows')} 个（阈值门控，供趋势参考）"
                )
            else:
                lines.append(f"- 监测未运行: {rolling.get('note', '')}")
            lines.append("")
            lines.append(
                "\n> 说明：本模块每轮系统记录并沉淀证据；三类复盘产物（特征策略逻辑 / 超参数 / 学习率）"
                "与知识图谱致用结论，均经复盘→科研桥导出为科研候选假设，由科研四重门独立复核。"
                "策略/超参仅当同时通过 FDR 多重比较校正与置换零分布第四道门才晋升，在 基线持平主导下"
                "未通过即诚实留白，绝不注入伪信号。"
            )
            out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            _log(f"[复盘] 摘要写入失败: {e}", "warning")


# ── 独立运行入口（供测试 / 手动触发）──
def run_once(cfg: dict | None = None):
    return ContinuousReviewEngine().orchestrate(cfg or {})


if __name__ == "__main__":
    import pprint

    pprint.pprint(run_once())
