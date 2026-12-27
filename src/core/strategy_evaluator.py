#!/usr/bin/env python3
"""
策略评估和回测系统 V10.1
用于评估不同推理策略的效果，测试"换一种策略又会怎么样"

修复记录 (2026-04-21):
  - BUG#1: predict() 无参调用 → 必须传 features 数组 (TypeError)
  - BUG#2: 时间穿越 → 每期用截止到该期之前的数据特征做预测
  - BUG#3: except Exception: pass → 添加详细日志，不再静默吞没异常
"""
import copy
import hashlib
import json
import logging
import os
import random as _random
import time
from collections import OrderedDict
from datetime import timedelta
from typing import Any

import numpy as np
import pandas as pd

from src.core.config import DATA_DIR, MODELS_DIR
from src.core.data.collector import PL5DataCollector
from src.core.evaluation import proper_scoring_gate as _psg
from src.core.evaluation import regime_policy as _regime
from src.core.features.contract import prepare_training_frame
from src.core.features.engineer import FeatureEngineer
from src.core.models.enhanced_predictor import EnhancedPL5Predictor
from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.time_utils import now_utc8

logger = logging.getLogger("PL5.src.core.strategy_evaluator")

_STRATEGY_HISTORY_PATH = MODELS_DIR / "strategy_evaluation_history.json"

# 位置名称（与 EnhancedPL5Predictor.POSITIONS 一致）
POSITION_NAMES = ["wan", "qian", "bai", "shi", "ge"]
# 排除列（非特征列）
NON_FEATURE_COLS = [
    "period",
    "date",
    "full_number",
    "parse_line",
    "wan",
    "qian",
    "bai",
    "shi",
    "ge",
]

# ---------------------------------------------------------------------------
# 【2026-10-27 U5】前缀特征行缓存 —— 模块级（跨 StrategyEvaluator 实例共享）
# ---------------------------------------------------------------------------
# 为什么提到模块级：每个调度任务都 new 一个 StrategyEvaluator（如
# auto_scheduler_v8 的 17 个策略评估任务），实例级 dict 每任务清零 ⇒ 同一
# (数据指纹, target_idx) 在同一周期内被不同任务各抽一次。实测单周期
# extract_all_features 208 次调用 / 仅 38 个唯一指纹（重复率 81.7%，最大重复 11 次）。
# 键已含数据指纹（行数+末期期号+末行号码），数据一变自动失效 ⇒ 跨任务复用安全。
# ⛔ 绝不复用「全量特征矩阵的第 i 行」：extract_all_features 无前缀不变性
#    （见 _get_prefix_feature_row 文档），复用即前视偏差。
_PREFIX_ROW_CACHE: dict[tuple, tuple] = {}


def reset_prefix_row_cache() -> None:
    """清空模块级前缀行缓存（测试隔离 / 运维手动失效用）。"""
    _PREFIX_ROW_CACHE.clear()


# ---------------------------------------------------------------------------
# 【2026-10-27 U6 = ③b】重训结果缓存
# ---------------------------------------------------------------------------
# 为什么可以缓存（实测，不是推断）：
#   * `_fit_heldout_predictor` 里 `self.predictor = EnhancedPL5Predictor(...)` 每次
#     都新建对象，但同一个训练集会被不同任务反复重训 —— 实测单周期 **17 次**重训
#     只覆盖 **5 个**窗口 N∈{7725,7730,7735,7740,7745}，每次约 820s。
#   * 最大**复用距离 = 3**（12 次复用里 8 次是相邻成对），故 4 条 LRU 即可全覆盖。
#   * `fit()` 本身对 (df_features, feature_cols, config) **是确定性的**，前提是全局
#     RNG 已播种 —— `.tmp/probe_fit_determinism.py` 实测：不播种两次 fit 的 top_k
#     不同；前置 `np.random.seed()+random.seed()` 后两次 fit 的 top_k **逐位相同**。
#     所以本缓存配套在 fit 前后播种/还原 RNG，命中即**逐位等价**，不是"去噪近似"。
#   * 快照体积实测 ≈12 MB/份（deepcopy 0.19s vs 重训 820s），4 份 ≈49 MB。
#   * ⛔ 快照必须在 **fit 之后、任何 predict 之前** 取：`predict()` 会经
#     `_get_dynamic_weights` 真实改写 `self.weights`（实测 stacking .2857→.2523）
#     并生成 `_prev_weights`，把"用过"的对象存进缓存等于把漂移固化。
_RETRAIN_CACHE: "OrderedDict[tuple, dict]" = OrderedDict()
_RETRAIN_CACHE_MAX = 4
_RETRAIN_CACHE_STATS: dict[str, float] = {
    "hits": 0,
    "misses": 0,
    "evictions": 0,
    "fit_calls": 0,
    "fit_seconds": 0.0,
    "saved_seconds": 0.0,
}
_FIT_SEED = 20261027
_RETRAIN_CACHE_MIN_AVAIL_MB = 400.0


def reset_retrain_cache() -> None:
    """清空重训缓存与统计（测试隔离 / 运维手动失效用）。"""
    _RETRAIN_CACHE.clear()
    for _k in _RETRAIN_CACHE_STATS:
        _RETRAIN_CACHE_STATS[_k] = 0.0


def _retrain_cache_enabled() -> bool:
    """开关 + 内存护栏。`PL5_RETRAIN_CACHE=0` 可整体关闭（回滚口径）。"""
    if os.environ.get("PL5_RETRAIN_CACHE", "1").strip() in {"0", "false", "False", "off"}:
        return False
    try:
        import psutil  # 可选依赖：不可用时跳过内存护栏，不阻塞主流程

        avail = psutil.virtual_memory().available / 1048576.0
        if avail < _RETRAIN_CACHE_MIN_AVAIL_MB:
            logger.warning(
                f"[重训缓存] 可用内存 {avail:.0f}MB < {_RETRAIN_CACHE_MIN_AVAIL_MB:.0f}MB，本周期禁用缓存"
            )
            return False
    except Exception:  # 边界统一捕获（psutil 缺失 / 平台异常 → 不设护栏）
        pass
    return True


def _stable_digest(obj: Any, n: int = 16) -> str:
    """稳定摘要：用于把「配置/列名」映射成可比较的短串。"""
    try:
        raw = json.dumps(obj, sort_keys=True, default=str, ensure_ascii=False)
    except Exception:  # 边界统一捕获（不可序列化对象退化用 repr）
        raw = repr(obj)
    # usedforsecurity=False：仅用于缓存键/配置摘要，非安全用途（消除 Bandit B324 HIGH）
    return hashlib.md5(raw.encode("utf-8"), usedforsecurity=False).hexdigest()[:n]


def _config_digest(model_config: Any) -> str:
    """model_config 的稳定摘要（ModelConfig 无 to_dict，取内部 dict）。"""
    for attr in ("_data", "raw", "data"):
        d = getattr(model_config, attr, None)
        if isinstance(d, dict):
            return _stable_digest(d)
    return _stable_digest(repr(model_config))


class StrategyEvaluator:
    """策略评估器 - 用于评估和比较不同推理策略的效果"""

    def __init__(self):
        self.predictor = EnhancedPL5Predictor()
        self.collector = PL5DataCollector()
        self.engineer = FeatureEngineer()
        self.evaluation_history = self._load_history()
        self.feature_config = self._load_feature_config()
        self.prediction_feature_cols = []
        self._features_aligned = False
        # 【2026-09-02 P0′】前缀特征行记忆化缓存（详见 _get_prefix_feature_row 文档）
        # 【2026-10-27 U5】改为绑定模块级 dict ⇒ 跨实例/跨任务复用；实例赋值仍可
        # 覆盖（测试可 `obj._prefix_row_cache = {}` 独立隔离，不影响其他实例）。
        self._prefix_row_cache = _PREFIX_ROW_CACHE
        self._prefix_cache_stats = {"hits": 0, "misses": 0}

    def _load_history(self) -> list[dict]:
        """加载策略评估历史"""
        try:
            if _STRATEGY_HISTORY_PATH.exists():
                with open(_STRATEGY_HISTORY_PATH, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"加载策略评估历史失败: {e}")
        return []

    def _load_feature_config(self) -> dict[str, Any]:
        """【V10.4修复】加载与训练一致的最佳特征配置

        优先从 models/best_feature_config.json 读取，不存在则使用默认全量特征。
        """
        default_config = {"select_top": None, "feature_selection_method": "rfe"}
        config_paths = [
            MODELS_DIR / "best_feature_config.json",
            DATA_DIR.parent / "logs" / "best_feature_config.json",
        ]
        for config_path in config_paths:
            try:
                if config_path.exists():
                    with open(config_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    best_config = data.get("best_config", data)
                    if best_config and "select_top" in best_config:
                        logger.info(
                            f"[StrategyEvaluator] 加载特征配置: {best_config} (from {config_path})"
                        )
                        return {
                            "select_top": best_config.get("select_top"),
                            "feature_selection_method": best_config.get(
                                "feature_selection_method", "rfe"
                            ),
                        }
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"加载特征配置失败 {config_path}: {e}")
        logger.info(f"[StrategyEvaluator] 使用默认特征配置: {default_config}")
        return default_config

    def _fit_heldout_predictor(
        self,
        df_train: pd.DataFrame,
        precomputed_features: pd.DataFrame | None = None,
        feature_cols: list[str] | None = None,
    ) -> bool:
        """【R2修复 · 杜绝模型侧泄漏】用「严格早于测试窗口」的历史数据重训练评估模型，
        替代原先 load_models() 加载的「已在全量数据(含测试期)上训练」的全局生产模型。

        原问题：evaluate_strategy 仅加载一个全局模型（其训练已见过测试期标签），
        再对测试期做 walk-forward → 测的是模型「自己训练过的期」，
        得到 top1=0.40（≈4× i.i.d. 机会基线 0.10）的虚构命中率，
        毒化 evaluation_feedback.json → feedback/self-learning 校准失真。

        修复：评估前用 df_train（= 截止测试窗口之前的数据）重训练，
        模型从未见过任何测试期 → 命中率才是真实泛化能力（≈机会值）。
        - 仅在重训练异常时退回 load_models()（保持原行为、无回归）。
        - fit() 仅内存训练，不落盘，绝不会覆盖生产模型文件。
        - parallel=False 内存安全。
        """
        try:
            if len(df_train) < 100:
                logger.warning(f"[R2] 重训练数据不足 ({len(df_train)} 行)，退回全局模型")
                return self.predictor.load_models()

            # 【2026-09-02 P0修复 · 移除特征侧泄漏】
            # 原「复用主流程预计算特征的前 len(df_train) 行」分支（2026-08-26 去冗余）已实测不成立：
            # extract_all_features **不具备前缀不变性** —— 第 i 行特征依赖其之后的数据。
            # 实测（scripts/research/test_prefix_invariance.py，只读、禁写 pkl）：
            #   k=260 → 108/1695 列不一致，max_abs_diff=2.57e+01
            #   k=290 → 109/1695 列不一致，max_abs_diff=2.58e+01
            #   k=320(=N) → 0 列不一致（验法自洽）
            # 不一致族：*_fft_imag_*/ *_fft_real_*（FFT 对整段序列变换）、*_markov_entropy（全局转移矩阵）。
            # 复用全量特征矩阵前 n 行 = 用未来信息训练评估模型 → 回测命中率虚高、策略选择失真。
            # 现改为对 df_train 单独做一次全量特征工程（代价约 28s/窗口 × 5 窗口 ≈ 2.3min，可接受）。
            if precomputed_features is not None:
                logger.info(
                    "[P0-无泄漏] 收到 precomputed_features 但已禁用复用（避免前视偏差），"
                    "改为按 df_train 单独抽取特征"
                )

            # 仅取列名建立特征契约（读旧模型 feature_cols，只读副作用，随后被新模型替换）
            use_contract = self._ensure_prediction_features()

            from src.core.config import get_model_config

            mc = get_model_config()
            # 【U6】键必须在**特征抽取之前**算出来 —— 命中时连那次全量特征工程
            # （实测 ~28s/窗口，且是 1694 列整矩阵）一起省掉，不只是省 fit。
            cache_key = self._retrain_cache_key(df_train, use_contract, mc)
            cached = self._retrain_cache_lookup(cache_key)
            if cached is not None:
                self.predictor = cached["predictor"]
                self._eval_feature_cols = list(cached["feature_cols"])
                logger.info(
                    f"[重训缓存] 命中 N={cache_key[0]} 末期={cache_key[1]} "
                    f"(母本训练耗时 {cached['fit_seconds']:.0f}s, 复用第 {cached['reuse']} 次) "
                    f"-- 跳过特征抽取 + 重训"
                )
                logger.info(f"[心跳] 评估重训练完成(缓存), is_trained={self.predictor.is_trained}")
                return self.predictor.is_trained

            if use_contract:
                _tf = prepare_training_frame(
                    df_train,
                    self.engineer,
                    select_top=None,
                    feature_selection_method="rfe",
                    use_contract=True,
                    aligner=self._align_features_to_model,
                    feature_cols_resolver=lambda _f: list(self.prediction_feature_cols),
                    log_prefix="[R2 重训练] ",
                )
            else:
                _tf = prepare_training_frame(
                    df_train,
                    self.engineer,
                    select_top=self.feature_config.get("select_top"),
                    feature_selection_method=self.feature_config.get(
                        "feature_selection_method", "rfe"
                    ),
                    log_prefix="[R2 重训练] ",
                )
            df_features, feature_cols = _tf.frame, _tf.feature_cols

            # fit 需要位置目标列（wan/qian/...）；确保特征矩阵保留它们
            for p in POSITION_NAMES:
                if p not in df_features.columns and p in df_train.columns:
                    df_features[p] = df_train[p].values

            if df_features.empty or len(feature_cols) == 0:
                logger.warning("[R2] 重训练特征为空，退回全局模型")
                return self.predictor.load_models()

            self.predictor = EnhancedPL5Predictor(model_config=mc)
            # parallel=False 内存安全；incremental=False 完整重训练
            logger.info(
                f"[心跳] 评估重训练开始: 用 {len(df_features)} 期(严格早于测试窗口) "
                f"重训评估模型, 特征 {len(feature_cols)} 维"
            )
            # 【U6】确定性播种：fit 内部存在未播种的全局 RNG（advanced_sequence.py:215
            # HMM 转移矩阵初始化等）。实测未播种时两次同数据 fit 的 top_k 不同；
            # 播种后逐位相同 ⇒ 缓存命中与真实重训**逐位等价**。
            # ⛔ 必须 try/finally 还原：predict() 里有采样/置换检验依赖全局 RNG 的熵。
            np_state = np.random.get_state()
            py_state = _random.getstate()
            fit_started = time.perf_counter()
            try:
                np.random.seed(_FIT_SEED)
                _random.seed(_FIT_SEED)
                self.predictor.fit(df_features, feature_cols, parallel=False, incremental=False)
            finally:
                np.random.set_state(np_state)
                _random.setstate(py_state)
            fit_seconds = time.perf_counter() - fit_started
            logger.info(
                f"[心跳] 评估重训练完成, is_trained={self.predictor.is_trained}, 耗时 {fit_seconds:.0f}s"
            )
            self._eval_feature_cols = feature_cols
            self._retrain_cache_store(cache_key, self.predictor, feature_cols, fit_seconds)
            logger.info(
                f"[R2] 已用 {len(df_features)} 期(严格早于测试窗口)重训练评估模型，"
                f"特征 {len(feature_cols)} 维，is_trained={self.predictor.is_trained}"
            )
            return self.predictor.is_trained
        except Exception as e:
            logger.exception(f"[R2] 重训练失败，退回全局模型: {e}")
            try:
                return self.predictor.load_models()
            except Exception:  # 边界统一捕获全部异常（兜底）
                return False

    # ------------------------------------------------------------------
    # 【U6】重训结果缓存：键 / 取 / 存
    # ------------------------------------------------------------------
    def _retrain_cache_key(
        self, df_train: pd.DataFrame, use_contract: bool, model_config: Any
    ) -> tuple:
        """缓存键 = (训练数据指纹, 特征口径, 模型配置)。

        训练数据指纹取 `(行数, 末行期号, 末行号码)`，与 U5 的前缀键同构：
        同一窗口在不同任务里 df_train 逐位相同 ⇒ 同 key；数据一变（增期/订正）
        ⇒ 键自动失效。进程内缓存，不跨进程，故无需再纳入 FE 代码版本。
        """
        n_rows = len(df_train)
        try:
            tail = str(df_train["period"].iloc[-1]) if "period" in df_train.columns else ""
        except Exception:  # 边界统一捕获全部异常（兜底）
            tail = ""
        digits: list = []
        for pos in POSITION_NAMES:
            if pos in df_train.columns:
                try:
                    digits.append(int(df_train[pos].iloc[-1]))
                except Exception:  # 边界统一捕获（单列异常不废整条指纹）
                    digits.append(None)
        if use_contract:
            selector: tuple = ("contract", _stable_digest(list(self.prediction_feature_cols)))
        else:
            cfg = getattr(self, "feature_config", None) or {}
            selector = ("cfg", cfg.get("select_top"), cfg.get("feature_selection_method", "rfe"))
        return (n_rows, tail, tuple(digits), selector, _config_digest(model_config))

    def _retrain_cache_lookup(self, key: tuple) -> dict | None:
        """命中则返回一份**新的深拷贝**；母本永不出场。

        ⛔ 不能把母本直接交给调用方：`predict()` 会经 `_get_dynamic_weights`
        真实改写 `weights` 并生成 `_prev_weights`，母本一旦被用过，后续"命中"
        拿到的就是漂移后的权重 —— 这正是 ③b 之前被判高风险的根因。
        """
        if not _retrain_cache_enabled():
            return None
        entry = _RETRAIN_CACHE.get(key)
        if entry is None:
            _RETRAIN_CACHE_STATS["misses"] += 1
            return None
        _RETRAIN_CACHE.move_to_end(key)
        entry["reuse"] = int(entry.get("reuse", 0)) + 1
        _RETRAIN_CACHE_STATS["hits"] += 1
        _RETRAIN_CACHE_STATS["saved_seconds"] += float(entry.get("fit_seconds", 0.0))
        restored = copy.deepcopy(entry["snapshot"])
        # 双重置：快照取于 fit 之后、predict 之前，本不该有 _prev_weights；
        # 显式清一次是防御（若将来 fit 内部引入该属性，也不会污染命中者）。
        if hasattr(restored, "_prev_weights"):
            del restored._prev_weights
        return {
            "predictor": restored,
            "feature_cols": list(entry["feature_cols"]),
            "fit_seconds": float(entry.get("fit_seconds", 0.0)),
            "reuse": entry["reuse"],
        }

    def _retrain_cache_store(
        self, key: tuple, predictor: Any, feature_cols: list, fit_seconds: float
    ) -> None:
        """存入快照。必须在 fit 之后、任何 predict 之前调用。"""
        if not _retrain_cache_enabled():
            return
        try:
            snapshot = copy.deepcopy(predictor)
        except Exception as e:  # 边界统一捕获（快照失败不影响本次训练结果）
            logger.warning(f"[重训缓存] 快照失败（本次不缓存）: {e}")
            return
        if hasattr(snapshot, "_prev_weights"):
            del snapshot._prev_weights
        _RETRAIN_CACHE[key] = {
            "snapshot": snapshot,
            "feature_cols": list(feature_cols),
            "fit_seconds": float(fit_seconds),
            "weights_digest": _stable_digest(
                {k: round(float(v), 12) for k, v in getattr(snapshot, "weights", {}).items()}
            ),
            "reuse": 0,
        }
        _RETRAIN_CACHE_STATS["fit_calls"] += 1
        _RETRAIN_CACHE_STATS["fit_seconds"] += float(fit_seconds)
        while len(_RETRAIN_CACHE) > _RETRAIN_CACHE_MAX:
            _RETRAIN_CACHE.popitem(last=False)
            _RETRAIN_CACHE_STATS["evictions"] += 1
        logger.info(
            f"[重训缓存] 已存快照 {len(_RETRAIN_CACHE)}/{_RETRAIN_CACHE_MAX} 条"
            f"（本次训练 {fit_seconds:.0f}s，weights={_RETRAIN_CACHE[key]['weights_digest']}）"
        )

    def _ensure_prediction_features(self) -> bool:
        """【V10.6特征契约】确保预测时使用训练时的特征列

        特征契约原则：
        - 训练时：做特征选择（RFE等），选出最佳特征，保存特征列列表
        - 预测时：不做特征选择（select_top=None），直接生成全部特征，再按训练时的特征列筛选

        Returns:
            是否成功加载特征列
        """
        if self._features_aligned and len(self.prediction_feature_cols) > 0:
            return True

        try:
            if not self.predictor.is_trained:
                if not self.predictor.load_models():
                    logger.warning("[StrategyEvaluator] 模型加载失败，无法使用特征契约")
                    return False

            if hasattr(self.predictor, "feature_cols") and len(self.predictor.feature_cols) > 0:
                self.prediction_feature_cols = list(self.predictor.feature_cols)
                self._features_aligned = True
                logger.info(
                    f"[StrategyEvaluator] 特征契约已建立：使用训练时的 {len(self.prediction_feature_cols)} 个特征列"
                )
                return True
            else:
                logger.warning("[StrategyEvaluator] 模型中未找到 feature_cols，无法使用特征契约")
                return False
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[StrategyEvaluator] 建立特征契约失败: {e}")
            return False

    def _align_features_to_model(self, df_features: pd.DataFrame) -> pd.DataFrame:
        """【V10.6特征契约】将特征DataFrame对齐到训练时的特征列

        Args:
            df_features: 原始特征DataFrame

        Returns:
            对齐后的特征DataFrame（缺失的列用0填充）
        """
        if not self._features_aligned or len(self.prediction_feature_cols) == 0:
            return df_features

        expected_cols = self.prediction_feature_cols
        available_count = sum(1 for col in expected_cols if col in df_features.columns)
        missing_count = len(expected_cols) - available_count

        if missing_count == 0:
            logger.debug(f"[特征对齐] 全部 {len(expected_cols)} 个特征列已存在，顺序调整")
        else:
            logger.info(
                f"[特征对齐] 可用 {available_count}/{len(expected_cols)} 个特征列，"
                f"缺失 {missing_count} 个（将用0填充）"
            )

        aligned_df = pd.DataFrame(index=df_features.index)
        for col in expected_cols:
            if col in df_features.columns:
                aligned_df[col] = df_features[col].values
            else:
                aligned_df[col] = 0.0

        base_cols = [
            c
            for c in [
                "period",
                "date",
                "full_number",
                "parse_line",
                "wan",
                "qian",
                "bai",
                "shi",
                "ge",
            ]
            if c in df_features.columns
        ]
        for col in base_cols:
            aligned_df[col] = df_features[col].values

        return aligned_df

    # ------------------------------------------------------------------
    # 【2026-09-02 P0′修复 + 提速】前缀特征行记忆化
    # ------------------------------------------------------------------
    _PREFIX_CACHE_MAX = 512
    # 【U5·2026-10-27】类属性兜底：`__new__` / 反序列化 / 单测桩实例不走 `__init__`，
    # 也从类上拿到同一份模块级缓存（否则这些路径会 AttributeError）。
    _prefix_row_cache = _PREFIX_ROW_CACHE

    def _prefix_cache_key(self, df_raw: pd.DataFrame, target_idx: int) -> tuple:
        """缓存键 = (数据指纹, target_idx, 抽取口径签名)。

        数据指纹取 (行数, 最后一期期号, 末行 5 位号码)：
        * 同一次 evaluate_all_strategies 内 df_raw 不变；
        * 跨步骤/跨周期数据增长时行数或期号变化，键自然失效，不会串用旧周期特征；
        * 末行号码并入指纹，额外覆盖「同一期号被订正重写」这种行数不变的场景。

        抽取口径签名取 (select_top, feature_selection_method)：缓存自 2026-10-27 起
        是**模块级**（跨实例共享），不同实例若加载到不同 feature_config，即使数据
        指纹相同也不能串用结果。

        注意：key[:3] 即「数据版本」，_evict_prefix_cache 依赖该约定做版本淘汰。
        """
        try:
            tail = str(df_raw["period"].iloc[-1]) if "period" in df_raw.columns else ""
        except Exception:  # 边界统一捕获全部异常（兜底）
            tail = ""
        # 末行号码（缺失/非数值位置记 None，保持指纹尽量有效）
        digits_parts: list = []
        for _pos in POSITION_NAMES:
            if _pos in df_raw.columns:
                try:
                    digits_parts.append(int(df_raw[_pos].iloc[-1]))
                except Exception:  # 边界统一捕获（单列异常不废整条指纹）
                    digits_parts.append(None)
        digits = tuple(digits_parts)
        return (len(df_raw), tail, digits, int(target_idx), self._prefix_selector_sig())

    def _prefix_selector_sig(self) -> tuple:
        """前缀抽取口径签名 —— 决定 extract_all_features 的入参。

        __init__ 中一次性加载，实例生命周期内不变 ⇒ 不会造成缓存抖动。
        """
        cfg = getattr(self, "feature_config", None) or {}
        try:
            return (cfg.get("select_top"), cfg.get("feature_selection_method", "rfe"))
        except Exception:  # 边界统一捕获（配置异常时退化为默认口径）
            return (None, "rfe")

    def _evict_prefix_cache(self, incoming_key: tuple) -> None:
        """模块级缓存满载时的淘汰。

        ⛔ 不用「一次性全清」：缓存已提升为模块级（跨任务共享），一次 `.clear()`
        会把整个周期的去重收益归零。两段式淘汰：
        1. 先淘汰「非当前数据版本」的条目 —— 数据一变，旧版本的**全部** target_idx
           都已失效，腾出的正是最没用的空间；
        2. 仍满载才按插入顺序淘汰最早的四分之一（dict 保序，近似 FIFO）。
        """
        cache = self._prefix_row_cache
        version = incoming_key[:3]
        for k in list(cache):
            if not (isinstance(k, tuple) and len(k) >= 3) or k[:3] != version:
                cache.pop(k, None)
        if len(cache) >= self._PREFIX_CACHE_MAX:
            for k in list(cache)[: max(1, len(cache) // 4)]:
                cache.pop(k, None)

    def _get_prefix_feature_row(self, df_raw: pd.DataFrame, target_idx: int):
        """取「严格早于 target_idx」的特征行，并对同一前缀做去重缓存。

        为什么安全（与已被实测否决的复用方案的本质区别）
        ------------------------------------------------
        * 缓存的是 **对前缀 df_raw.iloc[:target_idx] 单独抽取** 的结果，与逐次调用
          `extract_all_features(df_raw.iloc[:target_idx]).iloc[-1]` **逐位等价**，
          没有任何近似、没有跨行借用；
        * 只做「同一前缀的重复计算去重」——同一批前缀原本被 5 个位置 / 6 个策略 /
          两个阶段反复抽取（5×W + 6×W 次），去重后只剩 W 次；
        * 【2026-10-27 U5】缓存位从「实例级」提升为**模块级**：每个调度任务都 new
          一个 StrategyEvaluator，实例级 dict 每任务清零 ⇒ 同周期内同一指纹被
          不同任务各抽一次（实测 208 次调用 / 38 唯一指纹）。键含数据指纹，跨任务
          同数据同 key，数据一变自动失效。因此**返回的是副本**
          （`row.copy()` + `list(feature_cols)`）——调用方就地修改不再可能污染
          其他任务读到的缓存；
        * ⛔ **绝不复用「全量特征矩阵的第 i 行」**：该做法 2026-09-02 已被
          `scripts/research/test_prefix_invariance.py` 实测不成立 —— extract_all_features
          **不具备前缀不变性**（`*_fft_imag_*`/`*_fft_real_*`/`*_markov_entropy`
          依赖未来数据，k=260 → 108/1695 列不一致，max_abs_diff≈2.57e+01），
          复用即引入前视偏差。禁止复活该方案。

        Returns:
            (row, feature_cols)；抽取失败或数据不足时返回 (None, None)
        """
        key = self._prefix_cache_key(df_raw, target_idx)
        cached = self._prefix_row_cache.get(key)
        if cached is not None:
            self._prefix_cache_stats["hits"] += 1
            return (cached[0].copy(), list(cached[1]))

        df_train = df_raw.iloc[:target_idx]
        if len(df_train) < 50:
            return (None, None)

        self._prefix_cache_stats["misses"] += 1
        try:
            use_contract = self._ensure_prediction_features()
            if use_contract:
                _tf = prepare_training_frame(
                    df_train,
                    self.engineer,
                    select_top=None,
                    feature_selection_method="rfe",
                    use_contract=True,
                    aligner=self._align_features_to_model,
                    feature_cols_resolver=lambda _f: list(self.prediction_feature_cols),
                    log_prefix="[前缀特征] ",
                )
            else:
                _tf = prepare_training_frame(
                    df_train,
                    self.engineer,
                    select_top=self.feature_config.get("select_top"),
                    feature_selection_method=self.feature_config.get(
                        "feature_selection_method", "rfe"
                    ),
                    log_prefix="[前缀特征] ",
                )
            df_features, feature_cols = _tf.frame, _tf.feature_cols

            if df_features is None or len(df_features) == 0:
                return (None, None)

            row = df_features.iloc[-1]
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[前缀特征] target_idx={target_idx} 抽取失败: {e}")
            return (None, None)

        if len(self._prefix_row_cache) >= self._PREFIX_CACHE_MAX:
            self._evict_prefix_cache(key)
        self._prefix_row_cache[key] = (row, feature_cols)
        stored = self._prefix_row_cache[key]
        return (stored[0].copy(), list(stored[1]))

    def _save_history(self):
        """保存策略评估历史（原子写 + fsync，崩溃后不丢）"""
        try:
            atomic_write_json(_STRATEGY_HISTORY_PATH, self.evaluation_history)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"保存策略评估历史失败: {e}")

    def save_evaluation_feedback(
        self, best_strategy_name: str, best_result: dict, overall: dict
    ) -> None:
        """持久化评估反馈（最佳策略 + 命中率），供下一周期训练消费，闭合『评估→学习』环。

        落地文件: models/evaluation_feedback.json
        内容: 最佳策略名、其 feature_selection/ensemble_method/model_weights、Top-1/3/5/8 命中率、时间戳。
        """
        try:
            cfg = (best_result or {}).get("strategy_config", {})
            p = MODELS_DIR / "evaluation_feedback.json"
            # 【2026-12-20】HOLD 且未评估到在任策略时 details 为空：沿用既有权重，
            # 绝不把 None 覆盖写回生产反馈（否则等于静默清空生效权重）。
            if not cfg and p.exists():
                try:
                    prev = json.loads(p.read_text(encoding="utf-8"))
                    cfg = {
                        "feature_selection": prev.get("feature_selection"),
                        "ensemble_method": prev.get("ensemble_method"),
                        "model_weights": prev.get("model_weights"),
                    }
                except Exception:  # 边界统一捕获：旧反馈不可读 → 不沿用，保持原行为
                    cfg = {}
            payload = {
                "best_strategy_name": best_strategy_name,
                "feature_selection": cfg.get("feature_selection"),
                "ensemble_method": cfg.get("ensemble_method"),
                "model_weights": cfg.get("model_weights"),
                "top1_accuracy": overall.get("top1_accuracy"),
                "top3_accuracy": overall.get("top3_accuracy"),
                "top5_accuracy": overall.get("top5_accuracy"),
                "top8_accuracy": overall.get("top8_accuracy"),
                # 【2026-12-20】恰当评分留痕：ΔNLL（越小越好，0=均匀基线）与裁决，
                # 供 learning_history / 学习契约 / 健康聚合读取，替代纯 top8 口径。
                "delta_nll": overall.get("delta_nll"),
                "logloss": overall.get("logloss"),
                "proper_scoring": overall.get("proper_scoring"),
                "selection_verdict": (overall.get("proper_scoring") or {}).get("verdict"),
                "timestamp": now_utc8().isoformat(),
            }
            atomic_write_json(p, payload)
            logger.info(
                f"[评估反馈] 已持久化最佳策略: {best_strategy_name} "
                f"(feature_selection={cfg.get('feature_selection')}, Top-3={overall.get('top3_accuracy')}) -> {p}"
            )
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[评估反馈] 保存失败: {e}")

    def define_strategies(self) -> dict[str, dict]:
        """定义不同的推理策略"""
        # 数据驱动权重（2026-08-19 修订）
        # 依据 data/archive/raw_model_scores.jsonl 实测逐模型 top-8 命中率(N=250 位置-期)：
        #   itransformer 0.84 / stacking 0.82 / mamba 0.78 / bsts 0.72 /
        #   hmm 0.74(机械均匀·零信息) / copula 0.62(倒置U·反信息)
        # 修复旧缺陷：旧定义缺失 mamba/itransformer → 应用策略时将其权重清零(丢弃最佳 DL 模型)。
        # hmm/copula 为零/反信息模型，任何策略均封顶 INFO_FLOOR，禁止主导权重。
        INFO_FLOOR = 0.08
        strategies = {
            "default": {
                "name": "默认策略",
                "description": "6 模型数据驱动默认权重（itransformer/stacking 主导）",
                "model_weights": {
                    "stacking": 0.28,
                    "hmm": INFO_FLOOR,
                    "copula": INFO_FLOOR,
                    "bsts": 0.14,
                    "mamba": 0.16,
                    "itransformer": 0.26,
                },
                "feature_selection": "all",
                "ensemble_method": "weighted_average",
            },
            "stacking_dominant": {
                "name": "Stacking主导策略",
                "description": "Stacking+itransformer 双主导",
                "model_weights": {
                    "stacking": 0.40,
                    "hmm": INFO_FLOOR,
                    "copula": INFO_FLOOR,
                    "bsts": 0.10,
                    "mamba": 0.12,
                    "itransformer": 0.22,
                },
                "feature_selection": "all",
                "ensemble_method": "weighted_average",
            },
            "hmm_dominant": {
                "name": "HMM抑制策略",
                "description": "HMM 实测零信息，封顶并转投 itransformer/stacking（原 hmm_dominant 据数据废弃）",
                "model_weights": {
                    "stacking": 0.34,
                    "hmm": INFO_FLOOR,
                    "copula": INFO_FLOOR,
                    "bsts": 0.12,
                    "mamba": 0.14,
                    "itransformer": 0.24,
                },
                "feature_selection": "all",
                "ensemble_method": "weighted_average",
            },
            "copula_dominant": {
                "name": "Copula抑制策略",
                "description": "Copula 实测反信息，封顶并转投 itransformer/stacking（原 copula_dominant 据数据废弃）",
                "model_weights": {
                    "stacking": 0.34,
                    "hmm": INFO_FLOOR,
                    "copula": INFO_FLOOR,
                    "bsts": 0.12,
                    "mamba": 0.14,
                    "itransformer": 0.24,
                },
                "feature_selection": "all",
                "ensemble_method": "weighted_average",
            },
            "rfe_features": {
                "name": "RFE特征选择策略",
                "description": "使用RFE选择的特征（权重同 default）",
                "model_weights": {
                    "stacking": 0.28,
                    "hmm": INFO_FLOOR,
                    "copula": INFO_FLOOR,
                    "bsts": 0.14,
                    "mamba": 0.16,
                    "itransformer": 0.26,
                },
                "feature_selection": "rfe",
                "ensemble_method": "weighted_average",
            },
            "voting_ensemble": {
                "name": "投票集成策略",
                "description": "投票集成（6 模型，hmm/copula 仍封顶）",
                "model_weights": {
                    "stacking": 0.24,
                    "hmm": INFO_FLOOR,
                    "copula": INFO_FLOOR,
                    "bsts": 0.18,
                    "mamba": 0.22,
                    "itransformer": 0.20,
                },
                "feature_selection": "all",
                "ensemble_method": "voting",
            },
        }
        return strategies

    @staticmethod
    def card_to_strategy(card: Any, baseline_name: str = "default") -> dict:
        """把 L1 候选卡的 ``direction``（模型权重偏置）映射为 define_strategies 体系内具名策略。

        SG-10 / O2：以 ``default`` 策略为基底，叠加卡 ``direction`` 偏置生成
        ``<knob>_biased_vN`` 新策略名；走 ``_apply_strategy_config()`` 即可在 held-out 窗口
        配对回测。

        约定（direction 的偏置来源）：
          - ``direction.model_weights`` / ``direction.weights`` 为权重偏置字典；
          - 否则若 ``direction`` 自身即 ``{model: delta}`` 形式，亦作为偏置使用。
        偏置先逐键叠加，裁剪为负、再归一（与 define_strategies 同口径）。

        Args:
            card: 候选卡（dict 或对象，需含 ``knob`` / ``direction``）。
            baseline_name: 基底策略名（仅作描述用途，权重恒取 default 口径常量）。

        Returns:
            dict：含 ``name`` / ``model_weights`` / ``feature_selection`` / ``ensemble_method``。
        """
        from src.core.self_learn_guidance.constants import (
            DEFAULT_MODEL_WEIGHTS,
            MODEL_KEY_ORDER,
        )

        base_mw = dict(DEFAULT_MODEL_WEIGHTS)
        knob = getattr(card, "knob", "K1")
        direction = getattr(card, "direction", {}) or {}
        if not isinstance(direction, dict):
            direction = {}
        new_mw = dict(base_mw)
        bias = (
            direction.get("model_weights")
            or direction.get("weights")
            or direction
        )
        if isinstance(bias, dict):
            for m in MODEL_KEY_ORDER:
                dv = bias.get(m)
                if isinstance(dv, (int, float)):
                    new_mw[m] = float(new_mw[m]) + float(dv)
        for m in MODEL_KEY_ORDER:
            new_mw[m] = max(0.0, new_mw[m])
        total = sum(new_mw.values())
        if total > 0:
            new_mw = {m: v / total for m, v in new_mw.items()}
        return {
            "name": f"{knob}_biased_v1",
            "description": f"方向卡驱动的有界偏置策略（基底 {baseline_name}）",
            "model_weights": new_mw,
            "feature_selection": direction.get("feature_selection", "all"),
            "ensemble_method": direction.get("ensemble_method", "weighted_average"),
        }

    def backtest_paired_diffs(
        self,
        cand_weights: dict,
        base_weights: dict,
        df_raw: "pd.DataFrame",
        feature_cols: list[str],
        test_window: int = 20,
    ) -> list[float]:
        """对候选/基线两组模型权重在 held-out 窗口做逐期配对回测，返回配对差值列表（T13）。

        每段（位置×期）输出 ``candidate_top8_hit - baseline_top8_hit``（∈ {-1,0,+1}）。
        复用 ``_fit_heldout_predictor`` + ``_get_prefix_feature_row`` 前缀记忆化路径（无前视，SG-06），
        经 ``predict(..., model_weights=...)`` 显式传参（不复用 _strategy_weights / 全量矩阵行）。

        Returns:
            list[float]：配对差值序列（样本量 n = 5 × test_window 量级）。
        """
        if df_raw is None or len(df_raw) < 120:
            return []
        n_total = len(df_raw)
        test_start = n_total - test_window
        if test_start < 100:
            return []
        try:
            if not self._fit_heldout_predictor(df_raw.iloc[:test_start]):
                return []
        except Exception as e:  # pragma: no cover - 防御性  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[配对回测] 评估模型拟合失败: {e}")
            return []

        # ── 【F1·2026-10-20 契约对齐】predict(model_weights=...) 只接受 6 元有序 list ──
        # 本函数及 guidance_bridge/oc_effect_data 的调用方传的是 {模型名: 权重} dict；
        # 直接下传会在 enhanced_predictor.py:4336 `np.asarray(dict, dtype=float)` 抛
        # TypeError → 五位置全部走 HIGH-4 回退(top_k=[0..7], p=0.1) → 两侧回退结果恒等
        # ⇒ 配对差恒 0 ⇒ 影子裁决被"静默伪造"成 BELOW_GATE（2026-10-20 首跑实测 200 条
        # [ERROR] 全部由此产生）。修法：按 MODEL_KEY_ORDER 规约为有序 list，
        # 不触碰预测主链(enhanced_predictor.py)。
        from src.core.self_learn_guidance.constants import (  # 局部导入(避免模块级循环依赖)
            MODEL_KEY_ORDER as _MODEL_KEY_ORDER,
        )

        def _as_ordered_list(w: Any) -> Any:
            if w is None:
                return None
            if isinstance(w, dict):
                return [float(w.get(m, 0.0)) for m in _MODEL_KEY_ORDER]
            return w

        base_w = _as_ordered_list(base_weights)
        cand_w = _as_ordered_list(cand_weights)

        diffs: list[float] = []
        self.last_backtest_fallback_hits = 0  # 供调用方判定"回退污染"(fail-closed 证据)
        for i in range(test_window):
            target = test_start + i
            try:
                last_row, cols = self._get_prefix_feature_row(df_raw, target)
                if last_row is None or cols is None:
                    continue
                feats: list[float] = []
                for col in cols:
                    v = last_row[col] if col in last_row.index else 0.0
                    try:
                        v = float(v)
                        feats.append(v if np.isfinite(v) else 0.0)
                    except (ValueError, TypeError):
                        feats.append(0.0)
                if not feats:
                    continue
                feats_arr = np.array(feats, dtype=np.float64)
                recent: dict[str, Any] = {}
                for pos in POSITION_NAMES:
                    if pos in df_raw.columns:
                        recent[pos] = (
                            df_raw[pos].values[-20:]
                            if len(df_raw) >= 20
                            else df_raw[pos].values
                        )
                base_pred = self.predictor.predict(
                    feats_arr, recent, top_k=8, use_rl=False,
                    use_uncertainty=False, model_weights=base_w,
                )
                cand_pred = self.predictor.predict(
                    feats_arr, recent, top_k=8, use_rl=False,
                    use_uncertainty=False, model_weights=cand_w,
                )
                for pos in POSITION_NAMES:
                    if pos in base_pred and pos in cand_pred:
                        # ── 【F1·fail-closed 哨兵】任一侧走 HIGH-4 均匀分布回退 ⇒ 该段差值无效 ──
                        if base_pred[pos].get("fallback") or cand_pred[pos].get("fallback"):
                            self.last_backtest_fallback_hits += 1
                        actual = int(df_raw.iloc[target][pos])
                        base_hit = (
                            1
                            if actual in ((base_pred[pos].get("top_k") or [])[:8])
                            else 0
                        )
                        cand_hit = (
                            1
                            if actual in ((cand_pred[pos].get("top_k") or [])[:8])
                            else 0
                        )
                        diffs.append(float(cand_hit - base_hit))
            except Exception as e:  # pragma: no cover - 单期失败跳过  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(f"[配对回测] target={target} 单期失败(跳过): {e}")
                continue
        if getattr(self, "last_backtest_fallback_hits", 0) > 0:
            # 回退污染必须可感知：静默返回恒 0 差值会让影子门把"无数据"读成"无信号"。
            logger.error(
                "[配对回测] 检测到 %d 段预测走 HIGH-4 均匀分布回退，配对差不可信 "
                "(调用方须按 invalid 处理，禁止计入门控语料)",
                self.last_backtest_fallback_hits,
            )
        return diffs

    def _build_feature_matrix(
        self, df_raw: pd.DataFrame, feature_cols: list[str], select_top: int | None = None
    ) -> pd.DataFrame:
        """
        对原始数据提取特征，返回包含特征列的 DataFrame。

        Args:
            df_raw: 原始处理后的数据（含 wan/qian/bai/shi/ge 等列）
            feature_cols: 特征列名列表
            select_top: 传给 extract_all_features 的 select_top，None 表示全量特征
        """
        use_contract = self._ensure_prediction_features()

        if use_contract:
            _tf = prepare_training_frame(
                df_raw,
                self.engineer,
                select_top=None,
                feature_selection_method="rfe",
                use_contract=True,
                aligner=self._align_features_to_model,
                log_prefix="[策略评估特征] ",
            )
        else:
            if select_top is None and self.feature_config is not None:
                select_top = self.feature_config.get("select_top")
            method = (self.feature_config or {}).get("feature_selection_method", "rfe")
            _tf = prepare_training_frame(
                df_raw,
                self.engineer,
                select_top=select_top,
                feature_selection_method=method,
                log_prefix="[策略评估特征] ",
            )
        return _tf.frame

    def evaluate_strategy(
        self,
        strategy_name: str,
        strategy: dict,
        df_raw: pd.DataFrame,
        feature_cols: list[str],
        test_window: int = 20,
        budget_minutes: float | None = None,
    ) -> dict:
        """
        评估单个策略的效果（逐期回测）。

        回测逻辑：
        - 取原始数据最后 test_window 期作为测试集
        - 对每一期 i：
            1. 用 df_raw[:n_train + i] 的数据（截止到该期之前）提取特征
            2. 取最后一行特征作为 predict() 的输入
            3. 将预测的 top_k 与该期实际开奖号码比对
        """
        logger.info(f"开始评估策略: {strategy_name}")

        try:
            # 测试数据在原始 df 的最后 test_window 行
            n_total = len(df_raw)
            test_start_idx = n_total - test_window

            if test_start_idx < 100:
                logger.warning(
                    f"测试窗口 {test_window} 过大（数据仅 {n_total} 行），缩小至可用范围"
                )
                test_start_idx = max(0, n_total - max(5, n_total - 100))
                test_window = n_total - test_start_idx

            # 【R2修复】用「严格早于测试窗口」的历史数据重训练评估模型（杜绝模型侧泄漏），
            # 替代原 load_models() 加载的全局模型（其训练已含测试期标签）。
            if not self._fit_heldout_predictor(df_raw.iloc[:test_start_idx]):
                logger.warning("评估模型准备失败（重训练与全局加载均失败）")
                return {
                    "strategy_name": strategy_name,
                    "success": False,
                    "error": "评估模型准备失败",
                }

            # 应用策略配置
            self._apply_strategy_config(strategy)

            # 回测策略效果
            results = {
                "strategy_name": strategy_name,
                "strategy_config": strategy,
                "positions": {},
                "overall": {},
            }

            total_top1_hits = 0
            total_top3_hits = 0
            total_top5_hits = 0
            total_top8_hits = 0
            # 【C-21 修复 2026-09-07】分母改为累加各位置实际 total_tests。
            # 旧式 total_tests = test_window * 5 假设每个位置都跑满 test_window 期；
            # 一旦某位置因样本不足/跳过而少跑，分母虚高 => 命中率被系统性低估。
            actual_total_tests = 0
            # 【2026-12-20】恰当评分累计（跨位置合并，语义同 _backtest_position）
            nll_n = 0
            nll_delta_sum = 0.0
            nll_delta_sq = 0.0

            # 【O-25 P2 D2·2026-09-28】深度回测硬时限：第二阶段此前只有"进门"预算
            # （remaining_time>10min），进入后无任何时限——评估异常放大时可无限侵占
            # 墙钟（20260821/20260830 两次断号的伴生因素：周期超 10h 被外部击杀于
            # final_prediction 之前）。每完成一个位置检查一次；超预算截断剩余位置，
            # 用已完成位置走完 overall 计算（分母 actual_total_tests 按实际数累计，
            # 截断不会虚高分母、不污染命中率）。budget_minutes=None 时行为不变。
            _pos_deadline = (
                now_utc8() + timedelta(minutes=float(budget_minutes))
                if budget_minutes is not None
                else None
            )

            for pos in POSITION_NAMES:
                pos_results = self._backtest_position(
                    pos, df_raw, test_start_idx, test_window, feature_cols
                )
                results["positions"][pos] = pos_results
                logger.info(
                    f"[心跳] 策略 {strategy_name} 位置 {pos} 回测完成 "
                    f"(top1={pos_results.get('top1_hits',0)}/{pos_results.get('total_tests',0)})"
                )

                total_top1_hits += pos_results["top1_hits"]
                total_top3_hits += pos_results["top3_hits"]
                total_top5_hits += pos_results["top5_hits"]
                total_top8_hits += pos_results["top8_hits"]
                actual_total_tests += int(pos_results.get("total_tests", 0) or 0)
                nll_n += int(pos_results.get("nll_n", 0) or 0)
                nll_delta_sum += float(pos_results.get("nll_delta_sum", 0.0) or 0.0)
                nll_delta_sq += float(pos_results.get("nll_delta_sq", 0.0) or 0.0)

                if _pos_deadline is not None and now_utc8() > _pos_deadline:
                    _done = POSITION_NAMES.index(pos) + 1
                    logger.warning(
                        f"[O-25 P2][熔断] 深度回测超预算({budget_minutes:.0f}min)，"
                        f"已完成 {[_p for _p in POSITION_NAMES[:_done]]}，截断剩余 "
                        f"{len(POSITION_NAMES) - _done} 个位置"
                    )
                    break

            # 计算总体指标（分母=各位置实际测试数之和；全为 0 时返回 0.0 不除零）
            total_tests = actual_total_tests
            _proper = _psg.summarize(nll_n, nll_delta_sum, nll_delta_sq)
            results["overall"] = {
                "top1_accuracy": total_top1_hits / total_tests if total_tests > 0 else 0,
                "top3_accuracy": total_top3_hits / total_tests if total_tests > 0 else 0,
                "top5_accuracy": total_top5_hits / total_tests if total_tests > 0 else 0,
                "top8_accuracy": total_top8_hits / total_tests if total_tests > 0 else 0,
                "total_tests": total_tests,
                "top1_hits": total_top1_hits,
                "top3_hits": total_top3_hits,
                "top5_hits": total_top5_hits,
                "top8_hits": total_top8_hits,
                "logloss": _proper.get("logloss"),
                "delta_nll": _proper.get("delta_nll"),
                "proper_scoring": _proper,
            }

            results["success"] = True
            results["timestamp"] = now_utc8().isoformat()

            logger.info(
                f"策略 {strategy_name} 评估完成: "
                f"Top-1={results['overall']['top1_accuracy']:.4f}, "
                f"Top-3={results['overall']['top3_accuracy']:.4f}, "
                f"Top-5={results['overall']['top5_accuracy']:.4f}, "
                f"Top-8={results['overall']['top8_accuracy']:.4f}"
            )

            return results

        except Exception as e:
            logger.exception(f"评估策略 {strategy_name} 失败: {e}")
            return {"strategy_name": strategy_name, "success": False, "error": str(e)}
        finally:
            # 【2026-11-08 B3 状态残留修复】held-out 预测器在策略评估间被缓存复用
            # （_fit_heldout_predictor 缓存命中时不重建），上个策略经
            # _apply_strategy_config 灌入的 _strategy_weights / ensemble_method 会
            # 残留到后续阶段（2026-11-08 首夜实证：02:31:09 佐证阶段 override
            # 用了默认组基线，与最终预测的学习组不一致）。评估结束（含异常路径）
            # 统一回落无覆盖态：下次评估由 _apply_strategy_config 显式重设，
            # 评估内语义不变；恢复动作留痕可审计（O-35 S-SWITCH 同源观测）。
            try:
                _p = self.predictor
                if _p is not None and getattr(_p, "_strategy_weights", None) is not None:
                    _p._strategy_weights = None
                    logger.info(
                        "[O-35][S-SWITCH] 策略评估结束 → held-out 策略权重回落无覆盖态"
                        "（防实例级残留跨阶段扩散）"
                    )
            except Exception as _rst_e:  # 恢复失败不影响评估结果返回
                logger.warning(f"[策略评估] held-out 权重恢复失败(非阻断): {_rst_e}")

    def _apply_strategy_config(self, strategy: dict):
        """应用策略配置到 held-out 预测器（回测时真正按策略权重区分各策略）。

        原实现为空壳(pass)，导致所有策略回测都用相同默认权重，命中率差异实为
        重训随机噪声——best_strategy 选择本身不可信。现把策略 model_weights
        真正写入 held-out 预测器，使回测反映策略真实效应，best_strategy 才有意义。
        """
        try:
            mw = (strategy or {}).get("model_weights")
            if mw and self.predictor is not None:
                # 【2026-08-22 修复】与生产侧 _apply_selected_strategy_to_predictor 对齐：
                # 原实现只应用 model_weights，导致回测中 voting/rfe 策略与 weighted_average
                # 无异、best_strategy 的集成/特征维度未真实检验（评估与生产不一致）。
                # 现同步应用 ensemble_method / feature_selection 三维度。
                self.predictor.apply_strategy_weights(
                    mw,
                    ensemble_method=(strategy or {}).get("ensemble_method"),
                    feature_selection=(strategy or {}).get("feature_selection"),
                )
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[应用策略配置] 失败(回退默认权重): {e}")

    def _backtest_position(
        self,
        position: str,
        df_raw: pd.DataFrame,
        test_start_idx: int,
        test_window: int,
        feature_cols: list[str],
    ) -> dict:
        """
        回测单个位置。

        对测试窗口中的每一期：
        1. 取 df_raw[0 : test_start_idx + i]（该期之前的所有数据）提取特征
        2. 用最后一行的特征向量调用 predictor.predict(features, ...)
        3. 比对预测 top_k 与 df_raw.iloc[test_start_idx + i][position]

        性能优化（2026-09-02 真实落地，修正历史空头承诺）：
        特征抽取结果只依赖 target_idx，与 position 无关。原先注释声称「类级别
        缓存特征矩阵」，实际从未实现 → 5 位置 × W 期 = 5W 次全量特征工程
        （约 28s/次，W=25 时单窗口 ≈ 58min，是深度策略优化阶段的主要耗时）。
        现经 `_get_prefix_feature_row()` 按 (数据指纹, target_idx) 记忆化：
        5 个位置 + 6 个策略 + 两个阶段共用同一批前缀 → 抽取次数 5W → W。
        缓存内容是「对前缀 df_raw.iloc[:target_idx] 单独抽取」的逐位等价结果，
        **不复用全量特征矩阵的行**（该做法已因无前缀不变性被实测否决，禁止复活）。
        """
        top1_hits = 0
        top3_hits = 0
        top5_hits = 0
        top8_hits = 0
        total_tests = 0
        predict_errors = 0
        # 【2026-12-20 打破死循环】同时累计恰当评分（ΔNLL）：top8_accuracy 的零假设
        # 期望恒为 8/10=0.80（组合恒等式），排序差异全是采样噪声；ΔNLL 才能真正区分
        # 「分布更接近真值」与「只是换了 8 个号码」。只存一阶/二阶和，不落逐样本数组。
        nll_n = 0
        nll_delta_sum = 0.0
        nll_delta_sq = 0.0

        for i in range(test_window):
            target_idx = test_start_idx + i
            # 截止到目标期之前的数据（不包含目标期本身，避免数据泄露）
            df_train = df_raw.iloc[:target_idx]

            if len(df_train) < 50:
                logger.debug(f"位置 {position} 第 {i} 期: 训练数据不足 ({len(df_train)} 行), 跳过")
                continue

            try:
                # 【2026-09-02 提速】前缀特征行记忆化：抽取结果只依赖 target_idx，
                # 与 position 无关 → 5 个位置共用同一批前缀，抽取次数 5×W → W。
                # 缓存内容是「对前缀单独抽取」的逐位等价结果，无前视偏差。
                last_row, feature_cols = self._get_prefix_feature_row(df_raw, target_idx)
                if last_row is None:
                    logger.debug(f"位置 {position} 第 {i} 期: 特征提取结果为空, 跳过")
                    continue
                # 提取纯特征列（使用对齐后的特征列）
                features_list = []
                for col in feature_cols:
                    if col in last_row.index:
                        val = last_row[col]
                    else:
                        val = 0.0
                    try:
                        val = float(val)
                        if np.isfinite(val):
                            features_list.append(val)
                        else:
                            features_list.append(0.0)
                    except (ValueError, TypeError):
                        features_list.append(0.0)

                if len(features_list) == 0:
                    logger.debug(f"位置 {position} 第 {i} 期: 特征数为 0, 跳过")
                    continue

                features = np.array(features_list, dtype=np.float64)
                logger.debug(f"_backtest_position: 提取的特征维度: {len(features)}")

                # 准备最近的原始数据，用于 HMM 等时序模型
                recent_original_data = {}
                for pos_name in POSITION_NAMES:
                    if pos_name in df_train.columns:
                        # 取最近 20 期的数据，用于 HMM 预测
                        recent_data = (
                            df_train[pos_name].values[-20:]
                            if len(df_train) >= 20
                            else df_train[pos_name].values
                        )
                        recent_original_data[pos_name] = recent_data

                # 调用 predict（传入特征数组和最近原始数据）
                predictions = self.predictor.predict(
                    features=features,
                    recent_original_data=recent_original_data,
                    top_k=8,
                    use_rl=False,  # 回测时关闭 RL，保持结果可复现
                    use_uncertainty=False,  # 回测时关闭不确定性量化，加快速度
                )

                if position not in predictions:
                    logger.debug(f"位置 {position} 第 {i} 期: 预测结果中无该位置, 跳过")
                    continue

                pos_pred = predictions[position]
                if "top_k" not in pos_pred:
                    logger.debug(f"位置 {position} 第 {i} 期: 预测结果中无 top_k, 跳过")
                    continue

                top_k = pos_pred["top_k"]
                actual_value = int(df_raw.iloc[target_idx][position])

                total_tests += 1
                if actual_value in top_k[:1]:
                    top1_hits += 1
                if actual_value in top_k[:3]:
                    top3_hits += 1
                if actual_value in top_k[:5]:
                    top5_hits += 1
                if actual_value in top_k[:8]:
                    top8_hits += 1

                _d = _psg.delta_nll(pos_pred.get("fused_probs"), actual_value)
                if _d is not None:
                    nll_n += 1
                    nll_delta_sum += _d
                    nll_delta_sq += _d * _d

            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                predict_errors += 1
                logger.debug(
                    f"位置 {position} 第 {i} 期 (target_idx={target_idx}) 预测失败: "
                    f"{type(e).__name__}: {e}"
                )
                continue

        if predict_errors > 0:
            logger.warning(f"位置 {position} 回测完成: {predict_errors}/{test_window} 期预测出错")

        return {
            "top1_hits": top1_hits,
            "top3_hits": top3_hits,
            "top5_hits": top5_hits,
            "top8_hits": top8_hits,
            "total_tests": total_tests,
            "predict_errors": predict_errors,
            "top1_accuracy": top1_hits / total_tests if total_tests > 0 else 0,
            "top3_accuracy": top3_hits / total_tests if total_tests > 0 else 0,
            "top5_accuracy": top5_hits / total_tests if total_tests > 0 else 0,
            "top8_accuracy": top8_hits / total_tests if total_tests > 0 else 0,
            "nll_n": nll_n,
            "nll_delta_sum": round(nll_delta_sum, 10),
            "nll_delta_sq": round(nll_delta_sq, 10),
            "proper_scoring": _psg.summarize(nll_n, nll_delta_sum, nll_delta_sq),
        }

    def evaluate_all_strategies(
        self, test_window: int = 20, target_duration_minutes: int = 45
    ) -> dict:
        """评估所有策略（智能动态调整版本）。

        【2026-08-17 修复·问题A】test_window 形参现在真正生效：所有策略在最后
        test_window 期上评估（共享 held-out 预测器，无泄漏），深度阶段对最优策略做
        test_window 期逐期 walk-forward 回测。此前 test_window 仅被回显、实际窗口写死为
        3~5 / 10 期，导致多窗口循环得出近乎相同的结果（跨窗口共识退化为噪声）。
        """
        logger.info("=" * 80)
        logger.info("开始评估所有策略（智能动态调整版本）")
        logger.info("=" * 80)
        logger.info(f"目标运行时间: {target_duration_minutes} 分钟, 请求测试窗口: {test_window} 期")

        start_time = now_utc8()

        # 加载原始数据
        df_raw = self.collector.load_processed_data()
        if df_raw is None or len(df_raw) < 100:
            logger.error(f"数据不足: {len(df_raw) if df_raw is not None else 0} 行")
            return {
                "timestamp": now_utc8().isoformat(),
                "test_window": test_window,
                "strategies": {},
                "best_strategy": None,
                "error": "数据不足",
            }

        n_total = len(df_raw)

        # 【修复·问题A】测试窗口：尊重调用方 test_window，钳制到可用范围
        # （至少 3 期，且至少留出 10 期供 held-out 预测器训练）。
        tw = max(3, min(int(test_window), n_total - 10))
        logger.info(f"实际评估窗口: {tw} 期（请求 {test_window}，数据 {n_total} 期）")

        # 【2026-09-25 C-1 死计算清除】原注释声称「主流程生成全期特征后传给
        # _fit_heldout_predictor 复用」，实际已被 P0-无泄漏修复拒绝复用
        # （extract_all_features 无前缀不变性，见 _fit_heldout_predictor 内注释）：
        # 契约模式下 _evaluate_strategy_simple 的评估值全部来自
        # _get_prefix_feature_row(df_raw, ...)，与全量矩阵无关 → 全量 extract 是死计算
        # （实测 ~29s/窗 + ~105MB 峰值内存），契约分支直接跳过；
        # 非契约分支（无特征契约时）保留原 extract 作为回退路径，行为不变。
        df_train_feat = df_raw
        logger.info("特征矩阵：契约模式跳过全量抽取（评估走前缀特征路径），非契约回退分支保留")

        use_contract = self._ensure_prediction_features()

        if use_contract:
            logger.info(
                f"evaluate_all_strategies: 使用特征契约模式（{len(self.prediction_feature_cols)} 个特征列）"
            )
            # 【2026-09-25 C-1 死计算清除】契约模式下不再做全量 extract_all_features +
            # _align_features_to_model（实测 ~29s/窗 + ~105MB 峰值内存）：
            # - _fit_heldout_predictor 拒绝复用 precomputed_features（P0-无泄漏，
            #   extract 无前缀不变性），始终按 df_train 自行抽取 → 重训路径零变化；
            # - _evaluate_strategy_simple 仅用元数据（列名/行数），评估值全部来自
            #   _get_prefix_feature_row(df_raw, ...) → 全量矩阵为死计算，置 None。
            # 非契约分支（下方 else）为无特征契约时的回退路径，保持原样不动。
            df_features = None
            feature_cols = self.prediction_feature_cols
        else:
            select_top = self.feature_config.get("select_top")
            method = self.feature_config.get("feature_selection_method", "rfe")
            logger.info(
                f"evaluate_all_strategies: 使用特征配置 select_top={select_top}, method={method}（与训练一致）"
            )
            _tf = prepare_training_frame(
                df_train_feat,
                self.engineer,
                select_top=select_top,
                feature_selection_method=method,
                log_prefix="[全策略评估特征] ",
            )
            df_features, feature_cols = _tf.frame, _tf.feature_cols

        logger.info(f"特征列数: {len(feature_cols)}")

        # 泄漏-free held-out 预测器：用「早于整个测试窗口」的历史训练（不含任何测试期）。
        # 【2026-09-25 C-1】契约模式不再传 df_features（死计算）——
        # _fit_heldout_predictor 本就拒绝复用 precomputed_features（P0-无泄漏），
        # 传 None 省一条 INFO 日志，内部按 df_train 抽取的行为完全等价。
        if df_features is None:
            logger.info(
                "[C-1] 契约模式跳过全量特征抽取：df_features 置 None，"
                "重训由 _fit_heldout_predictor 内部按 df_train 自行抽取（行为不变）"
            )
        self._fit_heldout_predictor(
            df_raw.iloc[:-tw],
            precomputed_features=df_features,
            feature_cols=feature_cols,
        )

        strategies = self.define_strategies()
        results = {}

        # 第一阶段：所有策略在最后 tw 期上评估（共享 held-out 预测器，廉价、无泄漏）。
        logger.info("=" * 80)
        logger.info(f"第一阶段：所有策略评估（{tw} 期窗口）")
        logger.info("=" * 80)
        test_start_idx = n_total - tw
        for strategy_name, strategy in strategies.items():
            result = self._evaluate_strategy_simple(
                strategy_name, strategy, df_raw, df_features, test_start_idx, tw
            )
            results[strategy_name] = result

        best_strategy = self._find_best_strategy(results)

        # 计算已用时间
        elapsed = (now_utc8() - start_time).total_seconds() / 60
        logger.info(f"第一阶段完成({tw}期窗口)，已用时间: {elapsed:.1f} 分钟")

        # 第二阶段：对最优策略做 tw 期逐期 walk-forward 深入回测（仅在剩余时间充裕时）。
        remaining_time = target_duration_minutes - elapsed
        if remaining_time > 10 and best_strategy:
            logger.info("=" * 80)
            logger.info(f"第二阶段：深入回测最优策略（{tw} 期 walk-forward）")
            logger.info("=" * 80)
            best_name = best_strategy["name"]
            logger.info(f"对最佳策略 {best_name} 进行深入评估")
            result_deep = self.evaluate_strategy(
                best_name,
                strategies[best_name],
                df_raw,
                feature_cols,
                tw,
                budget_minutes=max(remaining_time - 2.0, 1.0),
            )
            results[best_name] = result_deep
            best_strategy = self._find_best_strategy(results)
        else:
            logger.info("剩余时间不足或无可评估策略，跳过深入回测")

        # 计算总用时
        total_elapsed = (now_utc8() - start_time).total_seconds() / 60
        logger.info(f"总用时: {total_elapsed:.1f} 分钟")
        logger.info(
            "[前缀特征缓存] 命中 %d 次 / 真实抽取 %d 次（真实抽取数 = 实际特征工程次数，"
            "去重前应为 5 位置×%d 期 + %d 策略×%d 期）；模块级共享缓存当前 %d 条",
            self._prefix_cache_stats["hits"],
            self._prefix_cache_stats["misses"],
            tw,
            len(strategies),
            tw,
            len(self._prefix_row_cache),
        )
        logger.info(
            "[重训缓存] 命中 %d / 未命中 %d / 真实训练 %d 次（累计 %.0fs）/ 预估省 %.0fs / 当前 %d 条",
            _RETRAIN_CACHE_STATS["hits"],
            _RETRAIN_CACHE_STATS["misses"],
            _RETRAIN_CACHE_STATS["fit_calls"],
            _RETRAIN_CACHE_STATS["fit_seconds"],
            _RETRAIN_CACHE_STATS["saved_seconds"],
            len(_RETRAIN_CACHE),
        )

        evaluation_result = {
            "timestamp": now_utc8().isoformat(),
            "test_window": tw,
            "requested_test_window": int(test_window),
            "strategies": results,
            "best_strategy": best_strategy,
            "total_elapsed_minutes": total_elapsed,
        }

        # 保存到历史（原子写 + fsync，保证进程崩溃/重启不丢失）
        self.evaluation_history.append(evaluation_result)
        if len(self.evaluation_history) > 10:
            self.evaluation_history = self.evaluation_history[-10:]
        self._save_history()

        logger.info("=" * 80)
        logger.info("评估完成")
        logger.info("=" * 80)
        return evaluation_result

    def _evaluate_strategy_simple(
        self,
        strategy_name: str,
        strategy: dict,
        df_raw: pd.DataFrame,
        df_features: pd.DataFrame | None,
        test_start_idx: int,
        test_window: int,
    ) -> dict:
        """评估策略在最后 test_window 期上的 Top-k 命中率（共享 held-out 预测器，无泄漏）。

        【2026-08-17 修复·问题A】原实现仅评估最后一期（target_idx=test_start_idx），
        test_window 形同虚设；现改为对最后 test_window 期逐期回测并累加命中，
        使 evaluate_all_strategies(test_window=W) 真正在 W 期窗口上评估。
        预测器在调用前已用「早于整个测试窗口」的历史重训练，逐期仅用 target_idx 之前数据，无泄漏。

        【2026-09-25 C-1】df_features 可为 None（契约模式下全量矩阵为死计算）：
        评估值全部来自 _get_prefix_feature_row(df_raw, ...)，df_features 仅提供
        列名/行数元数据；None 时列名走特征契约、行数取 len(df_raw)（等价，extract 不增删行）。
        """
        logger.info(f"开始评估策略（多期）: {strategy_name}，窗口={test_window}期")

        try:
            # 【R2修复】若评估器已用「早于测试期」的历史重训练过评估模型则复用，
            # 否则退回 load_models()（保持原行为、无回归）。
            if not self.predictor.is_trained and not self.predictor.load_models():
                logger.warning("模型加载失败")
                return {"strategy_name": strategy_name, "success": False, "error": "模型加载失败"}

            # 应用策略配置
            self._apply_strategy_config(strategy)

            if self._features_aligned and len(self.prediction_feature_cols) > 0:
                feature_cols = self.prediction_feature_cols
            elif df_features is not None:
                feature_cols = [col for col in df_features.columns if col not in NON_FEATURE_COLS]
            else:
                # 【2026-09-25 C-1】契约模式下主流程传 df_features=None（死计算已清除）；
                # 正常契约路径不会走到这里（上方 _features_aligned=True 分支）。
                # 兜底：若既无契约又无 df_features，退回 prediction_feature_cols；
                # 若连契约列也缺失，则无法确定特征列，明确报错而非静默错误。
                if self.prediction_feature_cols:
                    logger.warning(
                        "[C-1] df_features=None 且未建立特征契约，兜底使用 prediction_feature_cols"
                    )
                    feature_cols = self.prediction_feature_cols
                else:
                    return {
                        "strategy_name": strategy_name,
                        "success": False,
                        "error": "df_features=None 且特征契约/特征列均缺失，无法评估",
                    }

            n_total = len(df_raw)
            # 【2026-09-25 C-1】df_features=None 时等价取 len(df_raw)：
            # extract_all_features 不增删行（feat_n == n_total），故钳制结果一致。
            feat_n = len(df_features) if df_features is not None else n_total
            # 测试期范围：最后 test_window 期（df_features 含所有期特征行，故上限取 n_total）。
            start = max(0, min(int(test_start_idx), n_total - 1))
            end = min(n_total, start + int(test_window))
            end = min(end, feat_n)
            if end <= start:
                logger.warning(f"策略 {strategy_name} 测试窗口无效(start={start}, end={end})")
                return {"strategy_name": strategy_name, "success": False, "error": "测试窗口无效"}

            total_top1_hits = total_top3_hits = total_top5_hits = total_top8_hits = 0
            total_tests = 0
            # 【2026-12-20】恰当评分累计（口径同 _backtest_position）
            nll_n = 0
            nll_delta_sum = 0.0
            nll_delta_sq = 0.0

            for target_idx in range(start, end):
                # 【2026-09-02 P0′修复 · 去除前视泄漏】
                # 原实现取 df_features.iloc[target_idx]（全量数据抽取出的特征矩阵第 target_idx 行），
                # 存在双重泄漏：
                #   (a) extract_all_features **无前缀不变性** —— 行 i 依赖 i 之后的数据
                #       （实测 k=260 → 108/1695 列不一致，max_abs_diff≈2.57e+01，
                #        见 scripts/research/test_prefix_invariance.py）；
                #   (b) 该行正是目标期所在行，用目标期自身的特征预测目标期。
                # 注释原称「逐期仅用 target_idx 之前数据，无泄漏」，断言错误。
                # 现改为取「严格早于 target_idx」的前缀特征行（与 _backtest_position 口径一致）；
                # 6 个策略共用同一批前缀（记忆化），不增加特征工程耗时。
                last_row, row_cols = self._get_prefix_feature_row(df_raw, target_idx)
                if last_row is None:
                    continue
                if row_cols:
                    feature_cols = row_cols

                features_list = []

                for col in feature_cols:
                    if col in last_row.index:
                        val = last_row[col]
                    else:
                        val = 0.0
                    try:
                        val = float(val)
                        features_list.append(val if np.isfinite(val) else 0.0)
                    except (ValueError, TypeError):
                        features_list.append(0.0)

                features = np.array(features_list, dtype=np.float64)

                # 准备最近的原始数据（仅用 target_idx 之前的数据，无泄漏）
                recent_original_data = {}
                df_train = df_raw.iloc[:target_idx]
                for pos_name in POSITION_NAMES:
                    if pos_name in df_train.columns:
                        recent_data = (
                            df_train[pos_name].values[-20:]
                            if len(df_train) >= 20
                            else df_train[pos_name].values
                        )
                        recent_original_data[pos_name] = recent_data

                # 调用 predict
                predictions = self.predictor.predict(
                    features=features,
                    recent_original_data=recent_original_data,
                    top_k=8,
                    use_rl=False,
                    use_uncertainty=False,
                )

                for pos in POSITION_NAMES:
                    if pos not in predictions:
                        continue

                    pos_pred = predictions[pos]
                    if "top_k" not in pos_pred:
                        continue

                    top_k = pos_pred["top_k"]
                    actual_value = int(df_raw.iloc[target_idx][pos])

                    total_tests += 1
                    if actual_value in top_k[:1]:
                        total_top1_hits += 1
                    if actual_value in top_k[:3]:
                        total_top3_hits += 1
                    if actual_value in top_k[:5]:
                        total_top5_hits += 1
                    if actual_value in top_k[:8]:
                        total_top8_hits += 1

                    _d = _psg.delta_nll(pos_pred.get("fused_probs"), actual_value)
                    if _d is not None:
                        nll_n += 1
                        nll_delta_sum += _d
                        nll_delta_sq += _d * _d

            if total_tests == 0:
                return {"strategy_name": strategy_name, "success": False, "error": "无有效测试期"}

            # 计算总体指标（total_tests = 命中测试期数 × 5 个位置）
            _proper = _psg.summarize(nll_n, nll_delta_sum, nll_delta_sq)
            results = {
                "strategy_name": strategy_name,
                "strategy_config": strategy,
                "positions": {},
                "overall": {
                    "top1_accuracy": total_top1_hits / total_tests,
                    "top3_accuracy": total_top3_hits / total_tests,
                    "top5_accuracy": total_top5_hits / total_tests,
                    "top8_accuracy": total_top8_hits / total_tests,
                    "total_tests": total_tests,
                    "top1_hits": total_top1_hits,
                    "top3_hits": total_top3_hits,
                    "top5_hits": total_top5_hits,
                    "top8_hits": total_top8_hits,
                    "logloss": _proper.get("logloss"),
                    "delta_nll": _proper.get("delta_nll"),
                    "proper_scoring": _proper,
                },
            }

            results["success"] = True
            results["timestamp"] = now_utc8().isoformat()

            logger.info(
                f"策略 {strategy_name} 评估完成({total_tests}期): "
                f"Top-1={results['overall']['top1_accuracy']:.4f}, "
                f"Top-3={results['overall']['top3_accuracy']:.4f}, "
                f"Top-5={results['overall']['top5_accuracy']:.4f}, "
                f"Top-8={results['overall']['top8_accuracy']:.4f}"
            )

            return results

        except Exception as e:
            logger.exception(f"评估策略 {strategy_name} 失败: {e}")
            return {"strategy_name": strategy_name, "success": False, "error": str(e)}

    @staticmethod
    def _incumbent_strategy_name() -> str:
        """当前生效策略名（models/evaluation_feedback.json）；缺失/损坏 → ``default``。"""
        try:
            fb = json.loads((MODELS_DIR / "evaluation_feedback.json").read_text(encoding="utf-8"))
            name = fb.get("best_strategy_name")
            return str(name) if name else "default"
        except Exception:  # 边界统一捕获：反馈缺失/损坏 = 无在任策略，回落默认
            return "default"

    def _find_best_strategy(self, results: dict) -> dict:
        """选出最佳策略 —— 用恰当评分 + 显著性裁决，而不是恒等式命中率。

        【2026-12-20 打破死循环】原实现按 ``overall['top8_accuracy']`` 排序。该指标的
        零假设期望恒为 0.80（8 个互不相同数字覆盖 10 个数字中的 8 个），30 期窗口下单点
        噪声约 3.27pp，因此排序结果每晚在噪声带内漂移，'更优策略'下一轮必然回退。

        现交给 ``regime_policy``（拟合/保持/退场三态 + 切换边际）裁决：
          1. 用**在任策略**的恰当评分证据判定状态：FIT（可拟合）/ HOLD（灰带）/
             SHED（已失效）/ COLLECT（证据不足）；
          2. FIT / HOLD 时，只有"挑战者自身 ACCEPT 且 ΔNLL 比在任者再好出
             ``switch_margin``"才切换；SHED 时，未失效且更优的候选可接手；
          3. 其余一律**不切换**（``hold=True``），保留 evaluation_feedback.json
             里已生效的策略。'不切换'是有效结论，而不是再从噪声里挑赢家。

        ``score`` 字段仍保留 top8_accuracy，仅供只读展示与历史兼容，不再参与排序。
        ``PL5_PROPER_SCORING=0`` 可回滚为旧的 Top-8 排序。
        """
        if os.environ.get("PL5_PROPER_SCORING", "1").strip() in {"0", "false", "False", "off"}:
            return self._find_best_strategy_legacy(results)

        overalls = {
            name: r["overall"]
            for name, r in results.items()
            if isinstance(r, dict) and r.get("success") and isinstance(r.get("overall"), dict)
        }
        if not overalls:
            return self._find_best_strategy_legacy(results)

        # 评估窗口通常 20–30 期 × 5 位 = 100–150 样本，故此处样本门槛下调到 100；
        # 显著性门槛不动（p≤0.01、ΔNLL≤-0.01 才允许"拟合"）。
        policy = {**_regime.DEFAULT_POLICY,
                  "min_samples": min(_regime.DEFAULT_POLICY["min_samples"], 100)}
        incumbent = self._incumbent_strategy_name()

        if incumbent not in overalls:
            # 冷启动/在任策略本次未评估：只接受"自身显著优于均匀"的候选，否则站在 default
            acc = [
                (_psg.improvement_of(o), name)
                for name, o in overalls.items()
                if _psg.verdict_of(o) == "ACCEPT" and _psg.improvement_of(o) is not None
            ]
            if acc:
                acc.sort()
                name = acc[0][1]
                regime, sw = _regime.FIT, {"switch": True, "reason": "冷启动：候选自身显著优于均匀"}
            else:
                name = "default" if "default" in results else next(iter(results))
                regime, sw = _regime.COLLECT, {"switch": False, "reason": "冷启动：无合格候选，用 default"}
        else:
            regime_info = _regime.decide(overalls[incumbent].get("proper_scoring") or {}, policy=policy)
            regime = regime_info["state"]
            sw = _regime.switch_target(overalls, incumbent, regime, policy)
            name = sw.get("target") if sw.get("switch") else incumbent
            logger.info(
                f"[拟合政策] 在任={incumbent} 状态={regime}({regime_info.get('reason')}) "
                f"→ {'切换 ' + str(name) if sw.get('switch') else '保持'} ({sw.get('reason')})"
            )

        result = results.get(name) or {}
        overall = result.get("overall") or {}
        gain = _psg.improvement_of(overall)
        return {
            "name": name,
            "score": overall.get("top8_accuracy", 0) or 0,
            "tiebreak": overall.get("top3_accuracy", 0) or 0,
            "proper_score": None if gain is None else -gain,
            "verdict": _psg.verdict_of(overall),
            "regime": regime,
            "hold": not bool(sw.get("switch")),
            "selection_basis": (
                f"regime_{regime.lower()}_switch" if sw.get("switch") else f"regime_{regime.lower()}_hold"
            ),
            "switch_reason": sw.get("reason"),
            "details": result,
        }

    def _find_best_strategy_legacy(self, results: dict) -> dict:
        """旧口径（Top-8 命中率排序）：仅用于 ``PL5_PROPER_SCORING=0`` 回滚。"""
        best_strategy = None
        best_score = -1
        for strategy_name, result in results.items():
            if result.get("success", False) and "overall" in result:
                score = result["overall"].get("top8_accuracy", 0)
                tie = result["overall"].get("top3_accuracy", 0)
                prev_tie = best_strategy["tiebreak"] if best_strategy else -1
                if score > best_score or (score == best_score and tie > prev_tie):
                    best_score = score
                    best_strategy = {
                        "name": strategy_name,
                        "score": score,
                        "tiebreak": tie,
                        "verdict": "LEGACY",
                        "hold": False,
                        "selection_basis": "legacy_top8_accuracy",
                        "details": result,
                    }
        return best_strategy

    def get_strategy_comparison_report(self, evaluation_result: dict) -> str:
        """生成策略对比报告"""
        report = []
        report.append("=" * 80)
        report.append("策略对比评估报告")
        report.append("=" * 80)

        strategies = evaluation_result.get("strategies", {})
        best = evaluation_result.get("best_strategy")

        report.append(f"\n评估时间: {evaluation_result.get('timestamp')}")
        report.append(f"测试窗口: {evaluation_result.get('test_window')} 期\n")

        # 表头
        report.append(
            f"{'策略名称':<20} {'Top-1':<8} {'Top-3':<8} {'Top-5':<8} {'Top-8':<8} "
            f"{'ΔNLL':<10} {'裁决':<12}"
        )
        report.append("-" * 88)

        for strategy_name, result in strategies.items():
            if result.get("success", False):
                overall = result.get("overall", {})
                _d = overall.get("delta_nll")
                _d_txt = f"{float(_d):+.5f}" if _d is not None else "n/a"
                _v = _psg.verdict_of(overall)
                report.append(
                    f"{strategy_name:<20} "
                    f"{overall.get('top1_accuracy', 0):.4f}{'':<4} "
                    f"{overall.get('top3_accuracy', 0):.4f}{'':<4} "
                    f"{overall.get('top5_accuracy', 0):.4f}{'':<4} "
                    f"{overall.get('top8_accuracy', 0):.4f}{'':<4} "
                    f"{_d_txt:<10} {_v:<12}"
                )
            else:
                report.append(
                    f"{strategy_name:<20} {'':<8} {'':<8} {'':<8} {'':<8} ❌ {result.get('error', '未知错误')}"
                )

        if best:
            report.append("\n" + "=" * 80)
            if best.get("hold"):
                report.append(f"⏸ 保留在任策略(HOLD): {best.get('name')} —— 无策略显著优于均匀分布")
            else:
                report.append(f"🏆 最佳策略: {best.get('name')} (ΔNLL={best.get('details', {}).get('overall', {}).get('delta_nll')})")
            report.append(f"   Top-8命中率(仅展示, 零假设期望恒 0.80): {best.get('score', 0):.4f}")
            report.append("=" * 80)

        return "\n".join(report)
